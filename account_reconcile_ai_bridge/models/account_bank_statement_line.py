# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    def action_request_ai_reconciliation(self):
        """Server action / button: ask the AI agent for proposals on these lines."""
        lines = self.filtered(lambda line: not line.is_reconciled)
        if not lines:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("AI reconciliation"),
                    "message": self.env._(
                        "No unreconciled bank statement line is selected."
                    ),
                    "type": "warning",
                },
            }
        request = self.env["account.reconcile.ai.request"].create_from_lines(lines)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("AI reconciliation request sent"),
                "message": request.name,
                "type": "success",
                "next": {
                    "type": "ir.actions.act_window",
                    "res_model": "account.reconcile.ai.request",
                    "res_id": request.id,
                    "views": [[False, "form"]],
                },
            },
        }
