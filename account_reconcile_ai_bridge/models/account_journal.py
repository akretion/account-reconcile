# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command, api, fields, models

TOOL_NAMES = [
    "get_reconciliation_worklist",
    "create_reconciliation_proposal",
    "create_reconciliation_rule_proposal",
]


class AccountJournal(models.Model):
    _inherit = "account.journal"

    ai_reconcile_agent_id = fields.Many2one(
        "ai.bridge.agent",
        string="AI reconciliation agent",
        check_company=True,
        help="Agent asked for reconciliation proposals on the unreconciled "
        "statement lines of this journal (server action, button and scheduled "
        "action). Setting it also grants the reconciliation tools to the agent.",
    )

    def _ai_reconcile_link_tools(self):
        tools = self.env["ai.tool"].sudo().search([("name", "in", TOOL_NAMES)])
        for agent in self.mapped("ai_reconcile_agent_id"):
            missing = tools - agent.tool_ids
            if missing:
                agent.sudo().write(
                    {"tool_ids": [Command.link(tool.id) for tool in missing]}
                )

    @api.model_create_multi
    def create(self, vals_list):
        journals = super().create(vals_list)
        journals._ai_reconcile_link_tools()
        return journals

    def write(self, vals):
        result = super().write(vals)
        if "ai_reconcile_agent_id" in vals:
            self._ai_reconcile_link_tools()
        return result
