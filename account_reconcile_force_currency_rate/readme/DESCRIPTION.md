Some bank journals are in a foreign currency (a USD bank account of an EUR
company, for instance). Odoo converts the amount of each bank statement line
to the company currency with the rate of the transaction date, and does not
show that rate anywhere.

This module displays the exchange rate of every bank statement line whose
journal currency differs from the company currency, and makes it editable.
When the rate of the transaction is not Odoo's rate of the day (transactions
imported with the rate of the bank, a rate agreed with the counterpart...),
the user can force the rate: the amounts in the company currency, i.e. the
balance of the journal items of the statement line, are then recomputed with
this rate, and the reconciliation uses it to compute the exchange difference
with the counterpart.

The rate is the rate from the company currency to the journal currency, as
everywhere in Odoo (with an EUR company and a USD journal, a rate of 1.08
means 1 EUR = 1.08 USD).
