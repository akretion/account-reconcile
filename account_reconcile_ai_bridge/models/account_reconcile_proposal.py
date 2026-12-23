# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.ai_tool.tools import aitool


class AccountReconcileProposal(models.Model):
    _inherit = "account.reconcile.proposal"

    ai_request_id = fields.Many2one(
        "account.reconcile.ai.request",
        string="AI Request",
        readonly=True,
        index=True,
        ondelete="set null",
        check_company=True,
    )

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
        request._ai_check_access()
        return request._get_worklist()

    @aitool(
        input_schema={
            "request_id": {
                "type": "integer",
                "description": "ID of the account.reconcile.ai.request being "
                "processed; the statement line must belong to it.",
            },
            "payload": {
                "type": "object",
                "description": "Reconciliation proposal payload: statement_line_id, "
                "lines ([{move_line_id, amount}]), confidence, explanation, "
                "evidence, warnings, agent_name, context_hash.",
            },
        },
        output_schema={
            "id": {"type": "integer"},
            "name": {"type": "string"},
            "state": {"type": "string"},
            "proposal_type": {"type": "string"},
        },
        required_inputs=["request_id", "payload"],
    )
    def _ai_reconciliation_create_proposal(
        self, request_id=None, payload=None, **kwargs
    ):
        """Create a reconciliation proposal scoped to an AI request.

        The statement line must belong to the request and the run reference is
        derived server-side from the request, so an agent cannot create
        proposals outside its worklist or spoof the attribution.
        """
        if not isinstance(payload, dict):
            raise UserError(self.env._("payload must be an object."))
        try:
            request = self.env["account.reconcile.ai.request"].browse(
                int(request_id or 0)
            )
        except (TypeError, ValueError) as error:
            raise UserError(self.env._("request_id must be an integer.")) from error
        if not request.exists():
            raise UserError(self.env._("Unknown reconciliation request id."))
        request._ai_check_access()
        if request.state not in ("sent", "processing"):
            raise UserError(
                self.env._(
                    "Request %s is not active (state: %s).",
                    request.name,
                    request.state,
                )
            )
        try:
            statement_line_id = int(payload.get("statement_line_id") or 0)
        except (TypeError, ValueError) as error:
            raise UserError(
                self.env._("statement_line_id must be an integer.")
            ) from error
        if statement_line_id not in request.statement_line_ids.ids:
            raise UserError(
                self.env._(
                    "Bank statement line %(line)s is not part of request %(name)s.",
                    line=statement_line_id,
                    name=request.name,
                )
            )
        scoped_payload = dict(payload)
        scoped_payload["agent_run_ref"] = request.name
        proposal = self.create_from_payload(scoped_payload)
        if not proposal.ai_request_id:
            proposal.ai_request_id = request.id
        return {
            "id": proposal.id,
            "name": proposal.name,
            "state": proposal.state,
            "proposal_type": proposal.proposal_type,
        }
