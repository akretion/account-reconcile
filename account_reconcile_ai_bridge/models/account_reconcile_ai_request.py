# Copyright 2026 Akretion
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
import re

from odoo import SUPERUSER_ID, Command, _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

CHANNEL_NAME = "AI - Reconciliation proposals"
TOKEN_RE = re.compile(
    r"\b[A-Z0-9]{2,5}[/-][0-9]{2,}(?:[/-][0-9]+)*\b|\b[A-Z]{2}[0-9]{4,}\b|\b[0-9]{5,}\b",
    re.IGNORECASE,
)
STOP_TOKENS = {
    "SEPA",
    "PRLV",
    "VIR",
    "FACTURE",
    "PAYMENT",
    "FROM",
    "COMPTE",
    "FACT",
    "DEVIS",
    "QUOTATION",
    "INVOICE",
    "AIR",
}


class AccountReconcileAiRequest(models.Model):
    _name = "account.reconcile.ai.request"
    _description = "AI Reconciliation Request"
    _order = "id desc"

    name = fields.Char(default="/", required=True, readonly=True, copy=False)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    agent_id = fields.Many2one("ai.bridge.agent", string="AI Agent")
    channel_id = fields.Many2one("mail.channel", readonly=True)
    user_id = fields.Many2one(
        "res.users",
        string="Requested By",
        required=True,
        default=lambda self: self.env.user,
        readonly=True,
    )
    journal_ids = fields.Many2many(
        "account.journal", string="Journals", compute="_compute_journal_ids"
    )
    statement_line_ids = fields.Many2many(
        "account.bank.statement.line",
        "account_reconcile_ai_request_statement_line_rel",
        "request_id",
        "statement_line_id",
        string="Statement Lines",
    )
    line_count = fields.Integer(compute="_compute_line_count")
    prompt_message_id = fields.Many2one(
        "mail.message", string="Prompt Message", readonly=True, copy=False
    )
    queue_id = fields.Many2one(
        "ai.bridge.agent.message", string="AI Queue Row", readonly=True, copy=False
    )
    response_message_id = fields.Many2one(
        "mail.message", related="queue_id.response_message_id"
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("sent", "Sent"),
            ("processing", "Processing"),
            ("done", "Done"),
            ("error", "Error"),
        ],
        compute="_compute_state",
        store=True,
    )
    proposal_count = fields.Integer(compute="_compute_proposal_count")
    rule_proposal_count = fields.Integer(compute="_compute_proposal_count")
    error_message = fields.Text(related="queue_id.error_message")

    @api.depends("statement_line_ids")
    def _compute_journal_ids(self):
        for request in self:
            request.journal_ids = request.statement_line_ids.mapped("journal_id")

    @api.depends("statement_line_ids")
    def _compute_line_count(self):
        for request in self:
            request.line_count = len(request.statement_line_ids)

    @api.depends("prompt_message_id", "queue_id", "queue_id.state")
    def _compute_state(self):
        for request in self:
            if request.state in ("done", "error") and not request.queue_id:
                # The bridge cleans up old queue rows: a finished request must
                # not reopen as 'sent' (cron would treat its lines as covered).
                continue
            if not request.prompt_message_id:
                request.state = "draft"
            elif not request.queue_id or request.queue_id.state == "pending":
                request.state = "sent"
            elif request.queue_id.state in ("processing", "pushed"):
                request.state = "processing"
            elif request.queue_id.state == "done":
                request.state = "done"
            else:
                request.state = "error"

    def _compute_proposal_count(self):
        Proposal = self.env["account.reconcile.proposal"]
        RuleProposal = self.env["account.reconcile.rule.proposal"]
        for request in self:
            domain = [
                ("company_id", "=", request.company_id.id),
                ("agent_run_ref", "=", request.name),
            ]
            request.proposal_count = Proposal.search_count(domain)
            request.rule_proposal_count = RuleProposal.search_count(domain)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "account.reconcile.ai.request"
                )
        return super().create(vals_list)

    # --- Trigger -------------------------------------------------------------
    @api.model
    def _resolve_agent(self, journals, agent=None):
        if agent:
            return agent
        agents = journals.mapped("ai_reconcile_agent_id")
        if not agents:
            raise UserError(
                _(
                    "Set an AI reconciliation agent on the bank journal first "
                    "(Journal > AI reconciliation agent)."
                )
            )
        if len(agents) > 1:
            raise UserError(
                _(
                    "The selected statement lines belong to journals configured "
                    "with different AI agents; split the request."
                )
            )
        return agents

    @api.model
    def create_from_lines(self, lines, agent=None):
        """Create a request for the given unreconciled statement lines and send it."""
        lines = lines.filtered(lambda line: not line.is_reconciled)
        if not lines:
            raise UserError(_("There is no unreconciled bank statement line to send."))
        companies = lines.company_id
        if len(companies) > 1:
            raise UserError(
                _("A request cannot mix statement lines of several companies.")
            )
        company = companies
        open_requests = self.search(
            [
                ("company_id", "=", company.id),
                ("state", "in", ("sent", "processing")),
            ]
        )
        covered = open_requests.statement_line_ids
        lines = lines - covered
        if not lines:
            raise UserError(
                _(
                    "All the selected statement lines are already covered by a "
                    "pending AI reconciliation request."
                )
            )
        agent = self._resolve_agent(lines.journal_id, agent=agent)
        request = self.create(
            {
                "company_id": company.id,
                "agent_id": agent.id,
                "statement_line_ids": [Command.set(lines.ids)],
                "user_id": self.env.user.id,
            }
        )
        request.action_send()
        return request

    @api.model
    def _cron_dispatch(self):
        """Scheduled trigger: one request per journal with an AI agent."""
        requests = self.browse()
        journals = self.env["account.journal"].search(
            [("ai_reconcile_agent_id", "!=", False), ("type", "=", "bank")]
        )
        for journal in journals:
            open_requests = self.search(
                [
                    ("company_id", "=", journal.company_id.id),
                    ("state", "in", ("sent", "processing")),
                ]
            )
            covered = open_requests.statement_line_ids
            lines = self.env["account.bank.statement.line"].search(
                [
                    ("journal_id", "=", journal.id),
                    ("is_reconciled", "=", False),
                    ("id", "not in", covered.ids),
                ]
            )
            if not lines:
                continue
            try:
                with self.env.cr.savepoint():
                    requests |= self.create_from_lines(
                        lines, agent=journal.ai_reconcile_agent_id
                    )
            except UserError:
                _logger.exception(
                    "AI reconciliation request failed for journal %s", journal.code
                )
        return requests

    def _get_channel(self):
        """One private channel per request: no history shared between requests."""
        self.ensure_one()
        agent = self.agent_id.sudo()
        Channel = self.env["mail.channel"].sudo()
        channel = Channel.create(
            {
                "name": f"{CHANNEL_NAME} - {self.name}",
                "channel_type": "group",
                "agent_id": agent.id,
                "agent_auto_respond": True,
            }
        )
        if channel not in agent.channel_ids:
            agent.write({"channel_ids": [Command.link(channel.id)]})
        partner_ids = {agent.ai_user_id.partner_id.id, self.user_id.partner_id.id}
        channel.add_members(partner_ids=list(partner_ids), post_joined_message=False)
        return channel

    def action_send(self):
        self.ensure_one()
        if self.prompt_message_id:
            raise UserError(_("This request has already been sent."))
        if not self.agent_id:
            self.agent_id = self._resolve_agent(self.statement_line_ids.journal_id)
        channel = self._get_channel()
        message = channel.with_user(self.user_id).message_post(
            body=self._build_prompt(),
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
        )
        queue = (
            self.env["ai.bridge.agent.message"]
            .sudo()
            .search([("mail_message_id", "=", message.id)], order="id desc", limit=1)
        )
        if not queue:
            raise UserError(
                _(
                    "The prompt was posted but not queued for the AI agent; "
                    "check the agent configuration and channel."
                )
            )
        self.write(
            {
                "channel_id": channel.id,
                "prompt_message_id": message.id,
                "queue_id": queue.id,
            }
        )
        return True

    # --- AI bridge -----------------------------------------------------------
    def _ai_check_access(self):
        self.ensure_one()
        if self.env.user != self.user_id and self.env.uid != SUPERUSER_ID:
            raise UserError(
                _("This AI reconciliation request belongs to another user.")
            )
        return self

    def action_open_channel(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "mail.channel",
            "res_id": self.channel_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_proposals(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Reconciliation Proposals"),
            "res_model": "account.reconcile.proposal",
            "view_mode": "tree,form",
            "domain": [
                ("company_id", "=", self.company_id.id),
                ("agent_run_ref", "=", self.name),
            ],
        }

    def action_open_rule_proposals(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Reconciliation Rule Proposals"),
            "res_model": "account.reconcile.rule.proposal",
            "view_mode": "tree,form",
            "domain": [
                ("company_id", "=", self.company_id.id),
                ("agent_run_ref", "=", self.name),
            ],
        }

    # --- Prompt and worklist -------------------------------------------------
    def _build_prompt(self):
        self.ensure_one()
        lines = self.statement_line_ids.filtered(lambda line: not line.is_reconciled)
        journals = ", ".join(
            f"{journal.name} ({journal.code})" for journal in self.journal_ids
        )
        line_ids = ", ".join(str(line_id) for line_id in lines.ids)
        return _(
            """[Bank reconciliation assistant request %(name)s]
Company: %(company)s - today: %(today)s - journals: %(journals)s.
Unreconciled bank statement lines to review (%(count)s), ids: %(line_ids)s.

Produce reconciliation proposals (account.reconcile.proposal) matching these
statement lines to EXISTING open accounting entries. Never validate accounting
and never accept a proposal: a human reviews them.

IMPORTANTE: responda sempre em português do Brasil (pt_BR) — explanation,
evidence, warnings, o resumo final e qualquer texto visível ao usuário.

Steps:
1. Call odoo_tools to see your tools, then call `get_reconciliation_worklist`
   with {"request_id": %(request_id)s}. It returns each statement line, its
   candidate entries (move_line_id, account, partner, date, residual, source),
   the existing reconciliation rules and the available expense accounts.
2. For each statement line, only propose a MATCH on one existing entry:
   - the entry must be open, in company currency, same amount or partial
     amount with the same direction;
   - prefer an entry whose residual equals the statement amount, on a clearing
     or suspense account, with the same partner or a reference (invoice number)
     found in the label;
   - if several candidates are plausible and you cannot tell which one is
     right, do not create a proposal (or add a warning); never guess;
   - do NOT propose expense-account adjustments (they are refused: tax
     computation is not handled by this assistant);
   - if nothing fits, leave the line without a proposal.
3. For each retained proposal call the tool `create_reconciliation_proposal`
   with:
   {"request_id": %(request_id)s,
    "payload": {"statement_line_id": <id>, "confidence": <0-1>,
      "explanation": "...", "evidence": ["..."], "warnings": ["..."],
      "agent_name": "hermes-bridge", "context_hash": "<short hash>",
      "lines": [{"move_line_id": <id>, "amount": <positive>}]}}
   Rules: positive amounts; the lines must total the absolute amount of the
   statement line; never invent a move_line_id; at most one proposal per
   statement line; never propose an entry of a bank statement line. If the tool
   returns a validation error, either fix the payload and retry once, or skip
   that line.
4. Rules: if the worklist shows a recurring pattern that will repeat later
   (same vendor label or label keyword), and `existing_rules` does not already
   cover it, propose a reconciliation rule with
   `create_reconciliation_rule_proposal`:
   {"request_id": %(request_id)s,
    "payload": {"rule": {"name": "...", "rule_type": "writeoff_suggestion",
      "match_nature": "amount_paid" | "amount_received" | "both",
      "match_label": "contains", "match_label_param": "<short keyword>",
      "match_journal_ids": [<journal id>], "line_ids": [{"account_id": <expense
      account id from the worklist>, "amount_type": "percentage",
      "amount_string": "100", "label": "..."}]},
     "confidence": <0-1>, "explanation": "...", "evidence": ["..."],
     "warnings": ["..."], "agent_name": "hermes-bridge",
     "context_hash": "<short hash>"}}
   Keep rules narrow (a specific keyword, one journal), never set
   auto_reconcile, never duplicate an existing rule name, at most 5 rules, and
   mention in warnings that taxes/analytics are not set by the rule proposal.
5. Answer with a short summary: proposals created, rule proposals created,
   lines left without a proposal, warnings to check. Do not validate any
   proposal.
""",
            name=self.name,
            company=self.company_id.name,
            today=fields.Date.today().isoformat(),
            journals=journals,
            count=len(lines),
            line_ids=line_ids,
            request_id=self.id,
        )

    def _candidate_domain(self):
        return [
            ("parent_state", "=", "posted"),
            ("reconciled", "=", False),
            ("account_id.reconcile", "=", True),
            ("company_id", "=", self.company_id.id),
            ("currency_id", "=", self.company_id.currency_id.id),
        ]

    def _extract_tokens(self, line):
        text = " ".join([line.payment_ref or "", line.narration or ""])
        tokens = {match.strip() for match in TOKEN_RE.findall(text)}
        return sorted(token for token in tokens if token.upper() not in STOP_TOKENS)

    def _candidate_vals(self, record, source):
        return {
            "move_line_id": record.id,
            "move": record.move_id.name,
            "move_type": record.move_id.move_type,
            "partner": record.partner_id.display_name if record.partner_id else None,
            "date": str(record.date),
            "account_id": record.account_id.id,
            "account_code": record.account_id.code,
            "account": record.account_id.display_name,
            "residual": round(record.amount_residual, 2),
            "label": (record.name or record.move_id.name or "")[:80],
            "source": source,
        }

    def _line_candidates(self, line):
        AML = self.env["account.move.line"]
        base_domain = self._candidate_domain()
        currency = self.company_id.currency_id
        amount = currency.round(abs(line.amount))
        signed_amount = amount if line.amount > 0 else -amount
        # amount_residual is a numeric in SQL: a float-rounded value such as
        # 61.690000000000005 must not miss the exact residual 61.69.
        tolerance = currency.rounding / 2.0
        # Same direction only: an entry can only be reconciled with a statement
        # line of the same sign.
        sign_domain = (
            [("amount_residual", ">", 0)]
            if line.amount > 0
            else [("amount_residual", "<", 0)]
        )
        found = {}

        def add(records, source, limit):
            added = 0
            for record in records:
                if record.move_id == line.move_id:
                    continue
                if record.statement_line_id:
                    continue
                if record.id in found:
                    continue
                found[record.id] = self._candidate_vals(record, source)
                added += 1
                if added >= limit:
                    break

        exact = AML.search(
            base_domain
            + sign_domain
            + [
                ("amount_residual", ">=", signed_amount - tolerance),
                ("amount_residual", "<=", signed_amount + tolerance),
            ],
            order="date desc, id desc",
            limit=200,
        )
        same_partner = [
            record
            for record in exact
            if record.partner_id and record.partner_id == line.partner_id
        ]
        others = [record for record in exact if record not in same_partner]
        add(
            sorted(same_partner, key=lambda r: abs((r.date - line.date).days)),
            "exact_amount_same_partner",
            10,
        )
        add(
            sorted(others, key=lambda r: abs((r.date - line.date).days)),
            "exact_amount",
            8,
        )
        if line.partner_id:
            partner_lines = AML.search(
                base_domain + sign_domain + [("partner_id", "=", line.partner_id.id)],
                order="date desc, id desc",
                limit=200,
            )
            add(
                sorted(
                    partner_lines,
                    key=lambda r: (
                        abs(abs(r.amount_residual) - amount),
                        abs((r.date - line.date).days),
                    ),
                ),
                "same_partner",
                8,
            )
        for token in self._extract_tokens(line)[:4]:
            token_lines = AML.search(
                base_domain
                + sign_domain
                + [
                    "|",
                    "|",
                    ("move_id.name", "ilike", token),
                    ("name", "ilike", token),
                    ("move_id.ref", "ilike", token),
                ],
                limit=10,
            )
            add(token_lines, "reference", 4)
            if len(token) >= 4 and not line.partner_id:
                # Fuzzy partner resolution from the label.
                label_lines = AML.search(
                    base_domain + sign_domain + [("partner_id.name", "ilike", token)],
                    limit=10,
                )
                add(label_lines, "label_partner", 4)
        return list(found.values())

    def _get_worklist(self):
        """Compact JSON context of the request, returned to the agent."""
        self.ensure_one()
        lines = self.statement_line_ids.filtered(
            lambda line: not line.is_reconciled and line.company_id == self.company_id
        )
        statement_lines = []
        for line in lines.sorted(key=lambda l: (l.journal_id.id, l.date, l.id)):
            candidates = self._line_candidates(line)
            statement_lines.append(
                {
                    "statement_line_id": line.id,
                    "journal": line.journal_id.code,
                    "date": str(line.date),
                    "amount": line.amount,
                    "currency": line.currency_id.name,
                    "payment_ref": (line.payment_ref or "")[:200],
                    "narration": (line.narration or "")[:200],
                    "partner": line.partner_id.display_name
                    if line.partner_id
                    else (line.partner_name or None),
                    "candidates": candidates,
                    "exact_candidate_count": len(
                        [
                            candidate
                            for candidate in candidates
                            if candidate["source"]
                            in ("exact_amount_same_partner", "exact_amount")
                        ]
                    ),
                }
            )
        expense_accounts = self.env["account.account"].search(
            [
                ("deprecated", "=", False),
                ("account_type", "in", ("expense", "expense_direct_cost")),
                ("company_id", "=", self.company_id.id),
            ],
            order="code",
        )
        reconcile_models = self.env["account.reconcile.model"].search(
            [("company_id", "in", (self.company_id.id, False))]
        )
        return {
            "request": {
                "id": self.id,
                "name": self.name,
                "company": self.company_id.name,
                "today": fields.Date.today().isoformat(),
                "journals": [
                    {"id": journal.id, "code": journal.code, "name": journal.name}
                    for journal in self.journal_ids
                ],
            },
            "statement_lines": statement_lines,
            "expense_accounts": [
                {
                    "account_id": account.id,
                    "code": account.code,
                    "name": account.name,
                }
                for account in expense_accounts
            ],
            "existing_rules": [
                {
                    "name": model.name,
                    "rule_type": model.rule_type,
                    "active": model.active,
                }
                for model in reconcile_models
            ],
        }
