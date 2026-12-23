This module adds reviewable bank reconciliation proposals produced by an
AI agent, and rule proposals for the existing `account.reconcile.model`
system. A proposal is a business object, never an accounting object: the
agent proposes, Odoo validates, a human accepts, and the reconciliation is
executed by `account_reconcile_oca`.
