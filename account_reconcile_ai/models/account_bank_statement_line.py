# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    proposal_ids = fields.One2many(
        "account.reconcile.proposal", "statement_line_id", string="AI Proposals"
    )
    proposal_count = fields.Integer(compute="_compute_proposal_count")

    def _compute_proposal_count(self):
        for line in self:
            line.proposal_count = len(line.proposal_ids)
