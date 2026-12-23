Go to *Accounting > Accounting > AI Reconciliation Proposals* to review the
proposals, or *AI Reconciliation Rule Proposals* for the rules. Accepting a
proposal reconciles the bank statement line through the OCA reconciliation
widget engine; accepting a rule creates the `account.reconcile.model`.

In list view, select several proposals (or all of them) and use the *Action*
menu: *Accept & Reconcile* applies them in bulk, *Reject* rejects them. Each
proposal is applied in its own savepoint: a proposal that became stale (bank
statement line reconciled meanwhile) is marked stale, a proposal that fails
validation is reported in the notification and left in *Proposed*, and the
other proposals are still applied.

Current scope of the proposals:

- *Matches only*: a proposal allocates the statement line amount to one or
  several existing open entries (partial allocation is allowed when the sum
  equals the statement line amount). Expense adjustments are refused for now:
  they would have to go through the tax/analytic computation of the
  reconciliation models.
- Company currency only (statement lines in a foreign currency, or with a
  foreign currency amount, are refused).
- The statement line must not already carry reconciliation lines; early
  payment discounts and payment tolerances are not generated.
- A human accepts every proposal; the AI never reconciles by itself.
- Rule proposals never enable `auto_reconcile`: a human can turn it on after
  review. Taxes and analytic distribution are not set by an AI rule proposal.
