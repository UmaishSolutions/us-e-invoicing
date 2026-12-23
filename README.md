# Pak Compliance

Pak Compliance adds Pakistan FBR digital invoicing workflows to ERPNext. The user-facing app name is `Pak Compliance`; the technical app/package name used for installation is `fbr_e_invoicing`.

This app currently covers:
- FBR setup and credential storage
- Sales Invoice and POS Invoice payload generation and submission
- queue-based background processing and submission logs
- Pakistan tax-account and template setup helpers
- FBR print formats
- provincial sales tax reports

## Features

- FBR digital invoicing support for both Sales Invoice and POS Invoice
- `FBR E-Invoicing Setup` with sandbox and production modes
- payload preview from invoice forms through `Show FBR Payload`
- direct invoice submission through `Post to FBR`
- bulk Sales Invoice submission from list view through `Submit to FBR`
- POS auto-submission on submit
- queue-based background processing with `FBR Queue` and `FBR Logs`
- Pakistan tax-account, item tax-template, province tax-template, and withholding setup helpers
- provincial sales tax reports
- FBR Sales Invoice and FBR POS Invoice print formats, with the QR code and particulars FBR requires
- advance receipt invoices from Payment Entries, taken off the final invoice automatically
- records of invoices cancelled or edited in FBR's portal, with FBR's monthly limit
- digital signatures with the company's own certificate
- `FBR Outlet` records with a printable signboard and a camera checklist
- Pak Compliance workspace with setup, masters, queue, logs, and report access

## Compatibility

Use the branch that matches your Frappe / ERPNext major version.

| Frappe / ERPNext | Git branch |
| --- | --- |
| Version 15 | `version-15` |
| Version 16 | `version-16` |

## Installation

Clone the branch that matches your stack, then install the technical app name `fbr_e_invoicing`.

```bash
# Frappe / ERPNext v15
bench get-app --branch version-15 https://github.com/DeliveryDevs-ERP/Pakistan-Compliance.git

# Frappe / ERPNext v16
bench get-app --branch version-16 https://github.com/DeliveryDevs-ERP/Pakistan-Compliance.git

bench --site <site-name> install-app fbr_e_invoicing
```

After installation, run migration if your site already existed:

```bash
bench --site <site-name> migrate
```

## What Install Sets Up Automatically

On install and migrate, the app provisions the app metadata it ships with, including:
- workspace and navigation entries
- custom fields and client scripts
- FBR setup, queue, log, and master doctypes
- fixtures and setup instructions block
- provincial sales tax reports
- FBR Sales Invoice and FBR POS Invoice print formats
- Pakistan tax-account and tax-template setup hooks

These masters are populated automatically:
- provinces
- FBR sale types

HS Codes and UOMs are **not** fetched on a fresh install. The sync requires a valid PRAL authorization token, and that token is normally empty until you configure `FBR E-Invoicing Setup`. Treat HS Code and UOM fetching as a manual post-setup step through `Fetch Master Data`.

## First-Time Setup

FBR settings are kept per company. Complete the setup in this order:

