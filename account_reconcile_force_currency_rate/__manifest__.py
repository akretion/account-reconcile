# Copyright 2026 Akretion
# @author Benoît Guillot <benoit.guillot@akretion.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

{
    "name": "Account Reconcile Force Currency Rate",
    "summary": "Display and force the currency rate of bank statement lines",
    "version": "18.0.1.0.0",
    "author": "Akretion, Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/account-reconcile",
    "category": "Accounting",
    "license": "AGPL-3",
    "depends": ["account_statement_base"],
    "data": ["views/account_bank_statement_line.xml"],
    "installable": True,
}
