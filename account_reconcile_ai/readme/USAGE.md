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
