Bank statement lines in a foreign currency carry two amounts: the amount in
the journal currency and the amount in the foreign currency. The rate between
them is not stored by Odoo, it is deduced from both amounts.

This module displays that currency rate on the bank statement lines and makes
it editable. When the rate of the transaction is not the one used to compute
the amount in the foreign currency (for instance when the bank statement line
was imported with Odoo's rate of the day), the user can enter the actual rate:
the amount in the foreign currency is then recomputed from the amount in the
journal currency. The accounting move of the statement line is updated
accordingly, and the reconciliation uses this rate to compute the exchange
difference with the counterpart in foreign currency.

The rate is only available on statement lines with a foreign currency.
