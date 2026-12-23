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
                "amount": amount,
                "partner_id": partner.id if partner else False,
            }
        )

    def _create_invoice(self, amount=1250.0, partner=None):
        invoice = self.init_invoice(
            "out_invoice",
            partner=partner or self.partner_a,
            amounts=[amount],
            taxes=[],
            post=True,
        )
        return (
            invoice,
            invoice.line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable"
            )[:1],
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

    def test_adjustments_are_refused(self):
        statement_line = self._create_statement_line(-32.58, ref="Bank Fees")
        with self.assertRaises(ValidationError) as error:
            self.proposal_model.create_from_payload(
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
        self.assertIn("Adjustment proposals", str(error.exception))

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

    def test_duplicate_counterpart_over_consumption_refused(self):
        _invoice, receivable = self._create_invoice(600.0)
        statement_line = self._create_statement_line(1000.0)
        with self.assertRaises(ValidationError) as error:
            self.proposal_model.create_from_payload(
                {
                    "statement_line_id": statement_line.id,
                    "lines": [
                        {"move_line_id": receivable.id, "amount": 500.0},
                        {"move_line_id": receivable.id, "amount": 500.0},
                    ],
                }
            )
        message = str(error.exception)
        self.assertIn("residual is only", message)

    def test_foreign_currency_statement_line_refused(self):
        eur = self.env.ref("base.EUR")
        # Avoid the multi-currency group toggle of a normal write in tests.
        self.env.cr.execute("UPDATE res_currency SET active = true WHERE name = 'EUR'")
        eur.invalidate_recordset(["active"])
        statement_line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank_journal.id,
                "date": "2026-12-23",
                "payment_ref": "EUR payment",
                "amount": 100.0,
                "foreign_currency_id": eur.id,
                "amount_currency": 110.0,
            }
        )
        _invoice, receivable = self._create_invoice(100.0)
        with self.assertRaises(ValidationError) as error:
            self.proposal_model.create_from_payload(
                {
                    "statement_line_id": statement_line.id,
                    "lines": [{"move_line_id": receivable.id, "amount": 100.0}],
                }
            )
        self.assertIn("foreign currency", str(error.exception).lower())

    def test_replay_while_open_is_idempotent(self):
        _invoice, receivable = self._create_invoice(1250.0)
        statement_line = self._create_statement_line(1250.0)
        payload = {
            "statement_line_id": statement_line.id,
            "context_hash": "hash-open",
            "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
        }
        first = self.proposal_model.create_from_payload(payload)
        again = self.proposal_model.create_from_payload(payload)
        self.assertEqual(first, again)
        self.assertEqual(first.state, "proposed")
        self.assertEqual(
            self.proposal_model.search_count(
                [("statement_line_id", "=", statement_line.id)]
            ),
            1,
        )

    def test_keep_mode_accept(self):
        _invoice, receivable = self._create_invoice(1250.0)
        self.bank_journal.reconcile_mode = "keep"
        self.bank_journal.suspense_account_id.reconcile = True
        statement_line = self._create_statement_line(1250.0, partner=self.partner_a)
        proposal = self.proposal_model.create_from_payload(
            {
                "statement_line_id": statement_line.id,
                "lines": [{"move_line_id": receivable.id, "amount": 1250.0}],
            }
        )
        proposal.action_accept()
        self.assertEqual(proposal.state, "applied")
        self.assertTrue(statement_line.is_reconciled)
        self.assertTrue(receivable.reconciled)
        self.assertEqual(receivable.amount_residual, 0.0)

    def test_cannot_match_statement_line_entries(self):
        statement_line = self._create_statement_line(1250.0)
        suspense_line = statement_line.move_id.line_ids.filtered(
            lambda line: (
                line.account_id == statement_line.journal_id.suspense_account_id
            )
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

    def test_bulk_accept_via_server_action(self):
        _inv1, recv1 = self._create_invoice(100.0, partner=self.partner_a)
        _inv2, recv2 = self._create_invoice(200.0, partner=self.partner_a)
        sl1 = self._create_statement_line(100.0, partner=self.partner_a)
        sl2 = self._create_statement_line(200.0, partner=self.partner_a)
        p1 = self.proposal_model.create_from_payload(
            {
                "statement_line_id": sl1.id,
                "lines": [{"move_line_id": recv1.id, "amount": 100.0}],
            }
        )
        p2 = self.proposal_model.create_from_payload(
            {
                "statement_line_id": sl2.id,
                "lines": [{"move_line_id": recv2.id, "amount": 200.0}],
            }
        )
        action = self.env.ref("account_reconcile_ai.action_server_proposal_accept")
        result = action.with_context(
            active_model="account.reconcile.proposal",
            active_ids=[p1.id, p2.id],
        ).run()
        self.assertEqual(result["tag"], "display_notification")
        self.assertEqual(p1.state, "applied")
        self.assertEqual(p2.state, "applied")
        self.assertTrue(sl1.is_reconciled)
        self.assertTrue(sl2.is_reconciled)
        self.assertIn("2 proposal(s) reconciled", result["params"]["message"])

    def test_bulk_accept_keeps_applied_ones_on_failure(self):
        _inv1, recv1 = self._create_invoice(100.0, partner=self.partner_a)
        _inv2, recv2 = self._create_invoice(200.0, partner=self.partner_a)
        sl1 = self._create_statement_line(100.0, partner=self.partner_a)
        sl2 = self._create_statement_line(200.0, partner=self.partner_a)
        p1 = self.proposal_model.create_from_payload(
            {
                "statement_line_id": sl1.id,
                "lines": [{"move_line_id": recv1.id, "amount": 100.0}],
            }
        )
        p2 = self.proposal_model.create_from_payload(
            {
                "statement_line_id": sl2.id,
                "lines": [{"move_line_id": recv2.id, "amount": 200.0}],
            }
        )
        p1.action_accept()
        result = (p1 | p2).action_accept()
        self.assertEqual(p1.state, "applied")
        self.assertEqual(p2.state, "applied")
        self.assertTrue(sl2.is_reconciled)
        self.assertIn(
            "1 proposal(s) reconciled, 0 stale, 1 failed", result["params"]["message"]
        )

    def test_bulk_reject(self):
        _inv1, recv1 = self._create_invoice(100.0, partner=self.partner_a)
        _inv2, recv2 = self._create_invoice(200.0, partner=self.partner_a)
        sl1 = self._create_statement_line(100.0, partner=self.partner_a)
        sl2 = self._create_statement_line(200.0, partner=self.partner_a)
        p1 = self.proposal_model.create_from_payload(
            {
                "statement_line_id": sl1.id,
                "lines": [{"move_line_id": recv1.id, "amount": 100.0}],
            }
        )
        p2 = self.proposal_model.create_from_payload(
            {
                "statement_line_id": sl2.id,
                "lines": [{"move_line_id": recv2.id, "amount": 200.0}],
            }
        )
        result = (p1 | p2).action_reject()
        self.assertEqual(p1.state, "rejected")
        self.assertEqual(p2.state, "rejected")
        self.assertFalse(sl1.is_reconciled)
        self.assertFalse(sl2.is_reconciled)
        self.assertIn("2 proposal(s) rejected", result["params"]["message"])
