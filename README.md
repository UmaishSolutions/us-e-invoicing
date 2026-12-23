# Pak Compliance

FBR digital invoicing for ERPNext. The app reports Sales Invoices and POS Invoices to Pakistan's Federal Board of Revenue (FBR), and prints them with the FBR invoice number and QR code, on A4 or on the 80 mm paper of a till.

The app is called `Pak Compliance` on the desk. Its technical name, used for installing, is `fbr_e_invoicing`.

![The FBR Dashboard with made-up sample data: how many invoices need attention, which ones FBR does not have and why, and the invoices of the last 31 days](docs/images/fbr-dashboard.png)

## What It Does

**Reporting invoices**
- sends Sales Invoices and POS Invoices to FBR's Digital Invoicing API, by hand or on submit
- checks each invoice before it is sent, and explains FBR's error codes in plain words
- keeps invoices in a queue while FBR cannot be reached, and never sends one twice by itself
- shows on the FBR Dashboard which invoices FBR does not have, and why
- corrects rejected invoices from the item and sends them again

**Special cases**
- advance receipt invoices for payments received before the supply
- returns and debit notes
- invoices that were cancelled or edited in FBR's portal, with FBR's monthly limit

**Taxes**
- creates the tax accounts, tax templates and withholding categories that Pakistani companies need
- taxes goods at their own rate, 3rd Schedule goods on their retail price, and services by the province of the buyer
- has a sales tax report for the monthly return, and a check for missing HS Codes, provinces and rates

**Records FBR asks for**
- daily, weekly and monthly closings of all sales
- a log of failures with the 24-hour report to FBR
- encrypted storage of what was sent, digital signatures, and a list of outlets with their signboard

## Compatibility

| | Version |
| --- | --- |
| Frappe and ERPNext | 16.0.0 or newer, including 17 |
| Python | 3.14 or newer, as version 16 itself needs |