1. On `Company`, open the FBR tab and turn on `Enabled`.
2. Choose `Mode`.
3. Enter the `Sandbox Token` and, once you have it, the `Production Token`. Both are stored encrypted, and the one for the current mode is used.
4. Leave `API Endpoint` blank to use FBR's endpoint for the selected mode.
5. Set the company's `Tax ID`, `Province` and address.
6. Choose `Sales Invoice Posting`: `Manual` (default) or `Automatic` on submit.
7. Choose what happens to `Returns` (see [Returns and debit notes](#returns-and-debit-notes)).
8. Enter the `Software Registration No` FBR gave you. It is printed on invoices.
9. If customers pay in advance, choose the `Advance Receipt Invoice Account`, a liability account (see [Advance receipt invoices](#advance-receipt-invoices)).
10. Check the `Income Tax Note` that is printed on invoices (see [Print Formats](#print-formats)).
11. Optional: attach a `Signing Certificate` (see [Digital signatures](#digital-signatures)).
12. In `FBR E-Invoicing Setup`, click `Fetch Master Data`.

FBR only accepts calls from IP addresses that PRAL has whitelisted. Give your server's public IP address when you apply for the token.

### Mode and API Endpoint

`Mode` controls whether the app is working against FBR's sandbox-testing flow or the live production flow.

| Mode | Endpoint to use | Purpose |
| --- | --- | --- |
| `Sandbox Testing` | `https://gw.fbr.gov.pk/di_data/v1/di/postinvoicedata_sb` | test submissions and sandbox payload behavior |
| `Production` | `https://gw.fbr.gov.pk/di_data/v1/di/postinvoicedata` | live submissions to FBR |

Important notes:
- A blank `API Endpoint` follows the mode. If you fill it in, an FBR endpoint that does not match the mode is refused.
- `Sandbox Testing` uses sandbox-specific payload behavior, including `scenarioId`.
- `Production` is for real submission and should only be used with the live endpoint and live credentials.

## Daily Workflows

### Sales Invoice

The app adds FBR validation and submission controls to `Sales Invoice`.

Available actions and behavior:
- `Show FBR Payload` lets users inspect the payload that will be sent.
- `Post to FBR` is available on submitted invoices.
- Sales Invoice list view includes a bulk action: `Submit to FBR`.
- Submission status is reflected on the form through FBR status fields and indicators.

### Checking an invoice first

- `Check FBR Data` runs local checks. Nothing leaves the server.
- `Validate with FBR` asks FBR to validate the invoice without recording it.

### What is reported

- Amounts are in company currency. Each tax row is reported by its account's `FBR Tax Type`: Sales Tax, Further Tax, Extra Tax, FED or Sales Tax Withheld. If that is blank, the account name decides.
- 3rd Schedule goods need `FBR Retail Price` on the Item. Their tax is due on the retail price, so charge it as an `Actual` amount.
- Reduced rate and exempt goods use the SRO fields on the Item. `FBR > Rate and SRO` on the Item fills them from FBR's own lists.
- `FBR Rate` on the Item is only for rates that are not a plain percentage, such as `18% along with rupees 60 per kilogram`.
- FED in sales tax mode is reported as sales tax. Other FED is reported as FED.
- `Validate with FBR` also warns when a registered buyer is not on the Active Taxpayers List.
- The buyer's registration is checked with FBR when posting. `FBR Registration` on the Customer is used if that check is unavailable.
- `FBR UOM` on a UOM overrides the unit name sent to FBR.

Untick `Submit to FBR` on invoices that do not go to FBR, such as exports.

### Advance receipt invoices

Since SRO 2063(I)/2026 (rule 160), every advance payment needs its own invoice when it is received. Its output tax belongs in that month's return. The final invoice refers to these invoices and does not count their value and tax again.

1. Submit the customer's `Payment Entry` against the `Sales Order`.
2. On the Payment Entry, use `Create > Advance Receipt Invoice`. The draft covers the paid share of every item, with its tax, and is settled by the payment. Submit it and post it to FBR like any other invoice.
3. Invoice the Sales Order as usual. When the invoice is first saved, the advances of its orders are listed on the FBR tab and taken off in the taxes table. FBR receives only the remaining value, quantity and tax.

Good to know:
- The value of an advance stays in the `Advance Receipt Invoice Account` until the supply is invoiced, then it becomes income. If the account is blank, the company's `Default Deferred Revenue Account` is used.
- Each advance keeps the tax rate of the day it was received. The rest is taxed at the rate on the final invoice.
- With partial deliveries, each invoice uses up the advances until nothing is left. Lower the value on the FBR tab to keep some for a later invoice.
- An invoice that was fully paid in advance has nothing left to report. It is not sent and shows `Paid in Advance`.
- To refund an advance, make a return of its advance receipt invoice. [Returns and debit notes](#returns-and-debit-notes) applies to it.
- `FBR Invoice Status` lists advance payments against Sales Orders that have no invoice yet as `Advance, No Invoice`.

FBR's published API has no document type for these invoices, so they are sent as a `Sale Invoice`. Confirm this with PRAL. `FBR > Document Types at FBR` on the Company shows the types FBR accepts today.

### Returns and debit notes

FBR's API (v1.12) accepts only a `Sale Invoice` and a `Debit Note`. Under rules 20 and 21 of the Sales Tax Rules 2006, a supplier's debit note *raises* the value of a sale. A return lowers it, and is documented by the registered buyer's own debit note or, for an unregistered buyer, by the supplier's credit note.

`Returns` on the Company therefore has three choices:

| Choice | What happens |
| --- | --- |
| `Do Not Post` (default) | Returns stay in ERPNext and are listed as `Return, Not Sent` in `FBR Invoice Status`. |
| `Post as Debit Note` | Returns go to FBR as a `Debit Note`. |
| `Post as Credit Note` | Returns go to FBR as a `Credit Note`, which is not in the published API. |

Ask PRAL, your licensed integrator or your tax adviser before choosing one of the last two.

ERPNext debit notes (`Is Rate Adjustment Entry (Debit Note)`) are always sent as a `Debit Note`.

Any note sent to FBR needs the original invoice in `Return Against`, the original's FBR Invoice Number and a `Reason for Note`. FBR rejects notes more than 180 days after the original.

### Correcting an invoice FBR has accepted

FBR has no API for this. The correction is made in FBR's portal first, then recorded here:

1. Cancel the invoice or edit its items in FBR's portal. This is possible for 72 hours after it was generated, or until the end of the month if that is earlier. Afterwards, apply in IRIS for the Commissioner's approval.
2. On the invoice, use `FBR > Record FBR Correction`. Choose `Edited` if only some items were cancelled. Enter the value that was corrected. After 72 hours it asks for the approval reference.
3. Cancel the invoice in ERPNext.
4. If it was *edited* at FBR, amend it and enter the details as edited. The amended invoice keeps the FBR Invoice Number and is not sent again. Date and customer cannot change.

Until step 2 is done, an invoice FBR has accepted cannot be cancelled in ERPNext. FBR lets each item be edited once and does not allow an edited invoice to be cancelled.

FBR also limits corrections to 10% of last month's sales. The dialog and `FBR Invoice Status` show how much is left this month. This is an estimate from the invoices and corrections recorded in ERPNext, so going over it gives a warning and blocks nothing. FBR's portal decides. Corrections approved by the Commissioner are not counted.

### When FBR cannot be reached

Invoices wait in `FBR Queue` and are retried until FBR is back, without using up their retries. Until then they print with `ISSUED IN OFFLINE MODE`. They must be uploaded within 24 hours of service being restored: `FBR Invoice Status` shows how long each one has been waiting.

### POS Invoice

The app adds FBR validation and POS submission behavior to `POS Invoice`.

Available actions and behavior:
- `Show FBR Payload` lets users inspect the POS payload.
- on submit, the app automatically submits or queues the POS invoice for FBR processing
- `Post to FBR` is available for submitted invoices in failure or retry states
- submission status is reflected on the form through FBR status fields and indicators

POS is **not** auto-submitted on save. The automatic flow happens on submit.

### Queue and Logs

The operational doctypes are available from the Pak Compliance workspace:
- `FBR Queue`
- `FBR Logs`

Queue processing runs through the scheduler. The shipped scheduler event processes the FBR queue every 15 minutes.

`FBR Logs` keeps what was sent and what FBR answered. Logs cannot be edited, and those of accepted invoices cannot be deleted for six years.

### Digital signatures

Rule 150R(4)(b) asks for a digital signature on every invoice. To sign invoices, attach the company's `.p12` or `.pfx` file as a private file on the Company's FBR tab and enter its password. Use a certificate from an accredited provider. A self-made one works technically but proves nothing.

Each invoice is signed after FBR accepts it. The signature covers the FBR Invoice Number and exactly what was sent (SHA-256, RSA or EC). It is printed on the invoice and kept in `FBR Logs`, where `Verify Signature` checks it. If signing fails, the invoice stays valid and the reason is in the Error Log.

FBR has not published a signature format and its API has no field for one, so the format is this app's own.

### Outlets, signboard and camera

Create an `FBR Outlet` for each shop or counter. Its `To Do` lists what is still missing:
- **Signboard**, rule 150R(11): the `FBR Signboard` print format has FBR's logo, the text "Integrated with FBR" and the software registration number. The logo from FBR's website is small, so ask FBR for a larger file for a big sign.
- **Camera**, rule 150R(8): only where FBR requires one. Recordings must be kept for at least one month. The app records that the camera is there. It does not connect to it.

### Pakistan Tax Setup

The app includes Pakistan-specific setup helpers and data for:
- tax accounts
- item tax templates
- province-specific tax charge templates
- withholding defaults

Use `Setup Tax Accounts + Templates` from `FBR E-Invoicing Setup` when you need to create or backfill this data for existing Pakistan companies.

## Workspace, Masters, Reports, and Print Formats

### App-Owned Records and Masters

The app ships and exposes these main records and masters:
- `FBR E-Invoicing Setup`
- `FBR Queue`
- `FBR Logs`
- `HS Code`
- `FBR Sale Type`
- `Province`
- `FBR Outlet`

The workspace also links to standard `UOM` records because they are part of the FBR master-data workflow.

### Reports

The app ships provincial sales tax reports for:
- Punjab
- Sindh
- KPK
- Balochistan
- Capital Territory
- Gilgit Baltistan
- Azad Jammu and Kashmir

`FBR Invoice Status` lists every Sales and POS Invoice with its FBR status, number and error.

### Print Formats

The app ships these print formats:
- `FBR Sales Invoice`
- `FBR POS Invoice`
- `FBR Signboard`, for `FBR Outlet`

The two invoice formats print the particulars of rule 150R(13), the FBR logo and a 1 x 1 inch QR code of the FBR Invoice Number. An invoice FBR has accepted prints exactly what was sent. To use the QR code in your own print format:

```jinja
{{ fbr_qr_code(doc.custom_fbr_invoice_number) }}
```

Invoices also carry a note asking the buyer to withhold income tax under section 153. It names no rate, because rates change every July and depend on the seller. Write your own text in `Income Tax Note` on the Company, or untick `Print Income Tax Note`. The rates for tax year 2027 include:

| Payment | Company | Others |
| --- | --- | --- |
| Goods in general | 5% | 5.5% |
| Rice, cotton seed, edible oils | 1.5% | 1.5% |
| IT services | 4% | 4% |
| Certain services listed on the card | 7% | 7% |
| Other services | 14% | 14% |
| Contracts | 7.5% | 8% |

They double if the seller is not on the Active Taxpayers List. See FBR's rate card for the full list.

## Not Covered

- The reason for a note and the detailed FED particulars are printed, but the API has no fields for them.
- Cancelling or editing invoices at FBR, which is only possible in the portal.
- Alert messages to FBR about faults (rule 150R(6)) and the 24-hour failure report (rule 150XA). Report these to FBR yourself.
- Daily, weekly and monthly closing reports for sales outside POS (rule 150R(4)(f)).
- Encryption of stored invoices (rule 150R(4)(d)). Use an encrypted disk or database on the server.
- Installing cameras and signboards. The app only keeps track of them.

## Requirements This App Follows

- [Technical Documentation for DI API v1.12](https://download1.fbr.gov.pk/Docs/20257301172130815TechnicalDocumentationforDIAPIV1.12.pdf), 24 July 2025
- [Sales Tax Rules 2006](https://download1.fbr.gov.pk/Docs/202691810951482SalesTaxRules.pdf), Chapters III and XIV
- [SRO 1666(I)/2026](https://download1.fbr.gov.pk/SROs/202693089244653SRO1666dated29-09-2026.pdf), 29 September 2026
- [SRO 2063(I)/2026](https://download1.fbr.gov.pk/SROs/202611512115850979SRO2063dated5-11-2026.pdf), 5 November 2026, on advance receipt invoices
- [Withholding tax rate card for tax year 2027](https://download1.fbr.gov.pk/Docs/202681113864992WithholdingTaxRatesCard2027.pdf)
- [STGO 01 of 2026](https://download1.fbr.gov.pk/Docs/2026331133557466STGO01of2026.pdf), 30 March 2026, on cancelling and editing
- PRAL's Digital Invoicing User Manual v1.6, April 2026

## Troubleshooting

- If `Fetch Master Data` fails, verify the token for the selected `Mode` on the default Company.
- Do not expect HS Codes and UOMs to appear on a clean install until credentials are configured and `Fetch Master Data` has been run successfully.
- If an invoice failed with "FBR may have accepted this invoice", FBR's answer was lost. It is not resent automatically, because that could report it twice. Check IRIS first, then use `Post to FBR`.
- If queue items stay pending, remember that scheduled processing runs every 15 minutes.
- If you are updating an existing site, run `bench --site <site-name> migrate` after pulling the new code.

## Future Work

- a dedicated operational dashboard with a route/UI, real-time stats, queue counts, and recent activity
- richer retry-policy controls such as priority-based processing, configurable retry limits, and backoff strategy controls
- user-facing alerts and notification workflows

## Technical Notes

- GitHub repository: `https://github.com/DeliveryDevs-ERP/Pakistan-Compliance`
- user-facing name: `Pak Compliance`
- technical install name: `fbr_e_invoicing`

## License

This project is licensed under the MIT License. See [license.txt](license.txt).
