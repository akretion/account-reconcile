# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestAccountReconcileRuleProposal(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bank_journal = cls.company_data["default_journal_bank"]
        cls.expense_account = cls.company_data["default_account_expense"]
        cls.rule_proposal_model = cls.env["account.reconcile.rule.proposal"]
        cls.reconcile_model = cls.env["account.reconcile.model"]

    def _writeoff_rule(self, name="Bank fees small"):
        return {
            "name": name,
            "rule_type": "writeoff_suggestion",
            "match_nature": "amount_paid",
            "match_amount": "lower",
            "match_amount_max": 50.0,
            "match_label": "contains",
            "match_label_param": "BANK FEE",
            "match_journal_ids": [self.bank_journal.id],
            "line_ids": [
                {
                    "account_id": self.expense_account.id,
                    "amount_type": "percentage",
                    "amount_string": "100",
                    "label": "Bank fees",
                }
            ],
        }

    def test_writeoff_rule_accepted_and_applicable(self):
        proposal = self.rule_proposal_model.create_from_payload(
            {
                "rule": self._writeoff_rule(),
                "confidence": 0.8,
                "explanation": "Recurring bank fees booked on the Bank Fees account.",
                "evidence": ["label:BANK FEE", "amount<50"],
                "agent_name": "test-agent",
                "agent_model": "test-model",
                "agent_run_ref": "run-rule-1",
                "context_hash": "rule-hash-1",
            }
        )
        self.assertEqual(proposal.state, "proposed")
        self.assertEqual(proposal.rule_type, "writeoff_suggestion")
        self.assertIn("BANK FEE", proposal.definition_preview)
        proposal.action_accept()
        self.assertEqual(proposal.state, "applied")
        model = proposal.reconcile_model_id
        self.assertTrue(model)
        self.assertEqual(model.name, "Bank fees small")
        self.assertEqual(model.rule_type, "writeoff_suggestion")
        self.assertEqual(model.match_label_param, "BANK FEE")
        self.assertEqual(model.match_amount_max, 50.0)
        self.assertEqual(model.line_ids.account_id, self.expense_account)
        self.assertEqual(model.match_journal_ids, self.bank_journal)

        statement_line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": "2026-12-23",
                "payment_ref": "BANK FEE 12/2026",
                "amount": -12.0,
            }
        )
        result = model._apply_rules(statement_line, self.partner_a)
        self.assertEqual(result.get("model"), model)
        self.assertEqual(result.get("status"), "write_off")
        other_line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": "2026-12-23",
                "payment_ref": "PIX RECEIVED",
                "amount": 500.0,
            }
        )
        self.assertFalse(model._apply_rules(other_line, self.partner_a))

    def test_invoice_matching_rule_with_partner_mapping(self):
        proposal = self.rule_proposal_model.create_from_payload(
            {
                "rule": {
                    "name": "PIX customer mapping",
                    "rule_type": "invoice_matching",
                    "match_label": "contains",
                    "match_label_param": "PIX",
                    "match_partner": True,
                    "partner_mapping_line_ids": [
                        {
                            "partner_id": self.partner_a.id,
                            "payment_ref_regex": "PIX ACME",
                        }
                    ],
                },
                "context_hash": "rule-hash-2",
            }
        )
        proposal.action_accept()
        model = proposal.reconcile_model_id
        self.assertTrue(model)
        self.assertEqual(model.rule_type, "invoice_matching")
        self.assertEqual(model.partner_mapping_line_ids.partner_id, self.partner_a)
        self.assertEqual(model.partner_mapping_line_ids.payment_ref_regex, "PIX ACME")
        self.assertFalse(model.line_ids)

    def test_unknown_field_is_refused(self):
        rule = self._writeoff_rule()
        rule["match_labels"] = "typo from the agent"
        with self.assertRaises(ValidationError) as error:
            self.rule_proposal_model.create_from_payload({"rule": rule})
        self.assertIn("Unknown reconciliation rule field", str(error.exception))

    def test_invalid_regex_is_refused(self):
        with self.assertRaises(ValidationError) as error:
            self.rule_proposal_model.create_from_payload(
                {
                    "rule": {
                        "name": "Bad regex rule",
                        "rule_type": "invoice_matching",
                        "partner_mapping_line_ids": [
                            {
                                "partner_id": self.partner_a.id,
                                "payment_ref_regex": "([",
                            }
                        ],
                    }
                }
            )
        self.assertIn("invalid regex", str(error.exception))

    def test_writeoff_rule_requires_lines(self):
        rule = self._writeoff_rule()
        rule["line_ids"] = []
        with self.assertRaises(ValidationError) as error:
            self.rule_proposal_model.create_from_payload({"rule": rule})
        self.assertIn("requires at least one line", str(error.exception))

    def test_duplicate_rule_name_is_refused(self):
        first = self.rule_proposal_model.create_from_payload(
            {"rule": self._writeoff_rule(), "context_hash": "dup-1"}
        )
        first.action_accept()
        second = self.rule_proposal_model.create_from_payload(
            {"rule": self._writeoff_rule(), "context_hash": "dup-2"}
        )
        with self.assertRaises(ValidationError) as error:
            second.action_accept()
        self.assertIn("already exists", str(error.exception))
        self.assertEqual(second.state, "proposed")

    def test_reject_creates_no_rule(self):
        proposal = self.rule_proposal_model.create_from_payload(
            {"rule": self._writeoff_rule("Rejected rule")}
        )
        proposal.action_reject()
        self.assertEqual(proposal.state, "rejected")
        self.assertFalse(proposal.reconcile_model_id)
        self.assertFalse(self.reconcile_model.search([("name", "=", "Rejected rule")]))

    def test_supersede_and_idempotency(self):
        payload = {"rule": self._writeoff_rule(), "context_hash": "same-hash"}
        first = self.rule_proposal_model.create_from_payload(payload)
        replay = self.rule_proposal_model.create_from_payload(payload)
        self.assertEqual(first, replay)
        second = self.rule_proposal_model.create_from_payload(
            {
                "rule": self._writeoff_rule(),
                "context_hash": "other-hash",
            }
        )
        self.assertEqual(first.state, "superseded")
        self.assertEqual(second.state, "proposed")