The tests pass on 16.0.0, 16.55 and the development version of 17. On version 16, use the newest release:
- Before 16.33, ERPNext cannot calculate the tax on the retail price of 3rd Schedule goods. You would have to [enter it by hand](docs/administration.md#tax-on-the-retail-price).
- ERPNext 16.0.0 refuses a credit note for an invoice with allocated payments until you clear its Advance Payments table.

## Installation

```bash
bench get-app --branch develop https://github.com/UmaishSolutions/us-e-invoicing.git
bench --site <site-name> install-app fbr_e_invoicing
```

This adds the workspace, the provinces and FBR's sale types. Companies in Pakistan also get their tax accounts and templates. HS Codes and units come from FBR and need a token first, see step 6 below.

## Setting It Up

You need a token from PRAL, FBR's IT company. Apply for it in IRIS under Digital Invoicing, and give the public IP address of your server: FBR only answers addresses that PRAL has whitelisted.

The FBR Dashboard and the workspace show the steps and tick off what is done.

**Test first**

1. On the `Company`, enter the `Tax ID` (NTN or CNIC), the `Province` and an address.
2. On its FBR tab, tick `Enable FBR Digital Invoicing`. Leave `Mode` on `Sandbox Testing`.
3. Enter the `Sandbox Token`, save, and click `Test Connection`.
4. Choose `Sales Taxes on Invoices`: `From the Item Tax Templates` if you sell goods, `By Province of the Customer` if you sell services.
5. Choose `Sales Invoice Posting`: `Manual`, or `Automatic` to send invoices when they are submitted. POS Invoices are always sent on submit.
6. Open `FBR E-Invoicing Setup` and click `Fetch from FBR` to get HS Codes and units.
7. Open the report `FBR Data Check`. It lists the items and customers that still lack something, and can fill in many at once.
8. Choose the [print formats](docs/administration.md#printing) with FBR's logo and QR code.
9. Submit an invoice and use `FBR > Post to FBR`.

PRAL asks for some of FBR's test cases before it hands out the token for production. IRIS shows which ones. The FBR Dashboard lists all 28 and marks those that were accepted.

**Then go live**

1. Cancel your test invoices, because they are in your books like any others. If the site has no real transactions yet, ERPNext's `Transaction Deletion Record` removes them all.
2. Enter the `Production Token` and change `Mode` to `Production`.
3. Enter your STRN and the `Software Registration No` FBR gave you. They are printed on invoices, with the [logo, address and phone](docs/administration.md#the-top-of-every-print) of the Company.
4. Decide what happens to [returns](docs/user-guide.md#returns-and-debit-notes). If customers pay in advance, also choose the `Advance Receipt Invoice Account`, a liability account.
5. Under `Failure Reports`, enter who is alerted, and the email addresses of FBR and your Commissioner.
6. Keep a safe copy of `encryption_key` from `sites/<site-name>/site_config.json`. Without it, the records of what was sent [cannot be read](docs/administration.md#encrypted-records).

From that day on, the dashboard lists every invoice that FBR should have but does not.

## Upgrading

Make a backup, then:

```bash
bench update --apps fbr_e_invoicing
```

If you pull the code yourself, run `bench --site <site-name> migrate` and `bench restart` afterwards. [CHANGELOG.md](CHANGELOG.md) says what an upgrade changes.

## Guides

- [User guide](docs/user-guide.md), for the people who write invoices and file returns
- [Administration](docs/administration.md): taxes, sending, permissions, signatures, encryption and troubleshooting

## Not Covered

- **Cancelling or editing invoices at FBR.** This is only possible in FBR's portal. The app records what was done there.
- **Alerts sent directly into FBR's system**, rule 150R(6). FBR has published no interface for them, so they go by email or through PRAL's portal.
- **Noticing that the server itself is off.** Create an `FBR Incident` yourself.
- **Sending the reason for a note and detailed FED particulars.** They are printed, but FBR's API has no fields for them.
- **Installing cameras and signboards.** The app only keeps track of them.

## Rules This App Follows

- [Technical Documentation for DI API v1.12](https://download1.fbr.gov.pk/Docs/20257301172130815TechnicalDocumentationforDIAPIV1.12.pdf), 24 July 2025
- [Sales Tax Act 1990](https://download1.fbr.gov.pk/Docs/20267171373418951SalesTaxAct1990updatedupto30.06.2026.pdf), sections 23 and 24, updated to 30 June 2026
- [Sales Tax Rules 2006](https://download1.fbr.gov.pk/Docs/202691810951482SalesTaxRules.pdf), Chapters III and XIV
- [SRO 1666(I)/2026](https://download1.fbr.gov.pk/SROs/202693089244653SRO1666dated29-09-2026.pdf), 29 September 2026
- [SRO 2063(I)/2026](https://download1.fbr.gov.pk/SROs/202611512115850979SRO2063dated5-11-2026.pdf), 5 November 2026, on advance receipt invoices
- [STGO 01 of 2026](https://download1.fbr.gov.pk/Docs/2026331133557466STGO01of2026.pdf), 30 March 2026, on cancelling and editing
- [Withholding tax rate card for tax year 2027](https://download1.fbr.gov.pk/Docs/202681113864992WithholdingTaxRatesCard2027.pdf)
- PRAL's Digital Invoicing User Manual v1.6, April 2026

The app helps you follow these rules. It does not replace a tax adviser.

## Development

| Folder | Content |
| --- | --- |
| `fbr_e_invoicing/api` | building, checking and sending invoices, the queue, corrections, closings |
| `fbr_e_invoicing/fbr_e_invoicing` | doctypes, reports, print formats, the dashboard and custom fields |
| `fbr_e_invoicing/public/js` | the additions to ERPNext's forms and lists |
| `fbr_e_invoicing/data` | the tax accounts, templates and rates the app creates |
| `fbr_e_invoicing/patches` | what `migrate` changes on existing sites |

Run the tests on a site you can throw away, never on a live one:

```bash
bench --site <test-site> set-config allow_tests true
bench --site <test-site> run-tests --app fbr_e_invoicing
```

They need no token and send nothing to FBR.

Before your first commit, install the formatting and lint checks:

```bash
cd apps/fbr_e_invoicing
pre-commit install
```

Scripts that several forms share are pulled in with a line such as `// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}`. It stands in a comment so that linters can read the file, which means that the first line of the included file has to be a comment too.

Report problems in the [issue tracker](https://github.com/UmaishSolutions/us-e-invoicing/issues). Leave out tokens, tax numbers and customer names.

## License

MIT, see [license.txt](license.txt).
