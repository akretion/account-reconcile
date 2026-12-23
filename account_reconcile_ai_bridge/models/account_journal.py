# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    ai_reconcile_enabled = fields.Boolean(
        string="AI reconciliation requests",
        help="The scheduled action asks the AI agent for reconciliation "
        "proposals on the unreconciled statement lines of this journal.",
    )
