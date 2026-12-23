# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Account Reconciliation AI Proposals - AI Bridge",
    "summary": """
        Trigger the reconciliation AI agent outside chat (server action, cron)
        and let it write reconciliation proposals through a declared tool""",
    "version": "18.0.1.0.0",
    "license": "AGPL-3",
    "author": "Akretion,Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/account-reconcile",
    "depends": [
        "account_reconcile_ai",
        "ai_oca_bridge_agent",
        "ai_oca_bridge_agent_ai_tool",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule.xml",
        "data/ir_sequence.xml",
        "data/ai_tool_data.xml",
        "data/ir_cron.xml",
        "data/server_action.xml",
        "views/account_reconcile_ai_request_views.xml",
        "views/account_journal_views.xml",
    ],
    "installable": True,
    "application": False,
}
