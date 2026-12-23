# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

# Lifecycle of a proposal. A proposal is NEVER an accounting object: it only
# describes what the reconciliation engine should do once a human accepts it.
STATES = [
    ("proposed", "Proposed"),
    ("applied", "Applied"),
    ("rejected", "Rejected"),
    ("stale", "Stale"),
    ("superseded", "Superseded"),
]


class AccountReconcileProposal(models.Model):
    _name = "account.reconcile.proposal"
    _description = "Reconciliation Proposal"
    _inherit = ["mail.thread"]  # noqa: RUF012
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(default="/", readonly=True, copy=False, required=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    statement_line_id = fields.Many2one(
        "account.bank.statement.line",
        string="Bank Statement Line",
        required=True,
        ondelete="cascade",
        index=True,
        check_company=True,
        tracking=True,
    )
    journal_id = fields.Many2one(related="statement_line_id.journal_id", store=True)
    date = fields.Date(related="statement_line_id.date", store=True)
    amount = fields.Monetary(
        related="statement_line_id.amount",
        currency_field="currency_id",
    )
    currency_id = fields.Many2one(related="statement_line_id.currency_id")
    partner_id = fields.Many2one(
        "res.partner", string="Suggested Partner", check_company=True
    )
    state = fields.Selection(STATES, default="proposed", required=True, tracking=True)
    proposal_type = fields.Selection(
        [
            ("match", "Match existing entries"),
            ("adjustment", "Adjustment / Write-off"),
            ("mixed", "Mixed"),
        ],
        compute="_compute_proposal_type",
        store=True,
    )
    line_ids = fields.One2many(
        "account.reconcile.proposal.line", "proposal_id", string="Proposed Lines"
    )
    # --- AI provenance -------------------------------------------------------
    # ``confidence`` is the agent's own self-assessment. It is NOT a calibrated
    # probability: Odoo's acceptance checks are the authority, not this number.
    confidence = fields.Float(
        digits=(3, 2),
        help="Self-reported confidence from the agent. Not a calibrated "
        "probability; the acceptance checks are the control.",
    )
    explanation = fields.Text()
    evidence = fields.Text(help="Signals the agent relied on, one per line.")
    warnings = fields.Text()
    agent_name = fields.Char(string="Agent")
    agent_model = fields.Char(string="Model")
    agent_run_ref = fields.Char(string="Agent Run")
    context_hash = fields.Char(help="Hash of the context sent to the agent.")
    # --- Human decision ------------------------------------------------------
    decision_user_id = fields.Many2one("res.users", readonly=True)
    decision_date = fields.Datetime(readonly=True)
    decision_note = fields.Text()

    @api.depends("line_ids.counterpart_line_id")
    def _compute_proposal_type(self):
        for proposal in self:
            counterparts = proposal.line_ids.filtered(
                lambda line: line.counterpart_line_id
            )
            if not proposal.line_ids:
                proposal.proposal_type = False
            elif len(counterparts) == len(proposal.line_ids):
                proposal.proposal_type = "match"
            elif not counterparts:
                proposal.proposal_type = "adjustment"
            else:
                proposal.proposal_type = "mixed"

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "account.reconcile.proposal"
                )
        return super().create(vals_list)

    # --- Ingest --------------------------------------------------------------
    @api.model
    def create_from_payload(self, payload):
        """Create a proposal from a structured agent payload.

        Expected shape (amounts are positive, in company currency):
        {
            "statement_line_id": 1234,
            "confidence": 0.97,
            "explanation": "...",
            "evidence": ["exact_amount", "partner_match"],
            "warnings": [],
            "agent_name": "hermes",
            "agent_model": "...",
            "agent_run_ref": "...",
            "context_hash": "...",
            "lines": [
                {"move_line_id": 5678, "amount": 1000.0},
                {"account_id": 42, "partner_id": 7, "amount": 32.58,
                 "label": "Bank fees"},
            ],
        }
        A line with ``move_line_id`` matches an existing open item; a line with
        ``account_id`` and no ``move_line_id`` is an adjustment / write-off.
        """
        if not isinstance(payload, dict):
            raise ValidationError(self.env._("The proposal payload must be an object."))
        try:
            statement_line_id = int(payload["statement_line_id"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValidationError(
                self.env._("statement_line_id is required and must be an integer.")
            ) from error
        statement_line = self.env["account.bank.statement.line"].browse(
            statement_line_id
        )
        if not statement_line.exists():
            raise ValidationError(
                self.env._(
                    "Unknown bank statement line %(id)s.",
                    id=statement_line_id,
                )
            )
        if payload.get("context_hash") and self.search_count(
            [
                ("statement_line_id", "=", statement_line.id),
                ("context_hash", "=", payload["context_hash"]),
            ]
        ):
            # Idempotency: the same agent run is replayed on the same line,
            # whatever the current state of the line or of the proposal.
            return self.search(
                [
                    ("statement_line_id", "=", statement_line.id),
                    ("context_hash", "=", payload["context_hash"]),
                ],
                order="id",
                limit=1,
            )
        lines = payload.get("lines") or []
        if not isinstance(lines, list) or not lines:
            raise ValidationError(
                self.env._("A proposal must contain at least one line.")
            )
        specs = []
        for item in lines:
            if not isinstance(item, dict):
                raise ValidationError(self.env._("Each line must be an object."))
            try:
                amount = float(item.get("amount") or 0.0)
            except (TypeError, ValueError) as error:
                raise ValidationError(
                    self.env._("Line amount must be a number.")
                ) from error
            counterpart = self.env["account.move.line"]
            if item.get("move_line_id"):
                counterpart = self.env["account.move.line"].browse(
                    int(item["move_line_id"])
                )
                if not counterpart.exists():
                    raise ValidationError(
                        self.env._(
                            "Unknown account move line %(id)s.",
                            id=item["move_line_id"],
                        )
                    )
                account = counterpart.account_id
                partner = counterpart.partner_id
                if (
                    item.get("partner_id")
                    and partner
                    and int(item["partner_id"]) != partner.id
                ):
                    raise ValidationError(
                        self.env._(
                            "Line %(line)s: partner does not match the move line.",
                            line=item.get("move_line_id"),
                        )
                    )
            else:
                raise ValidationError(
                    self.env._(
                        "Adjustment proposals on an expense account are not "
                        "supported yet: they would bypass the tax computation of "
                        "the reconciliation models. Propose a match on an existing "
                        "entry, or leave the line without a proposal."
                    )
                )
            specs.append(
                {
                    "counterpart_line_id": counterpart,
                    "account_id": account,
                    "partner_id": partner,
                    "amount": amount,
                    "label": item.get("label"),
                }
            )
        errors = self._get_validation_errors(statement_line, specs)
        if errors:
            raise ValidationError("\n".join(errors))

        # One active proposal per statement line: older ones are superseded.
        self.search(
            [
                ("statement_line_id", "=", statement_line.id),
                ("state", "=", "proposed"),
            ]
        ).write(
            {
                "state": "superseded",
                "decision_date": fields.Datetime.now(),
                "decision_note": "Superseded by a newer proposal.",
            }
        )
        suggested_partner = statement_line.partner_id
        if not suggested_partner:
            partners = [spec["partner_id"] for spec in specs if spec["partner_id"]]
            if partners and all(p == partners[0] for p in partners):
                suggested_partner = partners[0]
        return self.create(
            {
                "statement_line_id": statement_line.id,
                "company_id": statement_line.company_id.id,
                "partner_id": suggested_partner.id if suggested_partner else False,
                "confidence": float(payload.get("confidence") or 0.0),
                "explanation": payload.get("explanation"),
                "evidence": self._format_text_list(payload.get("evidence")),
                "warnings": self._format_text_list(payload.get("warnings")),
                "agent_name": payload.get("agent_name"),
                "agent_model": payload.get("agent_model"),
                "agent_run_ref": payload.get("agent_run_ref"),
                "context_hash": payload.get("context_hash"),
                "line_ids": [
                    Command.create(
                        {
                            "sequence": index,
                            "counterpart_line_id": spec["counterpart_line_id"].id,
                            "account_id": spec["account_id"].id,
                            "partner_id": spec["partner_id"].id,
                            "amount": spec["amount"],
                            "label": spec["label"],
                        }
                    )
                    for index, spec in enumerate(specs, 1)
                ],
            }
        )

    @api.model
    def _format_text_list(self, value):
        if value is None or value is False:
            return False
        if isinstance(value, (list, tuple)):
            return "\n".join(str(item) for item in value)
        return str(value)

    # --- Validation ----------------------------------------------------------
    @api.model
    def _get_validation_errors(self, statement_line, specs):  # noqa: C901
        """Re-check that a set of lines is reconcilable right now.

        This is the whole point of the module: the agent proposes, Odoo decides
        what is technically and accounting-wise valid.
        """
        env = self.env
        errors = []
        company = statement_line.company_id
        currency = company.currency_id
        if statement_line.is_reconciled:
            errors.append(
                env._(
                    "Bank statement line %s is already reconciled.",
                    statement_line.display_name,
                )
            )
        if statement_line.currency_id != currency:
            errors.append(
                env._("Statement lines in a foreign currency are not supported yet.")
            )
        if statement_line.foreign_currency_id:
            errors.append(
                env._(
                    "Statement lines with a foreign currency amount are not "
                    "supported yet."
                )
            )
        _liquidity, _suspense, other_lines = statement_line._seek_for_lines()
        if other_lines:
            errors.append(
                env._(
                    "The statement line already has reconciliation lines; clear "
                    "the widget before accepting a proposal."
                )
            )
        if not specs:
            errors.append(env._("At least one proposal line is required."))
            return errors
        total = 0.0
        requested_by_counterpart = defaultdict(float)
        for index, spec in enumerate(specs, 1):
            amount = spec["amount"]
            counterpart = spec["counterpart_line_id"]
            account = spec["account_id"]
            if amount <= 0:
                errors.append(
                    env._("Line %s: amount must be positive (absolute value).", index)
                )
                continue
            total += amount
            if not counterpart:
                errors.append(
                    env._(
                        "Line %s: adjustment lines (account without an entry) are "
                        "not supported yet.",
                        index,
                    )
                )
                continue
            requested_by_counterpart[counterpart] += amount
            if counterpart.move_id == statement_line.move_id:
                errors.append(
                    env._(
                        "Line %s: the entry belongs to the statement line itself.",
                        index,
                    )
                )
            if counterpart.statement_line_id:
                errors.append(
                    env._(
                        "Line %s: the entry belongs to a bank statement "
                        "line; matching two statement lines is not "
                        "supported yet.",
                        index,
                    )
                )
            if counterpart.company_id != company:
                errors.append(
                    env._("Line %s: the entry belongs to another company.", index)
                )
            if counterpart.move_id.state != "posted":
                errors.append(env._("Line %s: the entry is not posted.", index))
            if counterpart.reconciled:
                errors.append(env._("Line %s: the entry is already reconciled.", index))
            if counterpart.account_id != account:
                errors.append(env._("Line %s: account mismatch with the entry.", index))
            if not account.reconcile:
                errors.append(env._("Line %s: the account is not reconcilable.", index))
            if counterpart.currency_id != currency:
                errors.append(
                    env._(
                        "Line %s: entries in a foreign currency are not supported yet.",
                        index,
                    )
                )
            residual = counterpart.amount_residual
            if residual * statement_line.amount <= 0:
                errors.append(
                    env._(
                        "Line %(index)s: the direction of the entry "
                        "(%(residual)s) is incompatible with the statement "
                        "line.",
                        index=index,
                        residual=residual,
                    )
                )
            if (
                float_compare(
                    amount,
                    abs(residual),
                    precision_rounding=currency.rounding,
                )
                > 0
            ):
                errors.append(
                    env._(
                        "Line %(index)s: amount %(amount)s exceeds the "
                        "residual %(residual)s of the entry.",
                        index=index,
                        amount=amount,
                        residual=abs(residual),
                    )
                )
            if (
                counterpart.partner_id
                and spec["partner_id"]
                and spec["partner_id"] != counterpart.partner_id
            ):
                errors.append(env._("Line %s: partner mismatch with the entry.", index))
        for counterpart, requested in requested_by_counterpart.items():
            if not counterpart.exists():
                continue
            if (
                float_compare(
                    requested,
                    abs(counterpart.amount_residual),
                    precision_rounding=currency.rounding,
                )
                > 0
            ):
                errors.append(
                    env._(
                        "The lines request %(requested)s on entry %(entry)s whose "
                        "residual is only %(residual)s.",
                        requested=requested,
                        entry=counterpart.display_name,
                        residual=abs(counterpart.amount_residual),
                    )
                )
        if (
            float_compare(
                total, abs(statement_line.amount), precision_rounding=currency.rounding
            )
            != 0
        ):
            errors.append(
                env._(
                    "The proposed lines total %(total)s but the statement line "
                    "amount is %(amount)s.",
                    total=total,
                    amount=abs(statement_line.amount),
                )
            )
        return errors

    def _line_specs(self):
        self.ensure_one()
        return [
            {
                "counterpart_line_id": line.counterpart_line_id,
                "account_id": line.account_id,
                "partner_id": line.partner_id,
                "amount": line.amount,
            }
            for line in self.line_ids
        ]

    # --- Decision ------------------------------------------------------------
    def _notify(self, message, notification_type="warning"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Reconciliation proposal"),
                "message": message,
                "type": notification_type,
                "sticky": False,
            },
        }

    def action_accept(self):
        """Accept the selected proposals (form button or list action)."""
        if len(self) == 1:
            return self._accept_one()
        applied = self.browse()
        stale = self.browse()
        failed = []
        for proposal in self:
            if proposal.state != "proposed":
                failed.append((proposal, self.env._("state is %s", proposal.state)))
                continue
            if proposal.statement_line_id.is_reconciled:
                proposal._mark_stale()
                stale |= proposal
                continue
            try:
                with self.env.cr.savepoint():
                    proposal._accept_one()
            except (UserError, ValidationError) as error:
                failed.append((proposal, str(error)))
            else:
                applied |= proposal
        return self._notify_bulk_result(applied, stale, failed)

    def _lock_for_acceptance(self):
        """Lock the proposal and the entries it touches, then refresh them.

        Two acceptances (or an acceptance and a reconciliation done by hand)
        can otherwise both validate the same residual in their own snapshot.
        """
        self.ensure_one()
        statement_line = self.statement_line_id
        counterpart_lines = self.line_ids.counterpart_line_id
        for recordset in (
            self,
            statement_line,
            statement_line.move_id,
            counterpart_lines,
        ):
            recordset.flush_recordset()
        self.env.cr.execute(
            "SELECT id FROM account_reconcile_proposal WHERE id = %s FOR UPDATE",
            [self.id],
        )
        lock_ids = tuple(
            sorted(set((counterpart_lines | statement_line.move_id.line_ids).ids))
        )
        if lock_ids:
            self.env.cr.execute(
                "SELECT id FROM account_move_line WHERE id IN %s "
                "ORDER BY id FOR UPDATE",
                [lock_ids],
            )
        self.invalidate_recordset()
        statement_line.invalidate_recordset()
        counterpart_lines.invalidate_recordset()

    def _accept_one(self):
        self.ensure_one()
        self._lock_for_acceptance()
        if self.state != "proposed":
            raise UserError(
                self.env._(
                    "Only a proposed reconciliation can be accepted "
                    "(current state: %s).",
                    self.state,
                )
            )
        if self.statement_line_id.is_reconciled:
            self._mark_stale()
            return self._notify(
                self.env._(
                    "The bank statement line is already reconciled; "
                    "the proposal was marked as stale."
                )
            )
        errors = self._get_validation_errors(self.statement_line_id, self._line_specs())
        if errors:
            raise ValidationError("\n".join(errors))
        self._apply_proposal()
        self.write(
            {
                "state": "applied",
                "decision_user_id": self.env.user.id,
                "decision_date": fields.Datetime.now(),
            }
        )
        self.message_post(
            body=self.env._(
                "Reconciliation applied on %s.", self.statement_line_id.display_name
            )
        )
        return True

    def _mark_stale(self):
        self.write(
            {
                "state": "stale",
                "decision_date": fields.Datetime.now(),
                "decision_note": self.env._(
                    "The bank statement line was reconciled in the meantime."
                ),
            }
        )

    def _notify_bulk_result(self, applied, stale, failed):
        message = self.env._(
            "%(applied)s proposal(s) reconciled, %(stale)s stale, %(failed)s failed.",
            applied=len(applied),
            stale=len(stale),
            failed=len(failed),
        )
        if failed:
            details = "; ".join(
                f"{proposal.name}: {error.splitlines()[0][:120]}"
                for proposal, error in failed[:3]
            )
            message = f"{message} {details}"
        return self._notify(message, "warning" if failed or stale else "success")

    def action_reject(self):
        """Reject the selected proposals (form button or list action)."""
        if len(self) == 1:
            self.ensure_one()
            if self.state != "proposed":
                raise UserError(
                    self.env._(
                        "Only a proposed reconciliation can be rejected "
                        "(current state: %s).",
                        self.state,
                    )
                )
            self._mark_rejected()
            return True
        rejected = self.filtered(lambda proposal: proposal.state == "proposed")
        if rejected:
            rejected._mark_rejected()
        skipped = len(self) - len(rejected)
        return self._notify(
            self.env._(
                "%(rejected)s proposal(s) rejected, %(skipped)s skipped.",
                rejected=len(rejected),
                skipped=skipped,
            ),
            "success" if not skipped else "warning",
        )

    def _mark_rejected(self):
        self.write(
            {
                "state": "rejected",
                "decision_user_id": self.env.user.id,
                "decision_date": fields.Datetime.now(),
            }
        )

    # --- Execution (delegated to account_reconcile_oca) ----------------------
    def _prepare_reconcile_data(self):
        """Build the OCA reconcile_data for the current proposal.

        The OCA module owns the widget data format and the actual accounting
        write (``reconcile_bank_line``); this module only translates a proposal
        into that format using the OCA line builders, so the result is what a
        user would get by reconciling manually in the widget (counterpart
        analytic distribution, partial amounts and original amounts included).
        """
        self.ensure_one()
        statement_line = self.statement_line_id
        data = []
        auxiliary_id = 1
        liquidity_lines, _suspense_lines, _other_lines = (
            statement_line._seek_for_lines()
        )
        for line in liquidity_lines:
            auxiliary_id, entries = statement_line._get_reconcile_line(
                line,
                "liquidity",
                reconcile_auxiliary_id=auxiliary_id,
                move=True,
            )
            data += entries
        sign = -1.0 if statement_line.amount > 0 else 1.0
        for proposal_line in self.line_ids.sorted("sequence"):
            if not proposal_line.counterpart_line_id:
                # Adjustments are refused by the validation; nothing to build.
                continue
            balance = sign * proposal_line.amount
            # max_amount is signed like the statement liquidity amount in the
            # widget, so that OCA caps partial counterparts in both directions.
            auxiliary_id, entries = statement_line._get_reconcile_line(
                proposal_line.counterpart_line_id,
                "other",
                is_counterpart=True,
                max_amount=-balance,
                reconcile_auxiliary_id=auxiliary_id,
                move=True,
            )
            data += entries
        return data, auxiliary_id

    def _apply_proposal(self):
        self.ensure_one()
        statement_line = self.statement_line_id
        company_currency = statement_line.company_id.currency_id
        residual_before = {
            line.counterpart_line_id: abs(line.counterpart_line_id.amount_residual)
            for line in self.line_ids
            if line.counterpart_line_id
        }
        data, auxiliary_id = self._prepare_reconcile_data()
        result = statement_line._recompute_suspense_line(
            data, auxiliary_id, statement_line.manual_reference
        )
        if not result.get("can_reconcile"):
            raise UserError(
                self.env._(
                    "The reconciliation engine refused the proposed lines for %s.",
                    statement_line.display_name,
                )
            )
        statement_line.reconcile_data_info = result
        statement_line.can_reconcile = True
        statement_line.reconcile_bank_line()
        if not statement_line.is_reconciled:
            raise UserError(
                self.env._(
                    "The reconciliation of %s did not complete.",
                    statement_line.display_name,
                )
            )
        # Verify the allocations, not only the statement line flag: a partial
        # or duplicate allocation could otherwise leave a counterpart open.
        for proposal_line in self.line_ids:
            counterpart = proposal_line.counterpart_line_id
            if not counterpart:
                continue
            counterpart.invalidate_recordset()
            if not (counterpart.matched_credit_ids or counterpart.matched_debit_ids):
                raise UserError(
                    self.env._(
                        "Entry %s was not reconciled by the proposed lines.",
                        counterpart.display_name,
                    )
                )
            if (
                float_compare(
                    proposal_line.amount,
                    residual_before[counterpart],
                    precision_rounding=company_currency.rounding,
                )
                == 0
                and not counterpart.reconciled
            ):
                raise UserError(
                    self.env._(
                        "Entry %s should be fully reconciled but is still open.",
                        counterpart.display_name,
                    )
                )


class AccountReconcileProposalLine(models.Model):
    _name = "account.reconcile.proposal.line"
    _description = "Reconciliation Proposal Line"
    _order = "sequence, id"

    proposal_id = fields.Many2one(
        "account.reconcile.proposal",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="proposal_id.company_id", store=True)
    currency_id = fields.Many2one(related="proposal_id.currency_id")
    counterpart_line_id = fields.Many2one(
        "account.move.line",
        string="Match Existing Entry",
        domain="[('company_id', '=', company_id), ('reconciled', '=', False), "
        "('parent_state', '=', 'posted'), ('account_id.reconcile', '=', True)]",
    )
    account_id = fields.Many2one(
        "account.account",
        required=True,
        check_company=True,
        ondelete="restrict",
    )
    partner_id = fields.Many2one("res.partner", check_company=True)
    amount = fields.Monetary(currency_field="currency_id", required=True)
    label = fields.Char()
