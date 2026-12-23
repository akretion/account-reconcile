Trigger a request from the bank statement lines list: select the unreconciled
lines and use the Action menu *Request AI reconciliation proposals*. A request
is created and its prompt is posted in the private channel of the AI agent; the
agent answers in that channel and writes proposals with the
`create_reconciliation_proposal` tool (the worklist comes from
`get_reconciliation_worklist`).

A scheduled action (inactive by default) does the same for every bank journal
whose *AI reconciliation requests* box is ticked, once per day.
The requests list is under *Accounting > Accounting > AI Reconciliation
Requests*; a request shows its state, the conversation and its proposals.
