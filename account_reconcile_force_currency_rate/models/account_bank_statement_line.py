# Copyright 2026 Akretion
# @author Benoît Guillot <benoit.guillot@akretion.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    currency_rate = fields.Float(
        string="Exchange Rate",
        compute="_compute_currency_rate",
        inverse="_inverse_currency_rate",
        store=True,
        readonly=False,
        digits=(12, 6),
        help="Rate between the journal currency and the foreign currency.\n"
        "Change it to force the rate of this transaction: the amount in the "
        "foreign currency is then recomputed from the amount in the journal "
        "currency.",
    )

    @api.depends("amount", "amount_currency", "foreign_currency_id")
    def _compute_currency_rate(self):
        for line in self:
            if line.foreign_currency_id and not line.currency_id.is_zero(line.amount):
                line.currency_rate = line.amount_currency / line.amount
            else:
                line.currency_rate = 0.0

    def _inverse_currency_rate(self):
        for line in self:
            if line.foreign_currency_id and line.currency_rate:
                line.amount_currency = line.foreign_currency_id.round(
                    line.amount * line.currency_rate
                )
