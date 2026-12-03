# Copyright 2026 Akretion
# @author Benoît Guillot <benoit.guillot@akretion.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import Command
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestForceCurrencyRate(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.company
        company_currency = cls.company.currency_id.name
        cls.foreign_currency = cls.env.ref(
            "base.EUR" if company_currency == "USD" else "base.USD"
        )
        cls.foreign_currency.active = True
        cls.env["res.currency.rate"].create(
            {
                "currency_id": cls.foreign_currency.id,
                "rate": 0.8,
                "name": "2020-01-01",
                "company_id": cls.company.id,
            }
        )
        cls.bank_journal = cls.env["account.journal"].create(
            {
                "name": "Test Bank",
                "type": "bank",
                "code": "TBNK",
                "currency_id": cls.foreign_currency.id,
            }
        )
        cls.local_journal = cls.env["account.journal"].create(
            {"name": "Test Bank local", "type": "bank", "code": "TBNL"}
        )
        cls.liquidity_account = cls.env["account.account"].create(
            {
                "name": "Test Bank Account",
                "code": "101999",
                "account_type": "asset_cash",
                "company_ids": [Command.link(cls.company.id)],
            }
        )
        for journal in (cls.bank_journal, cls.local_journal):
            journal.suspense_account_id = (
                cls.company.account_journal_suspense_account_id
            )
            journal.default_account_id = cls.liquidity_account

    def _create_line(self, amount, journal=None):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": (journal or self.bank_journal).id,
                "date": "2026-01-15",
                "payment_ref": "Test transaction",
                "amount": amount,
            }
        )

    def _lines(self, statement_line):
        return statement_line.move_id.line_ids.filtered(
            lambda ln: ln.account_id == self.liquidity_account
        )

    def test_rate_computed(self):
        line = self._create_line(100.0)
        self.assertAlmostEqual(line.currency_rate, 0.8)
        self.assertEqual(self._lines(line).balance, 125.0)

    def test_force_rate(self):
        line = self._create_line(100.0)
        line.currency_rate = 1.25
        self.assertAlmostEqual(line.currency_rate, 1.25)
        liquidity_lines = self._lines(line)
        self.assertEqual(liquidity_lines.amount_currency, 100.0)
        self.assertEqual(liquidity_lines.balance, 80.0)
        counterpart_lines = line.move_id.line_ids - liquidity_lines
        self.assertEqual(counterpart_lines.balance, -80.0)

    def test_no_rate_with_company_currency(self):
        line = self._create_line(100.0, journal=self.local_journal)
        self.assertFalse(line.currency_rate)
        self.assertEqual(self._lines(line).balance, 100.0)

    def test_onchange_rate_updates_reconcile_data(self):
        line = self._create_line(100.0)
        line.reconcile_data_info = line._default_reconcile_data()
        with Form(
            line,
            view="account_reconcile_oca.bank_statement_line_form_reconcile_view",
        ) as form:
            form.currency_rate = 1.25
            data = form.reconcile_data_info["data"]
        liquidity = [d for d in data if d["kind"] == "liquidity"]
        self.assertEqual(liquidity[0]["amount"], 80.0)
        suspense = [d for d in data if d["kind"] == "suspense"]
        self.assertEqual(suspense[0]["amount"], -80.0)

    def test_onchange_rate_updates_manual_amount(self):
        line = self._create_line(100.0)
        line.reconcile_data_info = line._default_reconcile_data()
        liquidity = [
            d for d in line.reconcile_data_info["data"] if d["kind"] == "liquidity"
        ]
        self.env["ir.ui.view"].create(
            {
                "name": "test manual reference visible",
                "model": "account.bank.statement.line",
                "inherit_id": self.env.ref(
                    "account_reconcile_oca.bank_statement_line_form_reconcile_view"
                ).id,
                "arch": """
                    <data>
                        <field name="manual_reference" position="attributes">
                            <attribute name="invisible">0</attribute>
                        </field>
                    </data>
                """,
            }
        )
        with Form(
            line,
            view="account_reconcile_oca.bank_statement_line_form_reconcile_view",
        ) as form:
            form.manual_reference = liquidity[0]["reference"]
            self.assertEqual(form.manual_amount, 125.0)
            form.currency_rate = 1.25
            self.assertEqual(form.manual_amount, 80.0)

    def test_currency_rate_rounded_on_four_digits(self):
        line = self._create_line(100.0)
        line.currency_rate = 1.23456
        self.assertAlmostEqual(line.currency_rate, 1.2346)

    def test_currency_rate_in_views(self):
        user = new_test_user(
            self.env,
            login="multi_currency_user",
            groups=(
                "base.group_user,account.group_account_invoice,"
                "base.group_multi_currency"
            ),
        )
        views = [
            ("form", None),
            ("list", None),
            (
                "form",
                self.env.ref(
                    "account_reconcile_oca.bank_statement_line_form_reconcile_view"
                ).id,
            ),
        ]
        for view_type, view_id in views:
            arch = (
                self.env["account.bank.statement.line"]
                .with_user(user)
                .get_view(view_type=view_type, view_id=view_id)["arch"]
            )
            self.assertIn('name="currency_rate"', arch)
        reconcile_arch = self.env["account.bank.statement.line"].get_view(
            view_type="form",
            view_id=self.env.ref(
                "account_reconcile_oca.bank_statement_line_form_reconcile_view"
            ).id,
        )["arch"]
        self.assertIn("manual_kind == 'liquidity'", reconcile_arch)
