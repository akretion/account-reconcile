# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import _, fields, models
from odoo.exceptions import UserError

from odoo.addons.ai_tool.tools import aitool


class AccountReconcileRuleProposal(models.Model):
    _inherit = "account.reconcile.rule.proposal"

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
                "description": "ID of the account.reconcile.ai.request being "
                "processed.",
            },
            "payload": {
                "type": "object",
                "description": "Rule proposal payload: rule (account.reconcile.model "
                "field names: name, rule_type, match_label/_param, "
                "match_note/_param, match_amount(_min|_max), match_nature, "
                "match_journal_ids, match_partner_ids, line_ids), confidence, "
                "explanation, evidence, warnings, agent_name, context_hash, "
                "source_proposal_ids.",
            },
        },
        output_schema={
            "id": {"type": "integer"},
            "name": {"type": "string"},
            "state": {"type": "string"},
            "rule_type": {"type": "string"},
        },
        required_inputs=["request_id", "payload"],
    )
    def _ai_reconciliation_create_rule_proposal(
        self, request_id=None, payload=None, **kwargs
    ):
        """Create a reconciliation rule proposal scoped to an AI request."""
        if not isinstance(payload, dict):
            raise UserError(_("payload must be an object."))
        request = (
            self.env["account.reconcile.ai.request"]
            .browse(int(request_id or 0))
            .exists()
        )
        if not request:
            raise UserError(_("Unknown reconciliation request id."))
        request._ai_check_access()
        if request.state not in ("sent", "processing"):
            raise UserError(
                _(
                    "Request %(name)s is not active (state: %(state)s).",
                    name=request.name,
                    state=request.state,
                )
            )
        scoped_payload = dict(payload)
        scoped_payload["agent_run_ref"] = request.name
        scoped_payload["company_id"] = request.company_id.id
        proposal = self.create_from_payload(scoped_payload)
        if not proposal.ai_request_id:
            proposal.ai_request_id = request.id
        return {
            "id": proposal.id,
            "name": proposal.name,
            "state": proposal.state,
            "rule_type": proposal.rule_type,
        }
