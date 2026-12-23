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
- FBR Sales Invoice and FBR POS Invoice print formats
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
7. In `FBR E-Invoicing Setup`, click `Fetch Master Data`.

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
- Returns and debit notes are sent as a `Debit Note` with the original's FBR Invoice Number, so the original has to be accepted first.
- 3rd Schedule goods need `FBR Retail Price` on the Item. Their tax is due on the retail price, so charge it as an `Actual` amount.
- Reduced rate and exempt goods use the SRO fields on the Item.
- The buyer's registration is checked with FBR when posting. `FBR Registration` on the Customer is used if that check is unavailable.
- `FBR UOM` on a UOM overrides the unit name sent to FBR.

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
