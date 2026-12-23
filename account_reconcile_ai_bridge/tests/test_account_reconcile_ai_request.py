# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..hooks import post_init_hook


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
                "company_id": cls.company.id,
            }
        )
        cls.bank_journal = cls.company_data["default_journal_bank"]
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
            "out_invoice", partner=self.partner_a, amounts=[amount], post=True
        )
        return invoice.line_ids.filtered(
            lambda line: line.account_id.account_type == "asset_receivable"
        )[:1]

    def test_create_request_from_lines_queues_prompt(self):
        statement_line = self._create_statement_line()
        request = self.request_model.with_context(
            allowed_company_ids=[self.company.id]
        ).create_from_lines(statement_line)
        self.assertEqual(request.state, "sent")
        self.assertTrue(request.prompt_message_id)
        self.assertTrue(request.queue_id)
        self.assertEqual(request.queue_id.agent_id, self.agent)
        self.assertEqual(request.queue_id.user_id, self.env.user)
        self.assertEqual(request.prompt_message_id.res_id, request.channel_id.id)
        self.assertIn("get_reconciliation_worklist", request.prompt_message_id.body)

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
        self.assertTrue(worklist["expense_accounts"])

    def test_create_proposal_tool(self):
        receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line()
        request = self.request_model.create_from_lines(statement_line)
        result = self.env[
            "account.reconcile.proposal"
        ]._ai_reconciliation_create_proposal(
            payload={
                "statement_line_id": statement_line.id,
                "confidence": 0.95,
                "explanation": "Exact amount, partner recognised.",
                "evidence": ["exact_amount"],
                "agent_name": "hermes-bridge",
                "agent_run_ref": request.name,
                "context_hash": "hash-ai-1",
                "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
            }
        )
        self.assertEqual(result["state"], "proposed")
        self.assertEqual(result["proposal_type"], "match")
        proposal = self.env["account.reconcile.proposal"].browse(result["id"])
        self.assertEqual(proposal.agent_run_ref, request.name)
        self.assertEqual(request.proposal_count, 1)

    def test_cron_dispatch_once_per_line(self):
        statement_line = self._create_statement_line(321.0)
        self.bank_journal.ai_reconcile_enabled = True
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
                    ],
                )
            ]
        )
        self.assertEqual(len(tools), 2)
        post_init_hook(self.env)
        tool_names = self.agent.tool_ids.mapped("name")
        self.assertIn("get_reconciliation_worklist", tool_names)
        self.assertIn("create_reconciliation_proposal", tool_names)
