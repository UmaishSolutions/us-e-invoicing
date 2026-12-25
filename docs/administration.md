# Administration

For those who set up the app and keep it running. The first setup is in the [README](../README.md#setting-it-up). Daily work with invoices is in the [User Guide](user-guide.md), and what each sale type is for in [Sale Types, Schedules and SROs](sale-types.md).

**Settings**
- [The FBR tab of the Company](#the-fbr-tab-of-the-company)
- [Licensed integrator](#licensed-integrator)
- [Taxes](#taxes)
- [Withholding tax](#withholding-tax)
- [Sales tax withheld from suppliers](#sales-tax-withheld-from-suppliers)
- [Tax deadlines](#tax-deadlines)
- [How invoices are sent](#how-invoices-are-sent)
- [Notifications](#notifications)
- [Invoices by email](#invoices-by-email)
- [Active taxpayers and filers](#active-taxpayers-and-filers)
- [Permissions](#permissions)
- [Printing](#printing)

**Records FBR asks for**
- [Digital signatures](#digital-signatures)
- [Encrypted records](#encrypted-records)
- [Copies and backups](#copies-and-backups)
- [Outlets, signboard and camera](#outlets-signboard-and-camera)

**Keeping it running**
- [Background jobs](#background-jobs)
- [Connecting other apps](#connecting-other-apps)
- [Troubleshooting](#troubleshooting)
- [Removing the app](#removing-the-app)

## The FBR tab of the Company

Each Company has its own settings and tokens. The top of the tab shows what it does with FBR now and what is still missing.

| Setting | What it does |
| --- | --- |
| `Enable FBR Digital Invoicing` | Checks the invoices of this Company against FBR's rules and reports them. |
| `Mode` | `Sandbox Testing` uses FBR's test system. What it accepts is not a tax invoice. `Production` is the real one, so the app asks once more before you go live. |
| `Reporting to FBR Since` | Set on the day you go live. Older invoices do not appear as missing. |
| `Licensed Integrator` | Who passes your invoices on to FBR. Leave it blank if that is PRAL. See [Licensed integrator](#licensed-integrator). |
| `Sandbox Token`, `Production Token` | The tokens from PRAL or your licensed integrator. They are stored encrypted. |
| `Business Activities and Sectors` | What the Company does, as chosen in IRIS. FBR decides by it [which test cases](sale-types.md#which-test-cases-fbr-wants) it wants before you get the token for production. |
| `Sales Invoice Posting` | `Automatic` sends Sales Invoices when they are submitted. With `Manual`, somebody clicks `Post to FBR`. POS Invoices are always sent on submit. |
| `Returns` | Whether returns go to FBR, and as what. See the [User Guide](user-guide.md#returns-and-debit-notes). |
| `Sales Taxes on Invoices` | Where the tax comes from. See [Taxes](#which-tax-an-invoice-gets). |
| `Advance Receipt Invoice Account` | A liability account. It holds the value of advance receipt invoices until the supply is invoiced. Blank uses the `Default Deferred Revenue Account`. |
| Everything under `Printing` | See [Printing](#printing). |
| `Signing Certificate`, `Certificate Password` | See [Digital signatures](#digital-signatures). |
| `Email Invoices to Customers`, `Email Template` | See [Invoices by email](#invoices-by-email). |
| `Failure Reports` | See [Notifications](#notifications). |
| `Withhold Sales Tax from Suppliers` and its accounts | See [Sales tax withheld from suppliers](#sales-tax-withheld-from-suppliers). |
| `Remind of Tax Deadlines` and everything below it | See [Tax deadlines](#tax-deadlines). |

## Licensed integrator

Invoices reach FBR through a licensed integrator, which you choose in IRIS under Digital Invoicing. That is either PRAL, FBR's own IT company, or another one on [FBR's list](https://fbr.gov.pk/list-of-license-interprator/173967/173971).

| Your choice in IRIS | What to do here |
| --- | --- |
| PRAL | Leave `Licensed Integrator` on the Company blank, and enter the tokens from PRAL. The invoices go straight to FBR. |
| Another integrator | Enter it as described below. The invoices go to the integrator, which passes them on. |

**Tokens of your own:** since Sales Tax General Order 46 of 18 December 2026, PRAL gives tokens only to the licensed integrator of a company, and no longer to the company or its software provider. Tokens that a company holds are withdrawn once its integrator sends the invoices. The order does not say what happens to companies that have chosen PRAL itself, so ask PRAL whether your token stays valid.

**To enter an integrator:**

1. Ask it for the documentation of its interface, and for a key for the sandbox and one for production.
2. Create an `FBR Integrator` under `FBR Setup`, with these addresses:

| Field | What to enter |
| --- | --- |
| `Production`, `Sandbox` | Where invoices are sent to. |
| `Production, Check Only`, `Sandbox, Check Only` | Where an invoice is only checked, for `Validate with FBR`. If the integrator has no such address, leave it blank. The app then sends nothing, because the other address would record the invoice. |
| `Address for Lookups` | For HS Codes, units, rates, and the status of customers and suppliers. If the integrator does not pass on these questions, leave it blank. Then nothing of this is updated any more, and you enter `FBR Registration` on your customers yourself. |
| `Header with the Token`, `Text Before the Token`, `More Headers` | How the integrator wants to get your key, for example in `X-API-Key`, or in `Authorization` with `Bearer` before it. |
| `FBR's Answer Is In` | Blank if the integrator returns FBR's answer as it is. If it puts it into an answer of its own, the field that has it, for example `data.fbr_response`. |

3. On the FBR tab of the Company, choose it as `Licensed Integrator`, and enter its two keys as `Sandbox Token` and `Production Token`.
4. Click `Test Connection`. Then send a few invoices in `Sandbox Testing` before you go live.

The app sends every integrator the invoice in FBR's own format (DI API v1.12). If yours wants another one, a small app of your own can [translate it](#connecting-other-apps).

**What the integrator wants from you.** Before it takes you on, it has to know which software you use, and needs your signature that no sales are kept from FBR. `FBR > Software Declaration` on the Company prints both, together with the test cases that FBR's sandbox has accepted. The app [sends these tests for you](sale-types.md#sending-fbrs-test-cases). Keep them as evidence: the order asks for it. Retailers of Tier 1 also enter each machine that sells, under `Terminals` on its [`FBR Outlet`](#outlets-signboard-and-camera).

Good to know:
- The order gives you 10 working days to register through your integrator, and 15 working days for the tests after it got the sandbox token.
- The servers of the integrator and the data of your invoices have to be in Pakistan. If your ERPNext is hosted abroad, ask the integrator what this means for you.
- Enter `Licence Valid Until`, and the dashboard reminds you 30 days before. If FBR ends a licence, you have 90 days to move to another integrator.

## Taxes

### What the app creates

Every Company in Pakistan gets these once, when it has its chart of accounts:

- tax accounts
- 40 item tax templates, among them `FBR Standard GST 18%`
- a sales and a purchase tax template for each province with a sales tax on services
- 18 withholding tax categories, one for each kind of payment, with the rates for companies and others, filers and non-filers
- a ledger for each section of the income tax you withhold, and two for the tax that customers withhold from you

After that they are yours. The app does not change them or bring back what you deleted. To get missing ones, open `FBR E-Invoicing Setup` and click `Create Missing Accounts and Templates`.

The withholding categories are the one exception: ERPNext needs a rate for every tax year, so each July they get an entry for the new year with **the same rate as before**. See [Withholding tax](#withholding-tax).

### When rates change

Rates change every July with the budget. Check your templates against the new law then. The app cannot do this for you.

The sale types and SROs of your items may change as well:

1. Update the app. Each release renews its [library of the law](sale-types.md#the-library-of-provisions).
2. Open `FBR Data Check` with the type `Sale Types`. It lists the items with an SRO that has ended, and those that the law now names under another sale type.

The province templates come with these standard rates on services:

| Province | Rate |
| --- | --- |
| Punjab | 16% |
| Sindh | 15% (13% until June 2024) |
| Khyber Pakhtunkhwa | 15% |
| Balochistan | 15% |
| Azad Jammu and Kashmir | 16% |
| Islamabad Capital Territory | 15% (16% until June 2022) |

There is no template for Gilgit-Baltistan. Many services have a reduced rate. They need a template of their own.

If a site was set up with an older rate, `FBR Data Check` with the type `Tax Templates` points it out. To correct it:

1. On `FBR E-Invoicing Setup`, click `Create Missing Accounts and Templates`. This adds the account for the new rate.
2. Open the `Sales Taxes and Charges Template` of the province and enter the new account and rate.

### Which tax an invoice gets

`Sales Taxes on Invoices` on the Company has two choices:

- **From the Item Tax Templates**, for goods. Each item brings its own rate through its `Item Tax Template`.
- **By Province of the Customer**, for services. The province of the customer becomes the `Tax Category` of the invoice, which selects the tax template of that province. POS Invoices keep the taxes of their `POS Profile`.

These mistakes lead to a wrong tax. `FBR Data Check` finds them with the type `Tax Templates`:

- **Several sales taxes in one template.** ERPNext then charges all of them. Each rate needs its own template.
- **A rate in the taxes table as well as in the Item Tax Template.** Items that have no template for that account are then taxed twice.
- **A till at which nothing adds sales tax.** Its `POS Profile` needs a tax template with sales tax, or `Automatically Add Taxes from Item Tax Template` has to be ticked in the `Accounts Settings`. A cashier only gets a warning, because the sale has to go on.

### How taxes are reported

`FBR Tax Type` on the `Account` decides what a tax is to FBR: `Sales Tax`, `Sales Tax on Services`, `Further Tax`, `Extra Tax`, `FED`, `Sales Tax Withheld`, one of the [levies](#levies) or `Not Reported`. If it is blank, the app decides by the name of the account.

`Sales Tax on Services` is the tax of a province, which has a return of its own. In Islamabad, FBR taxes services as well. Accounts with `Islamabad` or `ICT` in their name therefore count as `Sales Tax`.

The type also decides what is input tax on purchases. If the name of an account does not tell, `FBR Data Check` points it out.

### POS service fee

Retailers of Tier 1 whose tills are integrated with FBR collect Rs 1 with each invoice and pass it on to FBR (SRO 1006(I)/2021). To charge it:

1. Open the `Sales Taxes and Charges Template` that is chosen on the `POS Profile` of these tills.
2. Click `Add POS Service Fee` and save. The app adds a row of Rs 1 and creates an account for it if there is none.

The fee is no tax. The receipt shows it, but it is not reported with the invoice. The [sales tax return](user-guide.md#the-sales-tax-return) has it in row 35a.

If you have an account for it already, the app knows it by its name: `POS` or `FBR` and then `Fee`.

### Levies

Three levies are paid with the sales tax return, but are no sales tax. They are not reported with the invoice. The [return](user-guide.md#the-sales-tax-return) has each of them in a row of its own:

| `FBR Tax Type` | Row | Known by names such as |
| --- | --- | --- |
| `Petroleum Levy` | 34 | `Petroleum Levy`, `Petroleum Development Levy`, `PDL` |
| `Climate Support Levy` | 34a | `Climate Support Levy`, `Carbon Levy`, `CSL` |
| `NEV Adoption Levy` | 34b | `NEV Adoption Levy`, `New Energy Vehicle Levy` |

The app does not create accounts for them. Add an account and a row in the taxes table of your template. If the account has another name, choose the type yourself. An account whose name has the word `Levy` in it, but is none of these, counts as `Not Reported`.

### Tax on the retail price

[3rd Schedule goods](user-guide.md#3rd-schedule-goods) are taxed on their `FBR Retail Price`. For this, the app adds the type `On Retail Price` to ERPNext's taxes table. Your templates can stay as they are: when such goods are sold, the type of the sales tax changes from `On Net Total` by itself.

ERPNext can calculate this since version 16.33. On an older version, either update ERPNext and run `migrate`, or enter this tax by hand: in the taxes table of the invoice, with the type `Actual` and its amount. The app stops invoices on which it is wrong.

## Withholding tax

The categories have the rates of [FBR's card for tax year 2027](https://download1.fbr.gov.pk/Docs/202681113864992WithholdingTaxRatesCard2027.pdf), July 2026 to June 2027. How they are used is in the [User Guide](user-guide.md#tax-you-withhold).

| Payment for | To a company | To anyone else |
| --- | --- | --- |
| Goods | 5% | 5.5% |
| Rice, cotton seed, edible oils | 1.5% | 1.5% |
| Toll manufacturing | 9% | 11% |
| Services | 14% | 14% |
| Listed services with a reduced rate | 7% | 7% |
| IT services | 4% | 4% |
| Independent professionals | 15% | 15% |
| Advertising in electronic and print media | 1.5% | 1.5% |
| Terminal and port services | 12% | no rate |
| Contracts | 7.5% | 8% |
| Contracts of sportspersons | 15% | 15% |
| Services to exporters | 1% | 1% |
| Rent | 15% | rises with the amount |
| Brokerage and commission | 12% | 12% |
| Commission of advertising agents | 10% | 10% |

They are doubled if the supplier is not on the Active Taxpayers List. For sales to dealers and retailers, there are also `WHT 236G` and `WHT 236H`.

- **Each July**, compare the rates with the new card. Change them in the `Tax Withholding Category`, in the rows of the new year.
- **Which rate counts** is decided by the `Tax Withholding Group`, for example `Company, Non-Filer`. The app sets it from the type and the filer status of the supplier. A group of your own stays, if the category has a rate for it.
- **For the statement and the certificates**, a category needs a `Section`. Enter it in categories of your own.
- **Not everybody has to withhold.** Individual traders, for example, only have to under section 153 with a turnover above Rs 200 million. Ask your tax adviser.

**Sites from before version 1.13** also have the old categories. Their names contain a rate, and they take the tax from the amount without sales tax. They still work and are not changed. To switch, click `Create Missing Accounts and Templates` on `FBR E-Invoicing Setup`, then choose the new categories on your suppliers and items. Start with a new financial year or quarter if you can: ERPNext counts the limit of Rs 75,000 or Rs 30,000 for each category from the beginning.

## Sales tax withheld from suppliers

This is about the 5% that a buyer keeps back from suppliers who are not active taxpayers. What it means for purchases is in the [User Guide](user-guide.md#sales-tax-you-withhold).

1. Look at the report `FBR Taxpayer Status` for your suppliers. The app goes by their `Sales Tax Status`, so everybody should have a number and a status. FBR is asked every week if the Company is in `Production` mode.
2. On the FBR tab of the Company, tick `Withhold Sales Tax from Suppliers` and save.

If you choose no accounts, the app creates two under your liabilities: `Sales Tax Withheld from Suppliers`, which you owe to FBR, and `Sales Tax on Services Withheld from Suppliers`, which you owe to a province. When you pay, book the payment against them.

Purchase Invoices that are submitted already do not change. Drafts change when they are saved. `FBR Input Tax Report` lists purchases on which the tax was not kept back.

## Tax deadlines

Tick `Remind of Tax Deadlines` on the FBR tab of the Company to get the [list of deadlines](user-guide.md#tax-deadlines) of the next three months. It grows every night.

| Setting | What it does |
| --- | --- |
| `Remind Days Before` | How many days before a date the first reminder is sent. |
| `Kind of Taxpayer`, `Last Month of the Tax Year` | Decide when advance tax and the income tax return are due. |
| `Sales Tax`, `Withheld Income Tax`, `Income Tax` | What you want to be reminded of. |
| `Sales Tax on Services of a Province` | Tick it if you file a return in a province. |

If you change these, the coming entries change with them. Entries with another date, a remark or an attachment stay as they are.

## How invoices are sent

An invoice waits in the `FBR Queue` until FBR has answered. A background job sends the invoices of each Company one after the other, new sales before older ones. FBR has 30 seconds to answer.

| What happens | What the app does |
| --- | --- |
| FBR accepts the invoice | Saves the number and QR code. The invoice leaves the queue. |
| FBR rejects the invoice | Shows the reason on the invoice. It leaves the queue and is not sent again by itself. |
| FBR cannot be reached or refuses the token | Holds back all invoices of the Company and tries one again after about 5 minutes. This goes on until it works. |
| FBR answers with an error | Tries again after 15 minutes, then after 30, 60 and 120, and then every 4 hours. After 10 attempts a person has to look at it. |
| The answer got lost | Never sends it again by itself, because FBR may have it. See the [User Guide](user-guide.md#when-fbrs-answer-got-lost). |

`Send Now` in the queue skips the wait. The number of attempts and the first wait are on `FBR E-Invoicing Setup`.

Whatever is sent and answered is kept in `FBR Logs`. Nobody can change these records. Those of accepted invoices cannot be deleted for six years (section 24 of the Sales Tax Act, rule 150S), not even with ERPNext's `Transaction Deletion Record`. Records of sandbox tests can be deleted.

## Notifications

| Who | When | How |
| --- | --- | --- |
| The person who sent the invoice | FBR did not accept it | In ERPNext, 10 per hour at most |
| The people in charge | Every morning at 8, if invoices need attention | In ERPNext and by email |
| The people in charge | At 8 in the morning, if a [tax deadline](#tax-deadlines) is near, today or over | In ERPNext and by email |
| The people in charge | FBR cannot be reached, records do not match, or a [24-hour report](user-guide.md#failures-and-the-24-hour-report) is due | In ERPNext and by email |

In ERPNext, the people in charge are all users with the role `Accounts Manager` who may see the Company. Emails go to the addresses in `Alert These Staff Members`, or to the same managers if that is blank. They need an outgoing `Email Account`.

You can switch off the first two on `FBR E-Invoicing Setup`, and the deadlines on the Company. The daily summary and the alerts in the last row only happen in `Production` mode.

**Reports to FBR and the Commissioner** are sent by a person, with one exception. If you set `Reports to FBR` to `Automatic`, connection failures are emailed to the two addresses below it without asking, and again once the connection is back.

- FBR has not published an address for these reports. Ask PRAL and the office of your Commissioner before you enter one.
- `Report Connection Failures From (Minutes)` is 30. Shorter failures are only logged. The rule itself sets no minimum, so 0 reports every one of them.

## Invoices by email

Tick `Email Invoices to Customers` on the FBR tab of the Company. From then on, a customer gets each Sales Invoice as a PDF as soon as FBR has accepted it, so it always has the FBR Invoice Number and the QR code.

- It goes to the contact of the invoice, or else to the `Email Id` of the Customer. Without an address nothing is sent.
- The PDF uses the default print format if that has FBR's QR code, otherwise `FBR Sales Invoice`.
- The text is short and standard. For your own, choose an `Email Template`. It can use every field of the invoice, such as `{{ custom_fbr_invoice_number }}`.
- The email is in the history of the invoice.

Sales at a till and invoices in `Sandbox Testing` are never emailed. You need an outgoing `Email Account`. The dashboard says so if there is none.

## Active taxpayers and filers

The app asks FBR whether customers and suppliers are registered and active for sales tax:

- every night, for up to 500 customers and 500 suppliers whose status is unknown or older than a week
- when somebody saves a customer or supplier with a new NTN, CNIC or STN

This starts once a Company is in `Production` mode. To stop it, untick `Check Customers and Suppliers with FBR` on `FBR E-Invoicing Setup`. The button `Check Taxpayer Status` works in any case, if a Company has a token.

The app uses `Get_Reg_Type` and `statl` of FBR's interface for digital invoicing. FBR gets nothing but the number and the date.

FBR has no interface for the income tax list of filers. So the app concludes `Filer Status (Income Tax)` from the answers about sales tax. [What that proves](user-guide.md#active-taxpayers-and-filers) is in the user guide. The app never adds or removes further tax by itself. `Non-Filer`, which only a person can enter, raises the [withholding tax](#withholding-tax).

## Permissions

The app uses ERPNext's own roles. You can change them in the `Role Permissions Manager`.

| Role | What it can do |
| --- | --- |
| `Accounts User` | Open the dashboard and the reports, compare with FBR's lists, enter goods declarations, prepare the sales tax return and its statements, send FBR's test cases, read closings and the queue, record failures and send their report, mark tax deadlines as done. |
| `Accounts Manager` | All of that. Also submit the sales tax return and its statements, create closings, manage outlets and the queue, read `FBR Logs`, add an `FBR Provision`, and create missing tax accounts and templates. |
| `Auditor` | Read the sales tax return and its statements, goods declarations, stock transfer notes, the withholding statement with its deposits and certificates, and the tax deadlines. |
| `Stock User`, `Stock Manager` | Write stock transfer notes and acknowledge what has arrived. |
| `Purchase User` | Write drafts of goods declarations. Somebody from accounts submits them. |
| `Sales Manager` | Manage the queue. |
| `System Manager` | Everything, including the settings, licensed integrators, sale types, HS Codes and `Fetch from FBR`. |

Some actions follow the rights on ERPNext's own documents:

| Action | Needs |
| --- | --- |
| Post an invoice to FBR | the right to submit it |
| Record a number from IRIS | the right to submit it |
| Record a correction made in IRIS | the right to cancel it |
| Send an invoice [by WhatsApp](user-guide.md#sending-an-invoice-by-whatsapp) | the right to email it |
| Change the settings, test the connection | the right to edit the Company |
| Get the file of the signing certificate, or the picture of the signature | the right to edit the Company |

The dashboard and the reports only show invoices that the user may see in ERPNext's lists. An `FBR Comparison` looks at all invoices of the Company, because it would otherwise report invoices as missing that are only hidden.

Only people with the role `Accounts User`, `Accounts Manager` or `System Manager` see `Pak Compliance` on the apps screen, and in it only what their roles allow. To hide the app from one of them, untick the module `FBR E-Invoicing` under `Allow Modules` on their User, or in their `Module Profile`.

After login, Frappe opens the apps screen if there is more than one app. To start in `ERPNext` or `Pak Compliance` instead, choose it as `Default App`: in `System Settings` for everybody, or on the User for one person.

## Printing

ERPNext's own print formats show neither FBR's logo nor the QR code. Those of this app have everything rule 150R(13) asks for. The [User Guide](user-guide.md#printing) lists them.

To use them, open `FBR E-Invoicing Setup` and click `Choose Print Formats`. It shows what each document is printed with now, and which `POS Profile` has a receipt without FBR's QR code. Untick what you want to keep and click `Use Selected`. For receipts on A4 paper, choose `FBR POS Invoice` in the POS Profile yourself.

The setup steps on the FBR Dashboard show whether FBR's data is missing on invoices or receipts.

### The top of every print

| On the print | Where to enter it |
| --- | --- |
| Logo | `Company Logo`: click the picture in the sidebar of the Company's form |
| Address | the Address of the Company, or the one chosen on the invoice |
| Phone | `Phone No` on the Company, and `Phone` on its Address if that is another number, for example a mobile |
| NTN | `Tax ID` on the Company |
| STRN | `Sales Tax Registration No (STRN)` on the FBR tab of the Company, under `Printing` |

What you leave blank is not printed. An invoice that FBR has accepted always shows the name, address and NTN that were sent to FBR.

The email address and website of the Company are printed as well. The print formats do not use ERPNext's `Letter Head`.

### Color, signature and payment

These are on the FBR tab of the Company, under `Printing`. All of them are optional.

| Setting | What it does |
| --- | --- |
| `Print Color` | The color of headings and tables. The text on it turns black or white, so that it stays readable. A color that is too light for text on white paper is only used for areas. |
| `Signature and Stamp` | A picture of both, printed above the line `For <Company>`. Attach it as a private file. It is never on a draft or a cancelled document. |
| `Payment Details` | How customers pay you: bank, account title and IBAN, or a Raast ID. On invoices, quotations and orders. |
| `Print Balance of the Customer` | What the customer owes altogether on the day of printing. On Sales Invoices and payment receipts. |

Everybody who may print a document gets the signature on it, also as a PDF. So leave the picture out if you want to sign by hand.

### The two QR codes

| QR code | What it holds |
| --- | --- |
| At the top, 30 x 30 mm | The details of the document as plain text, for filing or entering it. It is no proof that FBR has the invoice. |
| At the bottom, 1 x 1 inch | The FBR Invoice Number, as FBR requires it. It is only there once FBR has accepted the invoice. |

### Your own print formats

This prints FBR's QR code in the size of 1 x 1 inch:

```jinja
{{ fbr_qr_code(doc.custom_fbr_invoice_number) }}
```

To change one of the app's formats, duplicate it and edit the copy, because an update replaces the original. On version 17, the copy can print several copies at once: enter `Original` and `Duplicate` under `Copies`, and each page says which one it is.

### Other details

**`Software Registration No`** is the number FBR gave your invoicing software. It is printed at the bottom of everything. An outlet can have its own.

**The income tax note** reminds business customers to withhold tax under section 153. It names no rate, because the rate depends on the seller and changes every July. To print one, enter your own `Income Tax Note`. The rates are under [Withholding tax](#withholding-tax).

## Digital signatures

Rule 150R(4)(b) asks for signed invoices. FBR has published no format and its API has no field for a signature, so this app has its own: it signs the FBR Invoice Number together with exactly what was sent (SHA-256, with an RSA or EC key).

1. Get a certificate from an accredited provider. One you made yourself proves little.
2. On the FBR tab of the Company, attach the `.p12` or `.pfx` file as a **private** file and enter its password.

From then on, each invoice is signed as soon as FBR has accepted it. The signature is printed, and kept in `FBR Logs`, where `Verify Signature` checks it.

If signing fails, for example because the certificate has expired, the invoice is still valid. The reason is in the `Error Log`. The dashboard warns 30 days before the certificate expires.

## Encrypted records

Rule 150R(4)(d) asks for invoices to be stored encrypted. `FBR Logs` keeps what was sent to FBR and what it answered in encrypted form. The records are readable on the form of the log, but not in lists, exports or copies of the database.

They are encrypted with the `encryption_key` in `sites/<site-name>/site_config.json`. **Without this key nobody can read them again.**

- Keep a copy of the key in a safe place for as long as the records, which is six years.
- If you [move or restore](#copies-and-backups) a site, copy the key as well. The database backup does not contain it.
- Do not store the key next to an unencrypted backup.

This covers the records in `FBR Logs`. ERPNext still needs to read invoices, customers and error messages, so they are stored as usual. To protect them too, use an encrypted disk or MariaDB's data-at-rest encryption.

Records from before the encryption was introduced are encrypted by `migrate`. Backups made earlier still contain them in plain text.

## Copies and backups

The app remembers which site reports real invoices. If you restore its backup on another site, that copy sends nothing to FBR, although it has the token and the queue of the original. The dashboard and `FBR E-Invoicing Setup` say so.

**A copy for tests:** change the `Mode` of each Company to `Sandbox Testing`. Then you can send to FBR's test system.

**A copy that replaces the original**, for example on a new server: open `FBR E-Invoicing Setup` and click `Database Was Restored`. From then on, this site reports the invoices. Turn the other one off before.

**A backup restored on the same site:** click `Database Was Restored` in the menu of the same page, before you send anything. The invoices that were waiting when the backup was made may have reached FBR since. The app then no longer sends them by itself, and the dashboard lists them under `Look Up in IRIS`. Sales made after the backup are missing in ERPNext. Find them with an [FBR Comparison](user-guide.md#comparing-with-fbrs-list).

If the name of the site changes, it counts as a copy as well.

## Outlets, signboard and camera

Create an `FBR Outlet` for each shop or counter. Its `To Do` shows what is missing there.

Choose the `POS Profile` that is used there. Its invoices then get the `Province` and the `Software Registration No` of the outlet. If you leave these blank, they get those of the Company. `Show Invoices` opens the report about them.

**Terminals:** a [licensed integrator](#licensed-integrator) records each machine of a Tier 1 retailer. List them here with their host name, serial number, MAC address and operating system. They are printed on the `Software Declaration` of the Company.

**Signboard:** every outlet has to display FBR's logo, the text "Integrated with FBR" and the software registration number (rule 150R(11)). Print it with the `FBR Signboard` format. The logo in the app is small. Ask FBR for a larger file if the sign gets big.

**Camera:** FBR may require sales at an outlet to be filmed, and the recordings to be kept for at least a month (rule 150R(8)). Tick `FBR Requires a Camera Here` only if it does. The app does not connect to the camera. It keeps track of whether the camera is there, how long recordings are kept, and when somebody last checked.

## Background jobs

| Job | When |
| --- | --- |
| Send waiting invoices | every 5 minutes, and right after an invoice is posted |
| Follow up on failures and their reports | every 15 minutes |
| Daily summary, reminders of tax deadlines | 8:00 |
| Closings of the days, weeks and months that ended | every night. If one fails, the dashboard says so. |
| Tax deadlines of the next three months | every night |
| Ask FBR about [customers and suppliers](#active-taxpayers-and-filers) | every night |
| Update HS Codes, units and sale types from FBR | every week |
| Withholding rates for a new tax year | every month |

They need the scheduler and at least one worker for each of the queues `short` and `long`. `bench doctor` shows whether both are running. If the scheduler is off, or no worker takes the invoices that are due, the FBR Dashboard says so.

## Connecting other apps

When FBR has accepted a Sales Invoice or POS Invoice in `Production` mode, the document event `on_fbr_accepted` runs in the background. The FBR Invoice Number is saved by then.

**Without code:** create a `Notification` for `Sales Invoice` with `Send Alert On` = `Method` and `Trigger Method` = `on_fbr_accepted`, for example to send an SMS.

**In your own app**, add this to `hooks.py`:

```python
doc_events = {
    "Sales Invoice": {"on_fbr_accepted": "my_app.invoices.tell_the_warehouse"},
}
```

The function gets the invoice as `doc` and the name of the event as `method`. An error in it is written to the `Error Log` and does not affect the invoice.

**For a [licensed integrator](#licensed-integrator) with a format of its own**, two functions can translate. Enter them under the name of its `FBR Integrator`:

```python
fbr_integrator_formats = {
    "Name of the Integrator": {
        "request": "my_app.fbr.make_request",
        "answer": "my_app.fbr.read_answer",
    },
}
```

The first one gets the invoice in FBR's format and returns what the integrator wants. The second one gets the answer of the integrator and returns the one of FBR in it. You can leave out either of them. The app keeps both answers in `FBR Logs`.

**If you call functions of the app from outside**, use `POST` for all that change something, such as `fbr_e_invoicing.api.fbr_queue.post_invoice_to_fbr`. `GET` is refused.

## Troubleshooting

| Problem | What to check |
| --- | --- |
| `Test Connection` or `Fetch from FBR` fails | Is there a token for the selected `Mode`? Has PRAL whitelisted the public IP address of this server? Tell PRAL before the address changes. If you have another [licensed integrator](#licensed-integrator), ask it instead, and see whether its record has an `Address for Lookups`. |
| Invoices stay in the queue | Read `What Happened` in the `FBR Queue`. If it is empty, run `bench doctor`: the scheduler or the workers may be off. On a [copy of a site](#copies-and-backups), nothing is sent. |
| An `HS Code` cannot be found | Click `Fetch from FBR` on `FBR E-Invoicing Setup`. |
| A `Sale Type` cannot be found | It may be `Disabled` in `FBR Sale Type`, like all those that [FBR has no test case for](sale-types.md#all-sale-types). Take off the tick. |
| `Run the Tests` sends nothing | The tests wait for a worker of the queue `long`. Run `bench doctor`. |
| Tax is missing, doubled or at an old rate | Run `FBR Data Check` with the type `Tax Templates`. |
| `FBR Logs` says that a record cannot be decrypted | The `encryption_key` in `site_config.json` is not the one it was stored with. Bring back the old one. |
| New fields or buttons are missing after an update | Run `bench --site <site-name> migrate` and `bench restart`. |
| `migrate` or the installation stops with `Row size too large` | A table of MariaDB has room for a limited number of fields, and other apps have filled it. `bench --site <site-name> trim-tables --dry-run` lists columns whose fields were deleted long ago. Without `--dry-run`, it makes a backup and removes them. Then run `migrate` again. |
| Emails do not arrive | Is there an outgoing `Email Account`? The `Email Queue` shows what went wrong. |

Technical errors are in the `Error Log`. Their titles begin with `FBR`. If a connection failed, its details are in the `FBR Logs` of the invoice, as `connectionError` in `Response Data`.

## Removing the app

```bash
bench --site <site-name> uninstall-app fbr_e_invoicing
```

This makes a backup, then removes the app with its fields, reports and records. Your invoices, tax accounts and tax templates stay. From then on, ERPNext charges sales tax on the value of all goods, also of the 3rd Schedule.

The records of accepted invoices have to be kept for six years, and after this they are only in the backup. Keep it, and the [encryption key](#encrypted-records) with it.
