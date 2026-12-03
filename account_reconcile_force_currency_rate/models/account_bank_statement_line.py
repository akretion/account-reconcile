# Copyright 2026 Akretion
# @author Benoît Guillot <benoit.guillot@akretion.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    currency_rate = fields.Float(
        string="Exchange Rate",
        compute="_compute_currency_rate",
        store=True,
        readonly=False,
        digits=(16, 4),
        help="Currency rate from the company currency to the journal currency.\n"
        "Change it to force the rate of this transaction: the amounts in the "
        "company currency are then recomputed with this rate.",
    )
    is_same_currency = fields.Boolean(
        compute="_compute_is_same_currency",
        help="Technical field: the journal currency is the company currency.",
    )

    @api.depends("currency_id", "company_id")
    def _compute_is_same_currency(self):
        for line in self:
            line.is_same_currency = line.currency_id == line.company_id.currency_id

    @api.depends("currency_id", "company_id", "date")
    def _compute_currency_rate(self):
        for line in self:
            if line.is_same_currency:
                line.currency_rate = 0.0
            else:
                line.currency_rate = line.currency_id._get_conversion_rate(
                    line.company_id.currency_id,
                    line.currency_id,
                    line.company_id,
                    line.date,
                )

    def _get_company_amount(self):
        self.ensure_one()
        return self.company_id.currency_id.round(self.amount / self.currency_rate)

    def _prepare_move_line_default_vals(self, counterpart_account_id=None):
        vals_list = super()._prepare_move_line_default_vals(counterpart_account_id)
        if not self.is_same_currency and self.currency_rate:
            company_amount = self._get_company_amount()
            liquidity_vals, counterpart_vals = vals_list
            liquidity_vals.update(
                {
                    "debit": company_amount if company_amount > 0.0 else 0.0,
                    "credit": -company_amount if company_amount < 0.0 else 0.0,
                }
            )
            counterpart_vals.update(
                {
                    "debit": -company_amount if company_amount < 0.0 else 0.0,
                    "credit": company_amount if company_amount > 0.0 else 0.0,
                }
            )
        return vals_list

    def _synchronize_to_moves(self, changed_fields):
        if "currency_rate" in changed_fields:
            # The amounts in the company currency depend on the rate: rebuild
            # the journal items the same way a change of amount does.
            changed_fields = changed_fields | {"amount"}
        return super()._synchronize_to_moves(changed_fields)

    @api.onchange("currency_rate")
    def _onchange_currency_rate(self):
        """Update the amounts displayed in the reconciliation widget."""
        if self.is_same_currency or not self.currency_rate:
            return
        company_amount = self._get_company_amount()
        data = []
        for line in self.reconcile_data_info.get("data", []):
            if line["kind"] == "liquidity" and line.get("id"):
                line = dict(
                    line,
                    amount=company_amount,
                    net_amount=0.0,
                    debit=company_amount if company_amount > 0.0 else 0.0,
                    credit=-company_amount if company_amount < 0.0 else 0.0,
                )
            data.append(line)
        self.reconcile_data_info = self._recompute_suspense_line(
            data,
            self.reconcile_data_info["reconcile_auxiliary_id"],
            self.manual_reference,
        )
        # the amount of the liquidity line shown in the manual operation tab is
        # expressed in the company currency: it follows the forced rate
        if self.manual_kind == "liquidity":
            self.manual_amount = company_amount
