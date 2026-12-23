This module connects the reconciliation AI proposals to the OCA AI bridge: the
agent (`ai.bridge.agent`) is asked outside the chat to produce proposals for a
set of unreconciled bank statement lines, and writes them back through a
declared tool that goes through the same validation as any other proposal.

It exists so `account_reconcile_ai` stays agent-agnostic: only this glue module
depends on the AI bridge modules.
