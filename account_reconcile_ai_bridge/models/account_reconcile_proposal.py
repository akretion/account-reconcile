# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models
from odoo.exceptions import UserError

from odoo.addons.ai_tool.tools import aitool


class AccountReconcileProposal(models.Model):
    _inherit = "account.reconcile.proposal"

    @aitool(
        input_schema={
            "request_id": {
                "type": "integer",
                "description": "ID of the account.reconcile.ai.request to work on.",
            },
        },
        output_schema={},
        required_inputs=["request_id"],
    )
    def _ai_reconciliation_worklist(self, request_id=None, **kwargs):
        """Statement lines, candidate entries and accounts for one request."""
        Request = self.env["account.reconcile.ai.request"]
        try:
            request = Request.browse(int(request_id)).exists()
        except (TypeError, ValueError):
            request = Request.browse()
        if not request:
            raise UserError(self.env._("Unknown reconciliation request id."))
        return request._get_worklist()

    @aitool(
        input_schema={
            "payload": {
                "type": "object",
                "description": "Reconciliation proposal payload: statement_line_id, "
                "lines ([{move_line_id, amount}] or [{account_id, amount, label}]), "
                "confidence, explanation, evidence, warnings, agent_name, "
                "agent_run_ref, context_hash.",
            },
        },
        output_schema={
            "id": {"type": "integer"},
            "name": {"type": "string"},
            "state": {"type": "string"},
            "proposal_type": {"type": "string"},
        },
        required_inputs=["payload"],
    )
    def _ai_reconciliation_create_proposal(self, payload=None, **kwargs):
        """Create a reconciliation proposal through the validated ingest path."""
        if not isinstance(payload, dict):
            raise UserError(self.env._("payload must be an object."))
        proposal = self.create_from_payload(payload)
        return {
            "id": proposal.id,
            "name": proposal.name,
            "state": proposal.state,
            "proposal_type": proposal.proposal_type,
        }
