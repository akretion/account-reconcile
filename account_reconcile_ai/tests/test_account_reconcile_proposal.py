# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestAccountReconcileProposal(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bank_journal = cls.company_data["default_journal_bank"]
        cls.expense_account = cls.company_data["default_account_expense"]
        cls.proposal_model = cls.env["account.reconcile.proposal"]

    def _create_statement_line(self, amount, ref="PIX Mercado Central", partner=None):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": "2026-12-23",
                "payment_ref": ref,
                "name": ref,
                "amount": amount,
                "partner_id": partner.id if partner else False,
            }
        )

    def _create_invoice(self, amount=1250.0, partner=None):
        invoice = self.init_invoice(
            "out_invoice",
            partner=partner or self.partner_a,
            amounts=[amount],
            post=True,
        )
        return invoice, invoice.line_ids.filtered(
            lambda line: line.account_id.account_type == "asset_receivable"
        )

    def test_match_invoice_and_accept(self):
        invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1250.0, partner=self.partner_a)
        proposal = self.proposal_model.create_from_payload(
            {
                "statement_line_id": statement_line.id,
                "confidence": 0.97,
                "explanation": "Exact amount, partner recognised in the label.",
                "evidence": ["exact_amount", "partner_match"],
                "warnings": [],
                "agent_name": "hermes",
                "agent_model": "test-model",
                "agent_run_ref": "run-1",
                "context_hash": "hash-1",
                "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
            }
        )
        self.assertEqual(proposal.state, "proposed")
        self.assertEqual(proposal.proposal_type, "match")
        self.assertEqual(proposal.amount, 1250.0)
        self.assertEqual(proposal.partner_id, self.partner_a)

        proposal.action_accept()

        self.assertEqual(proposal.state, "applied")
        self.assertEqual(proposal.decision_user_id, self.env.user)
        self.assertTrue(statement_line.is_reconciled)
        self.assertEqual(receivable.amount_residual, 0.0)
        self.assertTrue(receivable.reconciled)
        self.assertEqual(invoice.payment_state, "paid")

    def test_match_invoice_partial(self):
        _invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1000.0, partner=self.partner_a)
        proposal = self.proposal_model.create_from_payload(
            {
                "statement_line_id": statement_line.id,
                "lines": [{"move_line_id": receivable.id, "amount": 1000.0}],
            }
        )
        proposal.action_accept()
        self.assertTrue(statement_line.is_reconciled)
        self.assertEqual(receivable.amount_residual, 250.0)

    def test_writeoff_bank_fees(self):
        statement_line = self._create_statement_line(-32.58, ref="Bank Fees")
        proposal = self.proposal_model.create_from_payload(
            {
                "statement_line_id": statement_line.id,
                "confidence": 0.6,
                "explanation": "Bank fee, no open item.",
                "lines": [
                    {
                        "account_id": self.expense_account.id,
                        "amount": 32.58,
                        "label": "Bank fees",
                    }
                ],
            }
        )
        self.assertEqual(proposal.proposal_type, "adjustment")
        proposal.action_accept()
        self.assertTrue(statement_line.is_reconciled)
        expense_lines = statement_line.move_id.line_ids.filtered(
            lambda line: line.account_id == self.expense_account
        )
        self.assertAlmostEqual(sum(expense_lines.mapped("balance")), 32.58)

    def test_reject(self):
        _invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1250.0)
        proposal = self.proposal_model.create_from_payload(
            {
                "statement_line_id": statement_line.id,
                "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
            }
        )
        proposal.decision_note = "Wrong invoice"
        proposal.action_reject()
        self.assertEqual(proposal.state, "rejected")
        self.assertFalse(statement_line.is_reconciled)
        self.assertEqual(receivable.amount_residual, 1250.0)

    def test_amount_must_match_statement_line(self):
        _invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1250.0)
        with self.assertRaises(ValidationError):
            self.proposal_model.create_from_payload(
                {
                    "statement_line_id": statement_line.id,
                    "lines": [{"move_line_id": receivable.id, "amount": 1000.0}],
                }
            )

    def test_amount_cannot_exceed_residual(self):
        _invoice, receivable = self._create_invoice(500.0)
        statement_line = self._create_statement_line(700.0)
        with self.assertRaises(ValidationError) as error:
            self.proposal_model.create_from_payload(
                {
                    "statement_line_id": statement_line.id,
                    "lines": [{"move_line_id": receivable.id, "amount": 700.0}],
                }
            )
        self.assertIn("exceeds the residual", str(error.exception))
        # Once the entry is paid, it cannot be proposed again.
        other_line = self._create_statement_line(500.0, ref="Other")
        first = self.proposal_model.create_from_payload(
            {
                "statement_line_id": other_line.id,
                "lines": [{"move_line_id": receivable.id, "amount": 500.0}],
            }
        )
        first.action_accept()
        self.assertEqual(receivable.amount_residual, 0.0)
        with self.assertRaises(ValidationError) as error:
            self.proposal_model.create_from_payload(
                {
                    "statement_line_id": statement_line.id,
                    "lines": [{"move_line_id": receivable.id, "amount": 700.0}],
                }
            )
        self.assertIn("already reconciled", str(error.exception))

    def test_supersede_and_idempotency(self):
        _invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1250.0)
        payload = {
            "statement_line_id": statement_line.id,
            "context_hash": "hash-a",
            "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
        }
        first = self.proposal_model.create_from_payload(payload)
        second_payload = dict(payload, context_hash="hash-b")
        second = self.proposal_model.create_from_payload(second_payload)
        self.assertEqual(first.state, "superseded")
        self.assertEqual(second.state, "proposed")
        # Replaying the accepted run returns the same proposal.
        second.action_accept()
        replay = self.proposal_model.create_from_payload(second_payload)
        self.assertEqual(replay, second)
        self.assertEqual(
            self.proposal_model.search_count(
                [("statement_line_id", "=", statement_line.id)]
            ),
            2,
        )

    def test_stale_when_line_already_reconciled(self):
        _invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1250.0)
        proposal = self.proposal_model.create_from_payload(
            {
                "statement_line_id": statement_line.id,
                "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
            }
        )
        proposal.action_accept()
        # Simulate a proposal left in 'proposed' after the line was reconciled.
        proposal.write({"state": "proposed"})
        proposal.action_accept()
        self.assertEqual(proposal.state, "stale")
        self.assertEqual(statement_line.proposal_count, 1)

    def test_cannot_match_statement_line_entries(self):
        statement_line = self._create_statement_line(1250.0)
        suspense_line = statement_line.move_id.line_ids.filtered(
            lambda line: line.account_id
            == statement_line.journal_id.suspense_account_id
        )
        statement_line.journal_id.suspense_account_id.reconcile = True
        with self.assertRaises(ValidationError) as error:
            self.proposal_model.create_from_payload(
                {
                    "statement_line_id": statement_line.id,
                    "lines": [{"move_line_id": suspense_line.id, "amount": 1250.0}],
                }
            )
        self.assertIn("belongs to the statement line itself", str(error.exception))
