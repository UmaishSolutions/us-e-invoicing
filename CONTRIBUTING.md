# Contributing

Questions about using the app are answered in the [user guide](docs/user-guide.md) and the [administration guide](docs/administration.md). For errors and ideas, open an [issue](https://github.com/UmaishSolutions/us-e-invoicing/issues). Security problems have [their own way](SECURITY.md).

## Set up

You need a [bench](https://docs.frappe.io/framework/user/en/installation) with Frappe and ERPNext 16 or newer, and a site that you can throw away:

```bash
bench get-app https://github.com/UmaishSolutions/us-e-invoicing --branch develop
bench --site test.localhost install-app erpnext fbr_e_invoicing
bench --site test.localhost set-config allow_tests true
bench --site test.localhost run-tests --app fbr_e_invoicing
```

The tests never contact FBR. What it answers is made up in [`fbr_test_case.py`](fbr_e_invoicing/api/fbr_test_case.py). They have to pass on any day of the year: take dates from `nowdate()`, or set the day in the test.

To try the app by hand, choose `Sandbox Testing` on the Company and enter the sandbox token from FBR's IRIS portal. Never test in `Production` mode: every invoice sent there is a real one.

## Where things are

In the folder `fbr_e_invoicing`:

| Folder or file | What it does |
| --- | --- |
| `api/build_fbr_payload.py` | turns an invoice into what FBR expects |
| `api/fbr_precheck.py`, `fbr_validation.py` | checks before an invoice is submitted |
| `api/fbr_queue.py`, `fbr_submission.py`, `fbr_client.py` | the queue, one attempt, and the connection to FBR |
| `fbr_e_invoicing/doctype/fbr_integrator/`, `api/fbr_software.py` | licensed integrators: their addresses, keys and answers, and what they want in writing |
| `api/fbr_share.py` | the link to an invoice for WhatsApp |
| `api/fbr_correction.py`, `fbr_rejection.py` | invoices corrected at FBR, and rejected ones |
| `api/fbr_advance.py`, `fbr_discount.py` | advance receipt invoices, and what they take off the final invoice |
| `api/fbr_tax.py`, `pakistan_tax_setup.py`, `data/` | what each tax account is, and the accounts and templates for a new Company |
| `api/fbr_provisions.py`, `data/provisions.json`, `data/sale_types.json` | what the law says about goods and services, FBR's sale types, and which of them fits an item |
| `api/fbr_scenarios.py`, `data/scenarios.json` | FBR's test cases: PRAL's examples, which of them a Company needs, and sending them to the sandbox |
| `api/fbr_purchase.py`, `fbr_taxpayer.py` | input tax, and the status of customers and suppliers |
| `api/fbr_purchase_type.py` | what kind of purchase a line is, for Annex-A |
| `api/fbr_withholding.py` | withholding tax: which rate, the statement, deposits and certificates |
| `api/fbr_withheld_sales_tax.py`, `fbr_sales_tax_certificate.py` | sales tax that is withheld from suppliers, and its certificate |
| `api/fbr_return.py`, `fbr_annex.py` | the sales tax return, form STR-7, with Annex-A and Annex-C |
| `api/fbr_claims.py`, `fbr_monthly.py` | the input tax of a month line by line, and what all documents about one month have in common |
| `api/fbr_more_annexes.py`, `fbr_duty_annexes.py`, `fbr_stock_annexes.py` | the other annexes: B, C1, D and I from documents, E, G, L and P about duty, arrears, levies and services, H1 and J from the stock ledger |
| `api/fbr_stock_statement.py` | what inputs were used for: Annexes F and H, and rows 7 and 27 of the return |
| `api/fbr_steel_statement.py` | the minimum production of steel makers and ship breakers: Annex-K, and rows 19 and 20 |
| `api/fbr_customs.py` | goods declarations of imports and exports, and what follows from them |
| `api/fbr_stock_transfer.py` | goods between premises of the same company, and the notes that go with them |
| `api/fbr_deadlines.py` | tax deadlines: when something is due, and reminding people of it |
| `api/fbr_comparison.py`, `fbr_list.py` | the comparison with the list from FBR's portal |
| `api/fbr_closing.py`, `fbr_alerts.py` | closings, and reports about failures |
| `api/fbr_print_data.py`, `fbr_notes.py`, `fbr_documents.py` | what is printed on invoices, on debit and credit notes, and on the papers around them |
| `api/fbr_letterhead.py`, `fbr_print_formats.py` | the top of every print with its color and signature, and choosing the print formats |
| `templates/`, `fbr_e_invoicing/print_format/` | how it is printed |
| `public/js/` | the additions to ERPNext's forms and lists |
| `public/js/fbr_ui.js`, `public/css/fbr_desk.css` | how all of them look: badges, buttons, tables, cards |
| `dock/`, `fbr_e_invoicing/sidebar/` | the modules on the left edge of the desk, and the sidebar of each. `workspace_sidebar/` is for the first releases of version 16. |
| `public/icons/`, `public/images/` | the icons of the modules, and the logo of the app |
| `patches/` | what `migrate` changes on existing sites |

Scripts that several forms share are pulled in with a line such as `// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}`. It stands in a comment so that linters can read the file. That is why the first line of the included file has to be a comment too.

## Rules

- **An invoice is never sent twice and an answer is never lost.** If you change the queue or the submission, think about what happens when the server stops, the database is locked or FBR does not answer at each line, and add a test.
- **A check is never sent to an address that records invoices.** Only the address decides which of the two happens. If an integrator has none for checks, the app sends nothing.
- **Never swallow a `frappe.QueryDeadlockError` during a request.** The database has then undone everything since the last commit, also what ERPNext did. If the request goes on, the user is told that an invoice was submitted although it was not.
- Prints have to work with wkhtmltopdf on version 16 and with Chrome and PlutoPrint on version 17. So use tables for columns, not flex or grid.
- One Company's trouble does not stop the others, and nothing about FBR stops a cashier.
- **Screens are made of Frappe's own parts.** Take badges, buttons, tables and cards from `fbr_ui.js`. It uses the parts of the current desk, and older ones in the first releases of version 16, which lack them. Name colors and distances by their job, such as `var(--ink-gray-8)`, so that dark mode works. `test_desk_design.py` finds what is outdated.
- **`Pak Compliance` is an app of its own.** Every new screen needs a place in one of its sidebars. List a document of ERPNext there only if the sidebar of its own module in ERPNext lists it, too. Otherwise Frappe opens it in this app, even for people who come from ERPNext. `test_desk_design.py` checks both. If you change a sidebar or the dock, change its `modified` as well, or `migrate` skips the file.
- All scripts share the object `fbr_e_invoicing`, and the desk loads the script of a form only once. So no two of them may give a function the same name: `test_desk_design.py` checks it.
- At most one button on a screen is highlighted. On an invoice that is ERPNext's own.
- Texts that users read go through `_()` or `__()`. Say what to do, not only what is wrong. The rows and columns of FBR's own forms stay in FBR's English words.
- **Translations** use Frappe's own files. `locale/main.pot` lists all texts. `bench create-po-file --app fbr_e_invoicing ur` starts a translation, here into Urdu, and `bench compile-po-to-mo --app fbr_e_invoicing` shows it on the site.
- The help link of a form is `documentation` in the JSON of its DocType. If you rename a heading of the guides, change the link too: `test_desk_design.py` checks it.
- Changes that FBR asks for name the rule in a comment, for example `rule 150XC`.
- Existing tax accounts, templates and rates belong to the user. The app never changes them by itself.
- **When a law changes**, correct `data/provisions.json`. Every row needs the law and a link to its text. Do not delete what has ended: give it its last day as `valid_until`, so that the app can tell people whose items still refer to it. The texts are summaries in plain words, not copies of the law. Then see whether [the page about sale types](docs/sale-types.md) and `data/sale_types.json` are still right. A test compares the two.
- `CHANGELOG.md` is written for the people who upgrade.

## Before you open a pull request

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files
```

GitHub runs the same checks, [Frappe's rules for Semgrep](https://github.com/frappe/semgrep-rules), and all tests on version 16 and on the development version.

## Releases

1. Set `__version__` in `fbr_e_invoicing/__init__.py` and describe the changes in `CHANGELOG.md`.
2. Write the list of texts for translators again: `bench generate-pot-file --app fbr_e_invoicing`
3. When the tests on `develop` have passed, tag the commit: `git tag v1.11.0 && git push upstream v1.11.0`.
4. GitHub publishes the release with the text from `CHANGELOG.md`.
