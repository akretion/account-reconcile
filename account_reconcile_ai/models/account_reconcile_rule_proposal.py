# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import re

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

RULE_TYPES = ["writeoff_button", "writeoff_suggestion", "invoice_matching"]
AMOUNT_TYPES = ["fixed", "percentage", "percentage_st_line", "regex"]
MATCH_TEXT_TYPES = ["contains", "not_contains", "match_regex"]
ALLOWED_MODEL_KEYS = {
    "name",
    "rule_type",
    "auto_reconcile",
    "to_check",
    "matching_order",
    "counterpart_type",
    "match_text_location_label",
    "match_text_location_note",
    "match_text_location_reference",
    "match_journal_ids",
    "match_nature",
    "match_amount",
    "match_amount_min",
    "match_amount_max",
    "match_label",
    "match_label_param",
    "match_note",
    "match_note_param",
    "match_transaction_type",
    "match_transaction_type_param",
    "match_same_currency",
    "allow_payment_tolerance",
    "payment_tolerance_param",
    "payment_tolerance_type",
    "match_partner",
    "match_partner_ids",
    "match_partner_category_ids",
    "past_months_limit",
    "unique_matching",
    "decimal_separator",
    "sequence",
    "line_ids",
    "partner_mapping_line_ids",
}
ALLOWED_LINE_KEYS = {
    "account_id",
    "amount_type",
    "amount_string",
    "label",
    "tax_ids",
    "sequence",
    "force_tax_included",
    "analytic_distribution",
}
ALLOWED_PARTNER_MAPPING_KEYS = {"partner_id", "payment_ref_regex", "narration_regex"}


