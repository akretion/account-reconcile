# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command


def post_init_hook(env):
    """Give the reconciliation tool to the active agents.

    Tools are otherwise assigned explicitly (a tool that writes must not reach
    an agent by accident); the agent that runs bank reconciliation work needs
    to see this one straight away.
    """
    tools = env["ai.tool"].search(
        [
            (
                "name",
                "in",
                [
                    "get_reconciliation_worklist",
                    "create_reconciliation_proposal",
                ],
            )
        ]
    )
    agents = env["ai.bridge.agent"].search([])
    for agent in agents:
        missing = tools - agent.tool_ids
        if missing:
            agent.write({"tool_ids": [Command.link(tool.id) for tool in missing]})
