# Pak Compliance

FBR digital invoicing for ERPNext. The app reports Sales Invoices and POS Invoices to Pakistan's Federal Board of Revenue (FBR), and prints them with the FBR invoice number and QR code, on A4 or on the 80 mm paper of a till.

The app is called `Pak Compliance` on the desk, and has its own place there next to ERPNext. Its technical name, used for installing, is `fbr_e_invoicing`.

![The FBR Dashboard with made-up sample data: how many invoices need attention, which ones FBR does not have and why, what is open for last month's tax return, and the invoices of the last 31 days](docs/images/fbr-dashboard.png)

## What It Does

**Reporting invoices**
- sends Sales Invoices and POS Invoices to FBR's Digital Invoicing API, by hand or on submit, directly or through a licensed integrator
- checks each invoice before it is sent, and explains FBR's error codes in plain words
- keeps invoices in a queue while FBR cannot be reached, and never sends one twice by itself
- shows on the FBR Dashboard which invoices FBR does not have, and why
- corrects rejected invoices from the item and sends them again
- emails accepted invoices to customers as a PDF, if you want that, or opens WhatsApp with a link to the invoice

**Special cases**
- advance receipt invoices for payments received before the supply
- returns and debit notes
- invoices that were cancelled or edited in FBR's portal, with FBR's monthly limit
- stock transfer notes for goods between your own premises, which need no invoice but a paper for the road

**Sale types and the law**
- explains each of [FBR's sale types](docs/sale-types.md): what it is for, who buys, which rate and SRO, what to fill in, and the law behind it
- finds the sale type, SRO and serial number of an item by its HS Code, in a library of some 480 provisions of the Sales Tax Act, the Federal Excise Act, the ordinance for services in Islamabad and the SROs
- points out items with an SRO that has ended, and what FBR would refuse for a sale type
- sends FBR's test cases for you: those of SN001 to SN028 that FBR wants from your kind of business
- names the type of each purchase in FBR's words, for Annex-A

**Taxes**
- creates the tax accounts and tax templates that Pakistani companies need
- taxes goods at their own rate, 3rd Schedule goods on their retail price, and services by the province of the buyer
- has a check for missing HS Codes, provinces and rates

**Withholding tax**
- withholds income tax from suppliers at the rate for their type and filer status
- reports what the quarterly statement needs, keeps the deposits, and prints the certificates
- keeps back the sales tax on goods from suppliers who are not active taxpayers, with the certificate for them
- books the tax that customers withhold from you

**Printing**
- invoices and receipts with everything rule 150R(13) asks for, on A4 or 80 mm paper
- quotations, sales orders, delivery challans, purchase orders and payment receipts in the same design
- debit notes for goods you send back, and credit notes with the original and the revised amounts
- your logo, color, signature and bank details on all of them

**The monthly sales tax return**
- shows on the dashboard what is still open before you file
- calculates the return in the rows of form STR-7, and drafts the Journal Entry for it
- prepares its annexes, from purchases and sales to excise duty, petroleum levies, arrears and production
- works out what your inputs were used for: what exempt sales cost you, what is carried forward, and what FBR refunds
- works out the minimum production of steel makers and ship breakers
- keeps the goods declarations of imports and exports, and books what was paid at the customs
- reports the sales tax by item, and the input tax with what could keep FBR from accepting it
- compares sales and purchases with the list from FBR's portal
- asks FBR every week by CNIC, NTN and STN whether customers and suppliers are active for sales tax, and concludes who is a filer

**Tax deadlines**
- lists when sales tax, withheld income tax, advance tax and the returns are due, in a list, a calendar and on the dashboard
- reminds the people in charge in time, and every week when something is late

**Records FBR asks for**
- daily, weekly and monthly closings of all sales
- a log of failures with the 24-hour report to FBR
- encrypted storage of what was sent, digital signatures, and a list of outlets with their signboard
- a copy of your site, made for a test, never reports to FBR

## Compatibility

| | Version |
| --- | --- |
| Frappe and ERPNext | 16.0.0 or newer, including 17 |
| Python | 3.14 or newer, as version 16 itself needs |

The tests pass on 16.0.0, 16.64 and the development version of 17. On version 16, use the newest release:
- Before 16.33, ERPNext cannot calculate the tax on the retail price of 3rd Schedule goods. You would have to [enter it by hand](docs/administration.md#tax-on-the-retail-price).
- ERPNext 16.0.0 refuses a credit note for an invoice with allocated payments until you clear its Advance Payments table.
- ERPNext 16.0.0 refuses some invoices in a foreign currency (`Item Wise Tax Details do not match with Taxes and Charges`), because it takes its own rounding for a mistake.
- ERPNext 16.0.0 counts the limits of Rs 75,000 and Rs 30,000 for [withholding tax](docs/user-guide.md#tax-you-withhold) over all years, not for each financial year.

## Installation

```bash
bench get-app --branch develop https://github.com/UmaishSolutions/us-e-invoicing.git
bench --site <site-name> install-app fbr_e_invoicing
```

This adds the workspace, the provinces, FBR's sale types and the library of the law. Companies in Pakistan also get their tax accounts and templates. HS Codes and units come from FBR and need a token first, see step 6 below.

## Setting It Up

You need a token, and get it through a licensed integrator. In IRIS under Digital Invoicing, choose PRAL, FBR's own IT company, or another one on [FBR's list](https://fbr.gov.pk/list-of-license-interprator/173967/173971).

- **PRAL:** give it the public IP address of your server. FBR only answers addresses that PRAL has whitelisted.
- **Another integrator:** it gives you the addresses of its own interface and a key. [Enter them first](docs/administration.md#licensed-integrator), then follow the steps below with this key as your token.

Since December 2026, PRAL gives tokens [only to integrators](docs/administration.md#licensed-integrator). If you have one of your own, ask PRAL whether it stays valid.

The FBR Dashboard and the workspace show the steps and tick off what is done.

**Test first**

1. On the `Company`, enter the `Tax ID` (NTN or CNIC), the `Province` and an address.
2. On its FBR tab, tick `Enable FBR Digital Invoicing`. Leave `Mode` on `Sandbox Testing`.
3. Enter the `Sandbox Token`, save, and click `Test Connection`.
4. Choose `Sales Taxes on Invoices`: `From the Item Tax Templates` if you sell goods, `By Province of the Customer` if you sell services.
5. Choose `Sales Invoice Posting`: `Manual`, or `Automatic` to send invoices when they are submitted. POS Invoices are always sent on submit.
6. Open `FBR E-Invoicing Setup` and click `Fetch from FBR` to get HS Codes and units.
7. Open the report `FBR Data Check`. It lists the items and customers that still lack something, and can fill in many at once. If you do not know the sale type of an item, use [`FBR > Find Sale Type`](docs/sale-types.md#finding-the-right-sale-type) on it.
8. Go back to `FBR E-Invoicing Setup`, click `Choose Print Formats` and then `Use Selected`. Invoices and receipts need FBR's logo and QR code. [More about printing](docs/administration.md#printing).
9. On the FBR tab of the Company, choose what it does under `Business Activities and Sectors`, as in IRIS. FBR decides by it which test cases it wants before there is a token for production.
10. Open the FBR Dashboard and click `Run the Tests`. The app sends these [test cases](docs/sale-types.md#sending-fbrs-test-cases) with PRAL's own examples. When all are accepted, `FBR > Software Declaration` on the Company prints them as evidence.
11. Submit an invoice of your own and use `FBR > Post to FBR`.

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
- [Sale types, schedules and SROs](docs/sale-types.md): what each sale type is for, the law behind it, how to find the right one, purchase types and FBR's test cases
- [Administration](docs/administration.md): taxes, sending, permissions, signatures, encryption and troubleshooting

## Not Covered

- **Cancelling or editing invoices at FBR.** This is only possible in FBR's portal. The app records what was done there.
- **Filing the sales tax return and the withholding statement.** The app prepares them. You file them on FBR's portal.
- **The sales tax returns of the provinces.** `FBR Sales Tax Report` has the figures for them. The return in the app is the one to FBR.
- **The invoice systems of the provinces**, such as the eIMS of the Punjab Revenue Authority. The app reports to FBR only.
- **Laws that change after a release.** The library of the law is renewed with each release. Until then, `FBR > Rate and SRO` shows what FBR accepts.
- **Two rows of the sales tax return**: gas for CNG stations and electricity for retailers. FBR works them out by fixed values. Enter them as adjustments.
- **Customs clearance itself.** The app takes over what the goods declaration says. It has no connection to WeBOC or Pakistan Single Window.
- **Sales tax on toll manufacturing that you withhold.** Enter it as a deduction of your own in the taxes table.
- **Withholding tax on salaries, imports and payments abroad.** The rates of other sections can be entered in categories of your own.
- **Downloading FBR's list of invoices.** FBR has no interface for it. Download the file from the portal and attach it to an `FBR Comparison`.
- **Alerts sent directly into FBR's system**, rule 150R(6). FBR has published no interface for them, so they go by email or through PRAL's portal.
- **Noticing that the server itself is off.** Create an `FBR Incident` yourself.
- **Sending the reason for a note and detailed FED particulars.** They are printed, but FBR's API has no fields for them.
- **Installing cameras and signboards.** The app only keeps track of them.

## Rules This App Follows

- [Technical Documentation for DI API v1.12](https://download1.fbr.gov.pk/Docs/20257301172130815TechnicalDocumentationforDIAPIV1.12.pdf), 24 July 2025
- [Sales Tax Act 1990](https://download1.fbr.gov.pk/Docs/20267171373418951SalesTaxAct1990updatedupto30.06.2026.pdf), mainly sections 2(14), 3, 4, 7, 8, 8B, 13, 23, 24, 33 and 73 and the Third to Thirteenth Schedules, updated to 30 June 2026
- [SRO 297(I)/2023](https://download1.fbr.gov.pk/SROs/2023382232741774SRO-297-OF-2023.pdf), on goods at 25%, as amended by [SRO 370(I)/2024](https://download1.fbr.gov.pk/SROs/202438103312693AMENDMENTINSRO297OF2023,DATED08.03.2023.pdf) and [SRO 1525(I)/2026](https://download1.fbr.gov.pk/SROs/20269141794445366SRO1525.pdf)
- [SRO 648(I)/2013](https://download1.fbr.gov.pk/SROs/201371011740235962013sro648.pdf), on who pays no further tax, as amended up to [SRO 1223(I)/2021](https://download1.fbr.gov.pk/SROs/20219172293046818SRONOS.1222AND1223OF2021BOTHDATED17.09.2021.pdf)
- [SRO 581(I)/2024](https://download1.fbr.gov.pk/SROs/2024418154715534SRO581-2024.pdf) on CNG, [SRO 923(I)/2024](https://download1.fbr.gov.pk/SROs/2024630156628921RESCINDINGSROSRO923OF2024.pdf) on petroleum products, [SRO 1643(I)/2024](https://download1.fbr.gov.pk/SROs/2024102313104349551SRO1643-2024.pdf) on tractors, and [SRO 1087(I)/2019](https://download1.fbr.gov.pk/SROs/2019919159432475SRO1087of2019.pdf) on ginned cotton
- The minimum values of cement ([SRO 1126(I)/2025](https://download1.fbr.gov.pk/SROs/20256271961222242SRO1126OF2025.pdf)), tea ([SRO 1735(I)/2024](https://download1.fbr.gov.pk/SROs/202411112114837532SRO1735OF2024DATED01.11.2024.pdf)), sugar ([SRO 577(I)/2025](https://download1.fbr.gov.pk/SROs/2025481245311474SRO577of2025.pdf)), and ghee and cooking oil ([SRO 1632(I)/2026](https://download1.fbr.gov.pk/SROs/202691817955986SRO1632.pdf))
- [Islamabad Capital Territory (Tax on Services) Ordinance 2001](https://download1.fbr.gov.pk/Docs/20237212173819448ICTOConsolidated2024.pdf), with the changes of the Finance Act 2025
- [Sales Tax Rules 2006](https://download1.fbr.gov.pk/Docs/202691810951482SalesTaxRules.pdf), Chapters II, III, XIV and XIV-D
- [SRO 1666(I)/2026](https://download1.fbr.gov.pk/SROs/202693089244653SRO1666dated29-09-2026.pdf), 29 September 2026
- [SRO 2063(I)/2026](https://download1.fbr.gov.pk/SROs/202611512115850979SRO2063dated5-11-2026.pdf), 5 November 2026, on advance receipt invoices
- [SRO 2271(I)/2026](https://download1.fbr.gov.pk/SROs/2026112315111835527SRO2271.pdf), 23 November 2026, on the new form of the sales tax return with its Annex-A and Annex-C
- SRO 1190(I)/2019, on the limit of input tax, as amended by [SRO 1290(I)/2019](https://download1.fbr.gov.pk/SROs/2019103018102116645SRO1290OF2019DATED30.10.2019.pdf)
- SRO 757(I)/2016, SRO 918(I)/2019, SRO 55(I)/2025, SRO 578(I)/2025 and [SRO 800(I)/2026](https://download1.fbr.gov.pk/SROs/202655175523651SRO800.pdf), on the other annexes. Their forms are at the end of the Sales Tax Rules above.
- [SRO 2402(I)/2025](https://download1.fbr.gov.pk/SROs/2025121012123012420SRO2402-10.12.2025.pdf), 10 December 2025, on the minimum values of steel, and [SRO 1245(I)/2026](https://download1.fbr.gov.pk/SROs/202673118749830SRO1245OF2026.pdf), 31 July 2026, on the electricity of steel makers, as amended by [SRO 1664(I)/2026](https://download1.fbr.gov.pk/SROs/2026929169105473SRO1664.pdf) and [SRO 1788(I)/2026](https://download1.fbr.gov.pk/SROs/2026101316103836291SRO1788.pdf)
- [Federal Excise Act 2005](https://download1.fbr.gov.pk/Docs/20267171373633512FEDAct2005updatedupto30-06-2026.pdf), sections 3, 5, 6, 7 and 16 and its Schedules, updated to 30 June 2026
- SRO 1006(I)/2021, on the POS service fee of integrated retailers
- [STGO 01 of 2026](https://download1.fbr.gov.pk/Docs/2026331133557466STGO01of2026.pdf), 30 March 2026, on cancelling and editing
- [STGO 25 of 2026](https://download1.fbr.gov.pk/Docs/20269281593856844STGO25of2026.pdf), 28 September 2026, on goods between premises of the same taxpayer
- [STGO 31 of 2026](https://download1.fbr.gov.pk/Docs/20261029161041583STGO31Of2026.pdf), 29 October 2026, on the tax that steel makers pay for electricity they generate
- [STGO 46 of 2026](https://download1.fbr.gov.pk/Docs/202612219124226709STGO46IRPolicy.pdf), 18 December 2026, on licensed integrators
- [Checking the Active Taxpayer status by SMS](https://www.fbr.gov.pk/categ/check-active-taxpayer-status/51147/30859/71169)
- [Income Tax Ordinance 2001](https://download1.fbr.gov.pk/Docs/2026724177725705IncomeTaxOrdinanace2001.pdf), sections 118, 147, 153, 155, 164, 165, 233, 236G and 236H, updated to 30 June 2026
- [Income Tax Rules 2002](https://download1.fbr.gov.pk/Docs/20173171231746811IncomeTaxRules2002Amendedupto10.02.2017.pdf), rules 42 and 43. This is the newest edition we found on FBR's website, updated to 10 February 2017.
- [Withholding tax rate card for tax year 2027](https://download1.fbr.gov.pk/Docs/202681113864992WithholdingTaxRatesCard2027.pdf)
- PRAL's Digital Invoicing User Manual v1.6, April 2026, and its examples of the test cases for the sandbox

The app helps you follow these rules. It does not replace a tax adviser.

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) explains how to set up a test site, where things are, and how a release is made. Report problems in the [issue tracker](https://github.com/UmaishSolutions/us-e-invoicing/issues), and security problems [in private](SECURITY.md). Leave out tokens, tax numbers and customer names.

## License

MIT, see [license.txt](license.txt).