class AccountReconcileRuleProposal(models.Model):
    _name = "account.reconcile.rule.proposal"
    _description = "Reconciliation Rule Proposal"
    _check_company_auto = True
    _inherit = ["mail.thread"]  # noqa: RUF012
    _order = "id desc"

    name = fields.Char(default="/", readonly=True, copy=False, required=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    rule_name = fields.Char(required=True, tracking=True)
    rule_type = fields.Selection(
        [
            ("writeoff_button", "Button to generate counterpart entry"),
            ("writeoff_suggestion", "Rule to suggest counterpart entry"),
            ("invoice_matching", "Rule to match invoices/bills"),
        ],
        required=True,
        tracking=True,
    )
    state = fields.Selection(
        [
            ("proposed", "Proposed"),
            ("applied", "Applied"),
            ("rejected", "Rejected"),
            ("superseded", "Superseded"),
        ],
        default="proposed",
        required=True,
        tracking=True,
    )
    # The exact account.reconcile.model definition proposed by the agent.
    # Field names are the ones of account.reconcile.model (strict allow-list).
    definition = fields.Json(required=True, copy=False)
    definition_preview = fields.Text(compute="_compute_definition_preview")
    # --- AI provenance -------------------------------------------------------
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
    source_proposal_ids = fields.Many2many(
        "account.reconcile.proposal",
        "account_reconcile_rule_proposal_source_rel",
        "rule_proposal_id",
        "proposal_id",
        string="Derived From Proposals",
    )
    # --- Human decision ------------------------------------------------------
    decision_user_id = fields.Many2one("res.users", readonly=True)
    decision_date = fields.Datetime(readonly=True)
    decision_note = fields.Text()
    reconcile_model_id = fields.Many2one(
        "account.reconcile.model", readonly=True, copy=False
    )

    @api.depends("definition", "rule_name", "company_id")
    def _compute_definition_preview(self):
        for proposal in self:
            proposal.definition_preview = proposal._format_definition()

    def _format_definition(self):
        self.ensure_one()
        rule = self.definition or {}
        if not isinstance(rule, dict):
            return ""
        lines = []
        lines.append(
            self.env._("%s (type: %s)", rule.get("name"), rule.get("rule_type"))
        )
        conditions = []
        journals = self.env["account.journal"].browse(
            [i for i in rule.get("match_journal_ids") or [] if isinstance(i, int)]
        )
        if journals:
            conditions.append(
                self.env._("journal: %s", ", ".join(journals.mapped("display_name")))
            )
        if rule.get("match_nature"):
            conditions.append(self.env._("direction: %s", rule["match_nature"]))
        if rule.get("match_amount"):
            if rule["match_amount"] == "lower":
                amount_condition = f"amount < {rule.get('match_amount_max')}"
            elif rule["match_amount"] == "greater":
                amount_condition = f"amount > {rule.get('match_amount_min')}"
            else:
                amount_condition = (
                    f"amount between {rule.get('match_amount_min')}"
                    f" and {rule.get('match_amount_max')}"
                )
            conditions.append(amount_condition)
        for field_name, label in (
            ("match_label", "label"),
            ("match_note", "note"),
            ("match_transaction_type", "transaction type"),
        ):
            if rule.get(field_name):
                conditions.append(
                    self.env._(
                        "%s %s %s",
                        label,
                        rule[field_name],
                        rule.get(field_name + "_param") or "",
                    )
                )
        if rule.get("match_partner"):
            partners = self.env["res.partner"].browse(
                [i for i in rule.get("match_partner_ids") or [] if isinstance(i, int)]
            )
            conditions.append(
                self.env._(
                    "partner set%s",
                    partners and f" ({(', '.join(partners.mapped('name')))})" or "",
                )
            )
        for condition in conditions:
            lines.append("  - " + condition)
        if rule.get("auto_reconcile"):
            lines.append(self.env._("  ! auto-validate is enabled"))
        for line in rule.get("line_ids") or []:
            if not isinstance(line, dict):
                continue
            account = self.env["account.account"].browse(
                line.get("account_id")
                if isinstance(line.get("account_id"), int)
                else []
            )
            lines.append(
                "  - counterpart: "
                + self.env._(
                    "%(account)s %(amount_type)s %(amount_string)s %(label)s",
                    account=account.display_name or "?",
                    amount_type=line.get("amount_type") or "percentage",
                    amount_string=line.get("amount_string") or "",
                    label=line.get("label") or "",
                )
            )
        for mapping in rule.get("partner_mapping_line_ids") or []:
            if not isinstance(mapping, dict):
                continue
            partner = self.env["res.partner"].browse(
                mapping.get("partner_id")
                if isinstance(mapping.get("partner_id"), int)
                else []
            )
            lines.append(
                "  - partner mapping: "
                + self.env._(
                    "%(label)s %(note)s -> %(partner)s",
                    label=mapping.get("payment_ref_regex") or "",
                    note=mapping.get("narration_regex") or "",
                    partner=partner.display_name or "?",
                )
            )
        return "\n".join(lines)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "account.reconcile.rule.proposal"
                )
        return super().create(vals_list)

    # --- Ingest --------------------------------------------------------------
    @api.model
    def create_from_payload(self, payload):
        """Create a rule proposal from a structured agent payload.

        {"rule": {<account.reconcile.model fields>},
         "confidence": 0.8, "explanation": "...", "evidence": [...],
         "warnings": [...], "agent_name": "...", "agent_model": "...",
         "agent_run_ref": "...", "context_hash": "...",
         "company_id": 1, "source_proposal_ids": [17, 18]}

        ``rule`` is validated against the actual account.reconcile.model
        schema; an unknown field is refused instead of being silently ignored.
        """
        if not isinstance(payload, dict):
            raise ValidationError(self.env._("The payload must be an object."))
        rule = payload.get("rule")
        if not isinstance(rule, dict) or not rule:
            raise ValidationError(
                self.env._("The payload must contain a 'rule' object.")
            )
        company = self.env.company
        if payload.get("company_id"):
            company = self.env["res.company"].browse(int(payload["company_id"]))
            if not company.exists():
                raise ValidationError(
                    self.env._("Unknown company_id %s.", payload["company_id"])
                )
        context_hash = payload.get("context_hash")
        if context_hash:
            existing = self.search(
                [
                    ("company_id", "=", company.id),
                    ("context_hash", "=", context_hash),
                ],
                limit=1,
            )
            if existing:
                # Idempotency: the same agent run is replayed.
                return existing
        errors = self._get_definition_errors(rule, company)
        source_proposals = self.env["account.reconcile.proposal"]
        for proposal_id in payload.get("source_proposal_ids") or []:
            proposal = self.env["account.reconcile.proposal"].browse(int(proposal_id))
            if not proposal.exists():
                errors.append(self.env._("Unknown source proposal %s.", proposal_id))
            elif proposal.company_id != company:
                errors.append(
                    self.env._(
                        "Source proposal %s belongs to another company.", proposal_id
                    )
                )
            else:
                source_proposals |= proposal
        if errors:
            raise ValidationError("\n".join(errors))
        # One pending proposal per rule name: older ones are superseded.
        self.search(
            [
                ("company_id", "=", company.id),
                ("rule_name", "=", rule["name"]),
                ("state", "=", "proposed"),
            ]
        ).write(
            {
                "state": "superseded",
                "decision_date": fields.Datetime.now(),
                "decision_note": "Superseded by a newer proposal.",
            }
        )
        return self.create(
            {
                "company_id": company.id,
                "rule_name": rule["name"],
                "rule_type": rule["rule_type"],
                "definition": rule,
                "confidence": float(payload.get("confidence") or 0.0),
                "explanation": payload.get("explanation"),
                "evidence": self.env["account.reconcile.proposal"]._format_text_list(
                    payload.get("evidence")
                ),
                "warnings": self.env["account.reconcile.proposal"]._format_text_list(
                    payload.get("warnings")
                ),
                "agent_name": payload.get("agent_name"),
                "agent_model": payload.get("agent_model"),
                "agent_run_ref": payload.get("agent_run_ref"),
                "context_hash": context_hash,
                "source_proposal_ids": [Command.set(source_proposals.ids)],
            }
        )

    # --- Validation ----------------------------------------------------------
    @api.model
    def _get_definition_errors(self, rule, company):  # noqa: C901
        env = self.env
        errors = []
        if not isinstance(rule, dict):
            return [env._("The rule must be an object.")]
        unknown = sorted(set(rule) - ALLOWED_MODEL_KEYS)
        if unknown:
            errors.append(
                env._(
                    "Unknown reconciliation rule field(s): %s.",
                    ", ".join(unknown),
                )
            )
        if not rule.get("name") or not isinstance(rule.get("name"), str):
            errors.append(env._("The rule name is required."))
        if rule.get("auto_reconcile"):
            errors.append(
                env._(
                    "An AI rule proposal cannot enable auto_reconcile; a human "
                    "must enable it once the rule has been reviewed."
                )
            )
        rule_type = rule.get("rule_type")
        if rule_type not in RULE_TYPES:
            errors.append(
                env._(
                    "rule_type must be one of: %s.",
                    ", ".join(RULE_TYPES),
                )
            )
        journal_ids = rule.get("match_journal_ids") or []
        if not isinstance(journal_ids, list):
            errors.append(env._("match_journal_ids must be a list of ids."))
            journal_ids = []
        journals = env["account.journal"].browse(
            [i for i in journal_ids if isinstance(i, int)]
        )
        if journal_ids and (len(journals) != len(journal_ids) or not journals.exists()):
            errors.append(env._("Unknown journal in match_journal_ids."))
        elif any(
            journal.type not in ("bank", "cash", "credit") for journal in journals
        ):
            errors.append(
                env._("match_journal_ids only accepts bank, cash or credit journals.")
            )
        elif any(
            journal.company_id and journal.company_id != company for journal in journals
        ):
            errors.append(
                env._("match_journal_ids contains a journal of another company.")
            )
        if rule.get("match_nature") and rule["match_nature"] not in (
            "amount_received",
            "amount_paid",
            "both",
        ):
            errors.append(env._("Invalid match_nature."))
        match_amount = rule.get("match_amount")
        if match_amount:
            if match_amount not in ("lower", "greater", "between"):
                errors.append(env._("Invalid match_amount."))
            elif match_amount == "lower" and rule.get("match_amount_max") is None:
                errors.append(env._("match_amount 'lower' requires match_amount_max."))
            elif match_amount == "greater" and rule.get("match_amount_min") is None:
                errors.append(
                    env._("match_amount 'greater' requires match_amount_min.")
                )
            elif match_amount == "between":
                low = rule.get("match_amount_min")
                high = rule.get("match_amount_max")
                if low is None or high is None:
                    errors.append(env._("match_amount 'between' requires min and max."))
                elif low > high:
                    errors.append(env._("match_amount_min cannot be greater than max."))
        for field_name in ("match_label", "match_note", "match_transaction_type"):
            value = rule.get(field_name)
            if value and value not in MATCH_TEXT_TYPES:
                errors.append(env._("Invalid %s.", field_name))
            elif value and not rule.get(field_name + "_param"):
                errors.append(env._("%s requires %s_param.", field_name, field_name))
            elif value == "match_regex" and rule.get(field_name + "_param"):
                try:
                    re.compile(rule[field_name + "_param"])
                except re.error as error:
                    errors.append(
                        env._(
                            "Invalid regular expression in %(field)s: %(error)s",
                            field=field_name + "_param",
                            error=error,
                        )
                    )
        for field_name in ("match_partner_ids", "match_partner_category_ids"):
            ids = rule.get(field_name) or []
            if not isinstance(ids, list):
                errors.append(env._("%s must be a list of ids.", field_name))
        if rule.get("match_partner_ids"):
            partners = env["res.partner"].browse(
                [i for i in rule["match_partner_ids"] if isinstance(i, int)]
            )
            if len(partners) != len(rule["match_partner_ids"]) or not partners.exists():
                errors.append(env._("Unknown partner in match_partner_ids."))
        if rule.get("match_partner_category_ids"):
            categories = env["res.partner.category"].browse(
                [i for i in rule["match_partner_category_ids"] if isinstance(i, int)]
            )
            if (
                len(categories) != len(rule["match_partner_category_ids"])
                or not categories.exists()
            ):
                errors.append(
                    env._("Unknown partner category in match_partner_category_ids.")
                )
        lines = rule.get("line_ids") or []
        if not isinstance(lines, list):
            errors.append(env._("line_ids must be a list."))
            lines = []
        if rule_type in ("writeoff_button", "writeoff_suggestion") and not lines:
            errors.append(
                env._("A write-off rule requires at least one line in line_ids.")
            )
        for index, line in enumerate(lines, 1):
            errors.extend(self._get_line_errors(line, company, f"Line {index}"))
        mappings = rule.get("partner_mapping_line_ids") or []
        if not isinstance(mappings, list):
            errors.append(env._("partner_mapping_line_ids must be a list."))
            mappings = []
        for index, mapping in enumerate(mappings, 1):
            prefix = f"Partner mapping {index}"
            if not isinstance(mapping, dict):
                errors.append(env._("%s must be an object.", prefix))
                continue
            unknown = sorted(set(mapping) - ALLOWED_PARTNER_MAPPING_KEYS)
            if unknown:
                errors.append(
                    env._(
                        "%(prefix)s: unknown field(s): %(fields)s.",
                        prefix=prefix,
                        fields=", ".join(unknown),
                    )
                )
            partner = env["res.partner"]
            if mapping.get("partner_id"):
                partner = env["res.partner"].browse(int(mapping["partner_id"]))
            if not partner.exists():
                errors.append(env._("%s: a valid partner_id is required.", prefix))
            if not (mapping.get("payment_ref_regex") or mapping.get("narration_regex")):
                errors.append(
                    env._("%s: set payment_ref_regex and/or narration_regex.", prefix)
                )
            for key in ("payment_ref_regex", "narration_regex"):
                if mapping.get(key):
                    try:
                        re.compile(mapping[key])
                    except re.error as error:
                        errors.append(
                            env._(
                                "%(prefix)s: invalid regex in %(key)s: %(error)s",
                                prefix=prefix,
                                key=key,
                                error=error,
                            )
                        )
        return errors

    @api.model
    def _get_line_errors(self, line, company, prefix):  # noqa: C901
        env = self.env
        errors = []
        if not isinstance(line, dict):
            return [env._("%s must be an object.", prefix)]
        unknown = sorted(set(line) - ALLOWED_LINE_KEYS)
        if unknown:
            errors.append(
                env._(
                    "%(prefix)s: unknown field(s): %(fields)s.",
                    prefix=prefix,
                    fields=", ".join(unknown),
                )
            )
        account = env["account.account"]
        if line.get("account_id"):
            account = env["account.account"].browse(int(line["account_id"]))
        if not account.exists():
            errors.append(env._("%s: a valid account_id is required.", prefix))
        else:
            if account.deprecated:
                errors.append(env._("%s: the account is deprecated.", prefix))
            if account.company_ids and company not in account.company_ids:
                errors.append(
                    env._("%s: the account belongs to another company.", prefix)
                )
            if account.account_type == "off_balance":
                errors.append(
                    env._("%s: the account type is not allowed in a rule.", prefix)
                )
        amount_type = line.get("amount_type") or "percentage"
        if amount_type not in AMOUNT_TYPES:
            errors.append(env._("%s: invalid amount_type.", prefix))
        amount_string = line.get("amount_string")
        if amount_type in AMOUNT_TYPES and not amount_string:
            errors.append(
                env._(
                    "%s: amount_string is required for amount_type %s.",
                    prefix,
                    amount_type,
                )
            )
        elif amount_type == "regex":
            try:
                re.compile(amount_string)
            except re.error as error:
                errors.append(
                    env._(
                        "%(prefix)s: invalid regex in amount_string: %(error)s",
                        prefix=prefix,
                        error=error,
                    )
                )
        elif amount_string:
            try:
                amount = float(amount_string)
            except (TypeError, ValueError):
                errors.append(env._("%s: amount_string is not a number.", prefix))
            else:
                if (
                    amount_type in ("fixed", "percentage", "percentage_st_line")
                    and float_compare(amount, 0.0, precision_digits=6) == 0
                ):
                    errors.append(env._("%s: amount_string cannot be zero.", prefix))
        if line.get("tax_ids"):
            taxes = env["account.tax"].browse(
                [i for i in line["tax_ids"] if isinstance(i, int)]
            )
            if len(taxes) != len(line["tax_ids"]) or not taxes.exists():
                errors.append(env._("%s: unknown tax in tax_ids.", prefix))
            elif any(tax.company_id != company for tax in taxes):
                errors.append(env._("%s: a tax belongs to another company.", prefix))
        return errors

    @api.model
    def _get_duplicate_error(self, rule, company):
        model = (
            self.env["account.reconcile.model"]
            .with_context(active_test=False)
            .search(
                [
                    ("name", "=", rule["name"]),
                    ("company_id", "=", company.id),
                ],
                limit=1,
            )
        )
        if model:
            return self.env._(
                "A reconciliation rule named %(name)s already exists "
                "(%(model)s). Reject this proposal or propose another name.",
                name=rule["name"],
                model=model.display_name,
            )
        return None

    # --- Decision ------------------------------------------------------------
    def _notify(self, message, notification_type="warning"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Reconciliation rule proposal"),
                "message": message,
                "type": notification_type,
                "sticky": False,
            },
        }

    def _prepare_model_vals(self):
        self.ensure_one()
        rule = self.definition
        vals = {}
        for key, value in rule.items():
            if key in ("line_ids", "partner_mapping_line_ids"):
                continue
            if key in (
                "match_journal_ids",
                "match_partner_ids",
                "match_partner_category_ids",
            ):
                vals[key] = [Command.set(value or [])]
            else:
                vals[key] = value
        vals["company_id"] = self.company_id.id
        vals["line_ids"] = [
            Command.create(
                {
                    "sequence": line.get("sequence") or index * 10,
                    "account_id": line.get("account_id"),
                    "amount_type": line.get("amount_type") or "percentage",
                    "amount_string": str(line.get("amount_string") or "100"),
                    "label": line.get("label"),
                    "tax_ids": [Command.set(line.get("tax_ids") or [])],
                    "force_tax_included": line.get("force_tax_included") or False,
                    "analytic_distribution": line.get("analytic_distribution"),
                }
            )
            for index, line in enumerate(rule.get("line_ids") or [], 1)
        ]
        if rule.get("partner_mapping_line_ids"):
            vals["partner_mapping_line_ids"] = [
                Command.create(
                    {
                        "partner_id": mapping["partner_id"],
                        "payment_ref_regex": mapping.get("payment_ref_regex"),
                        "narration_regex": mapping.get("narration_regex"),
                    }
                )
                for mapping in rule["partner_mapping_line_ids"]
            ]
        return vals

    def action_accept(self):
        self.ensure_one()
        if self.state != "proposed":
            raise UserError(
                self.env._(
                    "Only a proposed rule can be accepted (current state: %s).",
                    self.state,
                )
            )
        errors = self._get_definition_errors(self.definition, self.company_id)
        duplicate_error = self._get_duplicate_error(self.definition, self.company_id)
        if duplicate_error:
            errors.append(duplicate_error)
        if errors:
            raise ValidationError("\n".join(errors))
        model = self.env["account.reconcile.model"].create(self._prepare_model_vals())
        self.write(
            {
                "state": "applied",
                "reconcile_model_id": model.id,
                "decision_user_id": self.env.user.id,
                "decision_date": fields.Datetime.now(),
            }
        )
        self.message_post(
            body=self.env._("Reconciliation rule %s created.", model.display_name)
        )
        return True

    def action_reject(self):
        self.ensure_one()
        if self.state != "proposed":
            raise UserError(
                self.env._(
                    "Only a proposed rule can be rejected (current state: %s).",
                    self.state,
                )
            )
        self.write(
            {
                "state": "rejected",
                "decision_user_id": self.env.user.id,
                "decision_date": fields.Datetime.now(),
            }
        )
        return True

    def action_open_reconcile_model(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "account.action_account_reconcile_model"
        )
        action.update(
            {
                "res_id": self.reconcile_model_id.id,
                "views": [(False, "form")],
                "view_mode": "form",
            }
        )
        return action
