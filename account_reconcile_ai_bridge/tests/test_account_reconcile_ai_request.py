# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestAccountReconcileAiRequest(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ai_user = cls.env["res.users"].create(
            {
                "name": "Reconcile AI",
                "login": "reconcile_ai_test",
                "email": "reconcile_ai_test@example.com",
                "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
            }
        )
        cls.agent = cls.env["ai.bridge.agent"].create(
            {
                "name": "Reconcile AI agent",
                "ai_user_id": cls.ai_user.id,
                "company_id": cls.company_data["company"].id,
            }
        )
        cls.bank_journal = cls.company_data["default_journal_bank"]
        cls.bank_journal.ai_reconcile_agent_id = cls.agent
        cls.request_model = cls.env["account.reconcile.ai.request"]

    def _create_statement_line(self, amount=1250.0):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": "2026-12-23",
                "payment_ref": "PIX Mercado Central",
                "amount": amount,
            }
        )

    def _create_invoice(self, amount=1250.0):
        invoice = self.init_invoice(
            "out_invoice",
            partner=self.partner_a,
            amounts=[amount],
            taxes=[],
            post=True,
        )
        return invoice.line_ids.filtered(
            lambda line: line.account_id.account_type == "asset_receivable"
        )[:1]

    def test_create_request_from_lines_queues_prompt(self):
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        self.assertEqual(request.state, "sent")
        self.assertTrue(request.prompt_message_id)
        self.assertTrue(request.queue_id)
        self.assertEqual(request.queue_id.agent_id, self.agent)
        self.assertEqual(request.queue_id.user_id, self.env.user)
        self.assertEqual(request.prompt_message_id.res_id, request.channel_id.id)
        self.assertIn(request.name, request.channel_id.name)
        self.assertIn("get_reconciliation_worklist", request.prompt_message_id.body)

    def test_duplicate_request_refused(self):
        statement_line = self._create_statement_line()
        self.request_model.create_from_lines(statement_line)
        with self.assertRaises(UserError):
            self.request_model.create_from_lines(statement_line)

    def test_journal_agent_grants_tools(self):
        agent = self.env["ai.bridge.agent"].create(
            {
                "name": "Second agent",
                "ai_user_id": self.ai_user.id,
                "company_id": self.company_data["company"].id,
            }
        )
        self.assertNotIn(
            "create_reconciliation_proposal", agent.tool_ids.mapped("name")
        )
        self.bank_journal.ai_reconcile_agent_id = agent
        tool_names = agent.tool_ids.mapped("name")
        self.assertIn("get_reconciliation_worklist", tool_names)
        self.assertIn("create_reconciliation_proposal", tool_names)
        self.assertIn("create_reconciliation_rule_proposal", tool_names)

    def test_worklist_contains_candidates_and_accounts(self):
        receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        worklist = request._get_worklist()
        self.assertEqual(worklist["request"]["name"], request.name)
        line = worklist["statement_lines"][0]
        self.assertEqual(line["statement_line_id"], statement_line.id)
        candidate_ids = [c["move_line_id"] for c in line["candidates"]]
        self.assertIn(receivable.id, candidate_ids)
        self.assertEqual(line["exact_candidate_count"], 1)
        self.assertTrue(worklist["expense_accounts"])
        self.assertIn("existing_rules", worklist)

    def test_create_proposal_tool_is_scoped_to_request(self):
        receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        result = self.env[
            "account.reconcile.proposal"
        ]._ai_reconciliation_create_proposal(
            request_id=request.id,
            payload={
                "statement_line_id": statement_line.id,
                "confidence": 0.95,
                "explanation": "Exact amount, partner recognised.",
                "evidence": ["exact_amount"],
                "agent_name": "hermes-bridge",
                # Forged attribution must be overridden by the request name.
                "agent_run_ref": "forged-run",
                "context_hash": "hash-ai-1",
                "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
            },
        )
        self.assertEqual(result["state"], "proposed")
        self.assertEqual(result["proposal_type"], "match")
        proposal = self.env["account.reconcile.proposal"].browse(result["id"])
        self.assertEqual(proposal.agent_run_ref, request.name)
        self.assertEqual(proposal.ai_request_id, request)
        self.assertEqual(request.proposal_count, 1)

        # A statement line outside the request is refused.
        other_line = self._create_statement_line(900.0)
        with self.assertRaises(UserError):
            self.env["account.reconcile.proposal"]._ai_reconciliation_create_proposal(
                request_id=request.id,
                payload={
                    "statement_line_id": other_line.id,
                    "lines": [{"move_line_id": receivable.id, "amount": 900.0}],
                },
            )

    def test_create_proposal_tool_refuses_other_user(self):
        receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        other_user = self.env["res.users"].create(
            {
                "name": "Other accountant",
                "login": "other_accountant_test",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("account.group_account_user").id,
                        ],
                    )
                ],
            }
        )
        with self.assertRaises(UserError):
            self.env["account.reconcile.proposal"].with_user(
                other_user
            )._ai_reconciliation_create_proposal(
                request_id=request.id,
                payload={
                    "statement_line_id": statement_line.id,
                    "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
                },
            )

    def test_create_rule_proposal_tool_scoped(self):
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        expense = self.company_data["default_account_expense"]
        result = self.env[
            "account.reconcile.rule.proposal"
        ]._ai_reconciliation_create_rule_proposal(
            request_id=request.id,
            payload={
                "rule": {
                    "name": "AI bank fees",
                    "rule_type": "writeoff_suggestion",
                    "match_nature": "amount_paid",
                    "match_amount": "lower",
                    "match_amount_max": 50.0,
                    "match_label": "contains",
                    "match_label_param": "BANK FEE",
                    "match_journal_ids": [self.bank_journal.id],
                    "line_ids": [
                        {
                            "account_id": expense.id,
                            "amount_type": "percentage",
                            "amount_string": "100",
                            "label": "Bank fees",
                        }
                    ],
                },
                "confidence": 0.7,
                "explanation": "Recurring bank fees.",
                "evidence": ["label:BANK FEE"],
                "agent_name": "hermes-bridge",
                "context_hash": "rule-hash-ai-1",
            },
        )
        self.assertEqual(result["state"], "proposed")
        self.assertEqual(result["rule_type"], "writeoff_suggestion")
        rule_proposal = self.env["account.reconcile.rule.proposal"].browse(result["id"])
        self.assertEqual(rule_proposal.agent_run_ref, request.name)
        self.assertEqual(rule_proposal.ai_request_id, request)
        self.assertEqual(request.rule_proposal_count, 1)

    def test_queue_row_cleanup_keeps_done_state(self):
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        request.queue_id.write({"state": "done"})
        self.assertEqual(request.state, "done")
        request.queue_id.unlink()
        self.assertEqual(request.state, "done")
        self.assertFalse(request.queue_id)

    def test_cron_dispatch_once_per_line(self):
        statement_line = self._create_statement_line(321.0)
        requests = self.request_model._cron_dispatch()
        self.assertIn(statement_line, requests.statement_line_ids)
        again = self.request_model._cron_dispatch()
        self.assertFalse(again)

    def test_server_action_and_tool_assignment(self):
        action = self.env.ref(
            "account_reconcile_ai_bridge.action_server_request_ai_reconciliation"
        )
        self.assertEqual(action.model_id.model, "account.bank.statement.line")
        tools = self.env["ai.tool"].search(
            [
                (
                    "name",
                    "in",
                    [
                        "get_reconciliation_worklist",
                        "create_reconciliation_proposal",
                        "create_reconciliation_rule_proposal",
                    ],
                )
            ]
        )
        self.assertEqual(len(tools), 3)
        tool_names = self.agent.tool_ids.mapped("name")
        self.assertIn("get_reconciliation_worklist", tool_names)
        self.assertIn("create_reconciliation_proposal", tool_names)
        self.assertIn("create_reconciliation_rule_proposal", tool_names)

    def test_declared_tools_run_through_the_agent_dispatcher(self):
        """The 16 agent dispatcher runs the declared tools as the user."""
        receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        declared = self.agent._get_declared_tools(self.env.user)
        self.assertEqual(
            set(declared.mapped("name")),
            {
                "get_reconciliation_worklist",
                "create_reconciliation_proposal",
                "create_reconciliation_rule_proposal",
            },
        )
        worklist_tool = self.agent._find_declared_tool(
            self.env.user, "get_reconciliation_worklist"
        )
        self.assertTrue(worklist_tool.readonly)
        definition = worklist_tool._get_tool_definition()
        self.assertIn("request_id", definition["inputSchema"]["properties"])
        worklist = worklist_tool._run_for_user(
            self.env.user, {"request_id": request.id}
        )
        self.assertEqual(worklist["request"]["name"], request.name)
        proposal_tool = self.agent._find_declared_tool(
            self.env.user, "create_reconciliation_proposal"
        )
        result = proposal_tool._run_for_user(
            self.env.user,
            {
                "request_id": request.id,
                "payload": {
                    "statement_line_id": statement_line.id,
                    "confidence": 0.9,
                    "explanation": "Dispatched through the declared tool.",
                    "agent_name": "hermes-bridge",
                    "context_hash": "dispatch-hash-1",
                    "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
                },
            },
        )
        self.assertEqual(result["state"], "proposed")
        proposal = self.env["account.reconcile.proposal"].browse(result["id"])
        self.assertEqual(proposal.ai_request_id, request)
        self.assertEqual(proposal.agent_run_ref, request.name)
        self.assertFalse(statement_line.is_reconciled)
        # The declared tool refuses a user who is not the requester.
        other_user = self.env["res.users"].create(
            {
                "name": "Other accountant",
                "login": "other_accountant_dispatch_test",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("account.group_account_user").id,
                        ],
                    )
                ],
            }
        )
        with self.assertRaises(UserError):
            proposal_tool._run_for_user(
                other_user,
                {
                    "request_id": request.id,
                    "payload": {
                        "statement_line_id": statement_line.id,
                        "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
                    },
                },
            )
