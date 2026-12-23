Set the *AI reconciliation agent* field on the bank journal(s) to use (Journal
form, *AI reconciliation agent*). This both designates the agent and grants it
the three reconciliation tools (`get_reconciliation_worklist`,
`create_reconciliation_proposal`, `create_reconciliation_rule_proposal`); the
module does not grant them to every agent of the database.

Three triggers post a request (the prompt is sent to the agent through the OCA
AI bridge; the agent answers in a dedicated private Discuss channel, one per
request):

- Server action *Request AI reconciliation proposals* on the bank statement
  lines list (select the unreconciled lines, Action menu);
- button *Send to AI agent* on a request in *Draft*;
- scheduled action *AI reconciliation: send requests for flagged journals*
  (inactive by default), one request per journal that has an AI reconciliation
  agent.

The requests list is under *Accounting > Accounting > AI Reconciliation
Requests*: it shows the state, the conversation and the proposals / rule
proposals of each request.

The agent only gets the worklist of its request and can only create proposals
for the statement lines of that request; the tool refuses a user who is not
the requester and derives the run reference server-side. It cannot accept a
proposal: acceptance stays a human action in the base module.

Note: the OCA AI bridge approval gate only covers the generic ORM write tools;
the two `create_reconciliation_*` tools are deliberately not gated because they
only write proposals (never accounting) and a human accepts them. Bank labels,
partners, residuals and account data are sent to the external model.

Limits: proposals are restricted to matches in company currency (no adjustments,
no foreign currency, see the base module USAGE); a request with no answer stays
*sent* until someone rejects it or the agent answers; batch/large worklists and
automatic retries are not implemented yet.
