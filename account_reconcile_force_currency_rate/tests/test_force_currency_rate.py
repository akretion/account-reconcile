# Copyright 2026 Akretion
# @author Benoît Guillot <benoit.guillot@akretion.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import Command
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestForceCurrencyRate(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.company
        cls.foreign_currency = cls.env.ref(
            "base.EUR"
            if cls.company.currency_id == cls.env.ref("base.USD")
            else "base.USD"
        )
        cls.foreign_currency.active = True
        cls.bank_journal = cls.env["account.journal"].create(
            {"name": "Test Bank", "type": "bank", "code": "TBNK"}
        )
        cls.bank_journal.suspense_account_id = (
            cls.company.account_journal_suspense_account_id
        )
        cls.liquidity_account = cls.env["account.account"].create(
            {
                "name": "Test Bank Account",
                "code": "101999",
                "account_type": "asset_cash",
                "company_ids": [Command.link(cls.company.id)],
            }
        )
        cls.bank_journal.default_account_id = cls.liquidity_account

    def _create_line(self, amount, amount_currency=0.0):
        vals = {
            "journal_id": self.bank_journal.id,
            "date": "2026-01-15",
            "payment_ref": "Test transaction",
            "amount": amount,
        }
        if amount_currency:
            vals.update(
                {
                    "amount_currency": amount_currency,
                    "foreign_currency_id": self.foreign_currency.id,
                }
            )
        return self.env["account.bank.statement.line"].create(vals)

    def test_compute_rate(self):
        line = self._create_line(-100.0, -108.0)
        self.assertAlmostEqual(line.currency_rate, 1.08)

    def test_no_foreign_currency(self):
        line = self._create_line(-50.0)
        self.assertFalse(line.currency_rate)

    def test_force_rate(self):
        line = self._create_line(-100.0, -108.0)
        line.currency_rate = 1.25
        self.assertEqual(line.amount, -100.0)
        self.assertEqual(line.amount_currency, -125.0)
        self.assertAlmostEqual(line.currency_rate, 1.25)
        # The accounting move of the statement line is kept in sync
        liquidity_lines = line.move_id.line_ids.filtered(
            lambda ln: ln.account_id == self.liquidity_account
        )
        self.assertEqual(liquidity_lines.amount_currency, -100.0)
        self.assertEqual(liquidity_lines.balance, -100.0)
        counterpart = line.move_id.line_ids.filtered(
            lambda ln: ln.currency_id == self.foreign_currency
        )
        self.assertEqual(counterpart.amount_currency, 125.0)

    def test_currency_rate_in_views(self):
        user = new_test_user(
            self.env,
            login="multi_currency_user",
            groups="base.group_user,account.group_account_invoice,base.group_multi_currency",
        )
        for view_type in ("form", "list"):
            arch = (
                self.env["account.bank.statement.line"]
                .with_user(user)
                .get_view(view_type=view_type)["arch"]
            )
            self.assertIn('name="currency_rate"', arch)
