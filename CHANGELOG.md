# Changelog

## 1.20.0 (December 2026)

The app now knows what each of FBR's sale types is for, and the law behind it. It finds the right one for an item by its HS Code, names the kind of each purchase, and sends FBR's test cases for you. [All about sale types, schedules and SROs](docs/sale-types.md)

### After upgrading

1. **Check your items.** Open `FBR Data Check` with the type `Sale Types`. It lists the items that the law names under another sale type than yours, and those with an SRO that has ended, such as serial 73 of the Eighth Schedule for hybrid vehicles, which applied until 30 June 2026. The app does not change them. Read the conditions before you do: the same goods can be in two places of the law.
2. **Annex-C, I and L** now have the sale types in FBR's own words, for example `Goods at standard rate (default)` without the buyer. If you use formulas or macros on the exported files that look for the old names, change them.
3. **If you still test with FBR's sandbox**, open the FBR tab of the Company and choose what it does under `Business Activities and Sectors`. The dashboard then shows the test cases that FBR wants from you, and `Run the Tests` sends them. What the sandbox has accepted before still counts.
4. **Cotton ginners.** FBR takes invoices with this sale type only for registered buyers (error 0100). The app now stops the others before they are submitted.

### New

- `FBR > Find Sale Type` on the Item searches the law for its HS Code and its name, and fills in the sale type, the SRO, the serial number and the rate. [How it works](docs/sale-types.md#finding-the-right-sale-type)
- `FBR Provision`: a library of what the law says about certain goods, services and cases, with rates, conditions, HS Codes and links to the text. It has the schedules of the Sales Tax Act and the Federal Excise Act, the ordinance for services in Islamabad, SRO 297(I)/2023, SRO 648(I)/2013 and others. You can add your own. An `HS Code` also shows what the law says about it.
- Each `FBR Sale Type` now says what it is for, who buys, which rate it has, what to fill in, which law it follows, and whether the buyer can claim the tax. You see it below the field on the Item.
- `FBR Scenario Test`: FBR's test cases SN001 to SN028 with PRAL's own examples. `Run the Tests` on the dashboard sends those that your business needs. You need no items, customers or invoices for it, and nothing goes into your books. [How it works](docs/sale-types.md#sending-fbrs-test-cases)
- `Purchase Type`, `SRO / Schedule No` and `SRO Item Serial No` in the rows of a Purchase Invoice, for Annex-A. You rarely need them, because the app sees the kind of purchase by the item and the tax. [How it decides](docs/sale-types.md#purchase-types)
- `FBR Data Check` has the type `Sale Types`. It also finds a sale type for items that have none yet, if the law names their HS Code. `Fill In for Selected` can also fill in the `FBR Rate`.
- `Fetch from FBR` and the weekly update add the sale types that FBR has besides these 28, such as `SIM` or `DTRE goods`. They are `Disabled` until you need them.

### Changed

- `Check FBR Data` knows more of what FBR wants with each sale type: the SRO for all types that need one, SROs that have ended, the limit of 5% for the electricity of retailers, steel under `Toll Manufacturing`, and potassium chlorate in KG. [The whole list](docs/sale-types.md#what-the-app-checks)
- The hint about missing further tax now also comes for goods at a reduced rate and for those of SRO 297(I)/2023. It no longer comes for goods without further tax under SRO 648(I)/2013.
- The `Software Declaration` names your business activities and says how many of the test cases that FBR wants are accepted.
- The setup on the dashboard has the steps `Business Activity` and `Test Cases` instead of `Test Invoice`.

### Fixed

- Annex-A had no `Purchase Type` for goods that you only buy, and one that was wrong if the tax on the invoice did not fit the sale type of the item.
- Annex-A showed a tax per unit, such as Rs 60 per kg, as a percentage.
- If FBR's sandbox has no test case for a sale type, the message now names it.

## 1.19.0 (December 2026)

The app now prepares all annexes of the monthly sales tax return. Two new statements work out what FBR wants to know about your goods: what your inputs were used for, and what steel makers and ship breakers must have produced at least.

### After upgrading

1. **Drafts of the sales tax return.** You had to enter rows 1a, 7, 19, 20, 23, 23c, 27, 31, 33, 34, 34a and 34b as adjustments. The app now calculates them, as far as it knows what they are made of, and still adds your adjustments. If a draft has an adjustment for the same amount, take it off. `To Check` names these rows.
2. **Levies.** Do you charge the petroleum levy, the climate support levy or the NEV adoption levy? Until now, an account for them with the type `Tax` counted as sales tax: FBR got the levy as sales tax, and the return had it in row 9. The app now knows these accounts by their name. If yours are called something else, choose the levy as their `FBR Tax Type`. If a draft of the return has an adjustment that takes a levy off row 9, remove it. Also check what FBR has got so far. [More about levies](docs/administration.md#levies)
3. **Steel makers and ship breakers.** Until now, the return asked you to move your sales tax from row 9 to row 19 or 20. That was wrong. The tax on your supplies stays in row 9. Rows 19 and 20 only have the tax on what you should have produced, but have not supplied. If you have filed a return that way, ask your tax adviser. If a draft has these adjustments, remove them, and create an `FBR Steel Statement`. [How it works](docs/user-guide.md#the-steel-statement)
4. **Exempt sales, commercial imports and refunds.** If you have any of them, the return now asks for an `FBR Stock Statement`. The first one estimates what was there at the start of the month. Compare it with the last Annex-F or Annex-H that you have filed. [How it works](docs/user-guide.md#the-stock-statement)

### New

- `FBR Return Annexes`: Annex-E and E1 (excise duty), F (carried forward), G (arrears), H (use of inputs), K (steel and ship breaking), L (petroleum levies) and P (services by province). [What each of them lists](docs/user-guide.md#the-annexes)
- `FBR Stock Statement`: what was bought in a month, what it was used for, and what is left, with the input tax on it. It is filled in from your purchases, imports and stock. The return takes rows 7 and 27 from it, and tells you how much FBR will refund at most.
- `FBR Steel Statement`: the minimum production by the electricity you have used or by the weight of the ships, the minimum values of your supplies, and the tax on the power you generate yourself, which is due on the 5th of the next month. The return takes rows 19, 20, 1a and 23c from it.
- `Arrears` on the return: what you owe for earlier months, with default surcharge and penalties, for sales tax and excise duty
- `Federal Excise Duty on Inputs` on the return: the duty that was paid on what your excisable goods are made of. It lowers what you pay, or becomes your drawback if you export.
- `FBR Tax Type` on the Account has a choice for each of the three levies. The return has them in rows 34, 34a and 34b, and `FBR Sales Tax Report` in columns of their own.

### Changed

- Row 27 of the return never has more than the credit that is left. `To Check` tells you if it would.

### Fixed

- If you cancelled and amended a return that was filed, the new one still had the date of filing, the date of payment and the CPR number of the old one. If it was revised more than once, the last payment was missing in row 36.
- Row 33 was below zero if more excise duty was given back than charged in a month.
- If you create a return for a month that has one, the message now has a link to it and says how to revise it.

## 1.18.0 (December 2026)

FBR has two new rules, about who passes on your invoices and about goods on the road between your own premises. The app now follows both. It also keeps the customs papers of your imports and exports, and prepares the annexes of the monthly sales tax return.

### After upgrading

1. **Licensed integrators.** Since 18 December 2026, PRAL gives tokens only to licensed integrators (Sales Tax General Order 46 of 2026). In the app nothing changes until you change it: your invoices go to FBR with your token as before. If you have chosen another integrator than PRAL in IRIS, enter it as an `FBR Integrator`. If you have chosen PRAL, ask it whether your token stays valid. [What to do for each](docs/administration.md#licensed-integrator)
2. **`API Endpoint` on the Company.** If you had entered an address there, you now find it as an `FBR Integrator`, and your invoices go to the same place as before. Check this record: `Validate with FBR` only works if it has an address under `Check Only`.
3. **Imports.** Until now, you entered the sales tax that you paid at the customs as an adjustment in row 3 of the return. Enter an `FBR Goods Declaration` instead, but not both. [How it works](docs/user-guide.md#goods-declarations)
4. **Goods between your own premises** need a Stock Transfer Note on the road since September 2026 (Sales Tax General Order 25 of 2026). The app sees by the addresses of the warehouses when goods leave the premises, so enter them on each `Warehouse` or on the group it is in. [How it works](docs/user-guide.md#goods-between-your-own-premises)
5. **Tax deadlines.** If the app reminds you of the sales tax, it now does so for the 10th of the month as well. By then, the sales and the debit and credit notes of the month before have to be submitted (rule 18(3) of the Sales Tax Rules).
6. **POS service fee.** If your tills collect FBR's fee of Rs 1, the app knows the account of the fee by its name: `POS` or `FBR` and then `Fee`. If yours is called something else, choose `POS Service Fee` as its `FBR Tax Type`. [More about the fee](docs/administration.md#pos-service-fee)
7. **Programs of your own** that call functions of the app to send or record something have to use `POST`. `GET` is refused now.

### New

- `FBR Integrator`: invoices, checks and lookups go to the addresses of your licensed integrator, with its key, and the app finds FBR's answer in the one of the integrator. The dashboard reminds you before its licence ends, and messages about failures say whom to call.
- `FBR > Software Declaration` on the Company, which an integrator wants from its customers: the software you use, your signature that no sales are kept from FBR, and the test cases that FBR's sandbox has accepted. Retailers of Tier 1 can list their `Terminals` on the `FBR Outlet` for it.
- `FBR Stock Transfer Note`: the paper that goes with goods between your own premises, made from the Stock Entry. The warehouse acknowledges in it what has arrived. The `FBR Stock Transfer Register` compares the notes with your books, as FBR asks for each month.
- `FBR Goods Declaration`: the customs papers of imports and exports, made from the invoice. The return takes over their amounts. The app drafts the Journal Entry for what you paid at the customs, and the Landed Cost Voucher that adds the duties to the value of the goods.
- `FBR Return Annexes`: Annex-A, B, C, C1, D, H1, I and J of the return with FBR's columns, to compare them with the portal or copy them from there. [What each of them lists](docs/user-guide.md#the-annexes)
- `Send by WhatsApp` in the menu of a submitted invoice opens WhatsApp with a text and a link to the print.
- `Add POS Service Fee` on the `Sales Taxes and Charges Template`. The return shows the fee in row 35a.
- The dashboard and the return tell you about imports and exports without a goods declaration, and the dashboard about goods that left without a note.
- The return tells you how much of your sales went to customers whose CNIC or NTN is not known (section 8(1)(m) of the Sales Tax Act), and how much of your input tax FBR does not refund.

### Changed

- A sale with a goods declaration counts as an export, even if the customer has no address abroad.
- If something goes wrong at an integrator after it has got an invoice, the app does not send this invoice again by itself, because FBR may have it. It asks you to look it up in IRIS.
- Between the download of this version and `bench migrate`, invoices wait in the queue. Then they are sent by themselves.

### Fixed

- If the Company had an `API Endpoint` of its own, `Validate with FBR` could record the invoice at FBR for good, although it should only be checked.
- The POS service fee was reported to FBR as sales tax if its account had the type `Tax`.
- PDFs from the first releases of version 16 showed the amount on the payment receipt in black on green.
- On some prints, the lines for signatures were at different heights. Those of the sales tax return could be alone on the last page.

## 1.17.1 (December 2026)

All prints now show the company logo, on the screen as well as on paper. You do not have to set up anything after this update.

### Fixed

- The logo was missing on the screen in all A4 print formats, for example `FBR Sales Invoice` and `Pak Quotation`. On paper and in PDFs it was there, and receipts always showed it.
- A logo in SVG format was missing in the A4 print formats, also on paper and in PDFs, if the file does not say how large the picture is.
- The scanned signature could have a wrong size on the screen.

## 1.17.0 (December 2026)

The app now calculates your monthly sales tax return, in the form that FBR has introduced in November 2026. Copies of your site no longer report to FBR, and many corrections make taxes, purchases and withholding tax more exact.

### After upgrading

1. **Copies of your site.** The app now remembers which site reports real invoices, and a copy of it sends nothing. When you upgrade, a site with a Company in `Production` mode is taken for the real one. If you have a copy for tests that is still in this mode, change it to `Sandbox Testing`. [More about copies and backups](docs/administration.md#copies-and-backups)
2. **Invoices that charge no sales tax.** If the item tax template of an item has a sales tax, but the taxes table of the invoice has none, the invoice is stopped now. Before, FBR was told about a tax that the customer was not charged. At a till, the sale goes on with a warning. Open `FBR Data Check` with the type `Tax Templates`: it names the POS Profiles at which nothing adds sales tax.
3. **Sales tax of the provinces.** `FBR Tax Type` on the Account has a new choice, `Sales Tax on Services`. The app sets it on accounts that had `Sales Tax` and whose name says that they are for services. If you have others, choose it yourself. Sales tax on services in Islamabad now counts as tax of FBR, which it is.
4. **Input tax on stock and assets.** Tax with the category `Valuation and Total` is no longer counted as input tax for them, because ERPNext adds it to their value. If you claim this tax, change the category to `Total` in your purchase tax templates.
5. **Withheld income tax.** The dashboard and the reminders now also show weeks without a deposit that are more than a month old. `FBR Withholding Statement` points out suppliers who have only a CNIC but are entered as a `Company`: people have a higher rate.

### New

- `FBR Sales Tax Return`: the return of a month in the rows of form STR-7 (SRO 2271(I)/2026), with what is still open, the limit on input tax, credit carried forward, revised returns, a print for approval, and a draft of the Journal Entry. You still file it on FBR's portal. [How it works](docs/user-guide.md#the-sales-tax-return)
- `Layout` in `FBR Sales Tax Report` and `FBR Input Tax Report`: the columns of FBR's Annex-C and Annex-A, to compare them with the portal
- `FBR > Rate and SRO` on invoices: a rate and an SRO for a single row, if only some buyers get goods at a reduced rate
- `Not in IRIS` in the `FBR Queue`, for an invoice whose answer was lost and that FBR does not have: you can then correct or cancel it. On the dashboard, several of them can be sent again together.
- `Database Was Restored` on `FBR E-Invoicing Setup`: after a backup was restored, invoices that FBR may have since are not sent a second time
- Dashboard: notices when no background worker takes the waiting invoices, when the days are no longer closed, and when the site is a copy
- `FBR Data Check` finds tills without sales tax, and taxes on purchases that are missing in `FBR Input Tax Report`
- `Only What FBR Does Not Have` in `FBR Invoice Status`
- `Help` on the forms and lists of the app leads to the right part of the guides.
- The app can be translated with Frappe's own tools: `locale/main.pot` lists all of its texts.

### Changed

- The app asks once more before a Company changes to `Production` mode.
- If FBR refuses the token or the NTN of the seller, the invoices wait in the queue. Before, each of them was marked as rejected.
- Invoices that only FBR's test system has accepted are shown as `Valid (Test)`.
- An invoice that FBR may already have can no longer be deleted from the queue. When the `Mode` of the Company changes, it stays there too.
- When you submit an invoice on a later day, the last day for an early payment discount moves as well, and the app reminds you of the exchange rate.
- The SRO of an item is not sent if you sell it at the standard rate.
- The new item, customer and supplier dialogs ask for the HS Code, the province and the numbers that FBR needs.
- `Create Certificates` is much faster with many suppliers. It no longer reports a certificate as incomplete after an advance was settled with its invoice.
- The daily email about open invoices has a table with headings, and says how many more there are.

### Fixed

- Customs duty, cess and advance tax whose account has the type `Tax` were taken for sales tax.
- A return of a purchase on which you had chosen `5% of the Value` yourself did not give the sales tax back.
- Sales tax that you withheld with a row of your own in the taxes table lowered the income tax to withhold.
- `Tax Withheld by Customer`: the tax did not follow when you changed the amount.
- If one invoice in the queue could not be cleared up after a restart, the others waited behind it.
- If a ledger had the name of a group of accounts that the app needs, some tax accounts were not created, and nobody was told.
- The user guide said that sales tax on services is never input tax at FBR. The law allows it, except for the services that FBR has excluded.

## 1.16.0 (December 2026)

Two duties are new in the app: the sales tax that you withhold from suppliers, and the dates on which taxes and returns are due. Many corrections make sending, failure reports, withholding tax and the reports more reliable.

### After upgrading

1. **Sales tax withheld from suppliers.** Who buys goods from a supplier who is not on FBR's Active Taxpayers List has to keep back 5% of their value. Since the Finance Act, 2026 this also applies to individuals and AOPs. If it applies to you, tick `Withhold Sales Tax from Suppliers` on the FBR tab of the Company. Until then nothing changes on your purchases. [How it works](docs/user-guide.md#sales-tax-you-withhold)
2. **Tax deadlines.** To get the list and the reminders, tick `Remind of Tax Deadlines` in the same place. [More about this](docs/user-guide.md#tax-deadlines)
3. **Deposits of withheld income tax.** The app now compares their amounts with the tax. Open `FBR Withholding Statement` for the current year: it shows deposits that were too low, which nobody noticed before.
4. **`FBR Sales Tax Report`** has a column of its own for the sales tax on services. Until now it was part of `Sales Tax`. Adjust spreadsheets that you fill from the report.

### New

- `Withhold Sales Tax from Suppliers`: the app keeps back the tax on Purchase Invoices, as the Eleventh Schedule of the Sales Tax Act asks for. It knows from FBR's answers which suppliers are not active. The print format `FBR Sales Tax Certificate` is the certificate for the supplier.
- `Tax Deadline`: a list and a calendar of what is due for sales tax, withheld income tax, advance tax and income tax, with reminders. You can add dates of your own.
- Dashboard: the next deadlines, the withheld sales tax you have to pay with the return, and a warning about invoices that are not at FBR after 24 hours
- `FBR Outlet`: a province and a registration number of its own. Invoices from the `POS Profile` of an outlet use them.
- Filters: `POS Profile` in `FBR Invoice Status`, `Sales Tax On` in `FBR Sales Tax Report`, and `Only with Sales Tax Withheld` in `FBR Input Tax Report`
- Invoices, customers and suppliers show their FBR records, deposits and certificates under `Connections`.

### Changed

- If FBR cannot be reached and no new sale comes in, the app checks by itself whether the connection is back. A short failure in the evening is no longer reported as one of the whole night.
- The failure report also lists the invoices that waited for the connection, not only those that were tried.
- If FBR's lists do not answer, the app pauses for 5 minutes before it asks them again. Before, every invoice waited for its own answer.
- One deposit can be followed by a second one for the same days, if the first was too low.
- `Create Certificates` also covers the days of a period that no certificate is about yet, and names certificates to which documents were added later.
- If the token is missing, a till can go on selling. The sales wait in the `FBR Queue`.
- When you submit an invoice on a later day, its due dates move with the posting date.
- For automatic `Failure Reports`, an email address of FBR or the Commissioner is needed.
- Short fields on the Company and the Purchase Invoice take up less room in the database, because the new ones did not fit on sites with many apps.

### Fixed

- If the connection broke while FBR's answer was on its way, some invoices were sent again without asking. Now you have to look them up in IRIS first.
- An invoice could be sent twice if a background worker was so slow that another one took over.
- If somebody changed the `Mode` of the Company while an invoice was being sent, it was recorded in the wrong mode.
- Ticking `Submit to FBR` after an invoice was submitted did not send it, even if the Company sends automatically.
- While a cashier's shift was being closed, all POS Invoices of the Company were held back. Now it is only those of that shift.
- FBR Invoice Numbers that came with imported invoices were not checked.
- `FBR Input Tax Report` counted the purchases of a supplier only within the chosen dates when it looked for more than Rs 50,000 a month.
- `Party Type` in `FBR Withholding Statement` did not refresh the report.
- People with a User Permission for some suppliers saw the withholding tax of all of them. Auditors could not open the report.
- The dashboard called a comparison with FBR's list finished although invoices were entered after it.
- Times on an `FBR Incident` were wrong for users in another time zone than the server.
- The icons of the app's modules were missing after an update from 1.14.0, because browsers kept the old file with the icons.

## 1.15.0 (December 2026)

`Pak Compliance` is now an app of its own on the desk, next to ERPNext, with its own logo and modules.

### After upgrading

1. **Where the app is now.** Its icon on ERPNext's left edge is gone. Click the logo at the top left of the desk: `Pak Compliance` is on the apps screen.
2. **After login**, people start on the apps screen if ERPNext was their only app before. To start in ERPNext as before, choose it as `Default App` in `System Settings`. [More about this](docs/administration.md#permissions)
3. **Bookmarks** from 1.14.0 that begin with `/desk/pak-compliance/` open the home page of the app. Save them again.

In the first releases of version 16, the app was on the apps screen already. There, only its logo changes.

### New

- Four modules on the left edge, each with its own sidebar: `FBR E-Invoicing`, `Tax Return`, `Withholding Tax` and `FBR Setup`. [What is where](docs/user-guide.md#finding-your-way)
- Customers, suppliers, items, purchase invoices and payments are in these sidebars too, so you can work on them without leaving the app.
- A logo that can be recognized when it is small: the shield with the check mark

### Changed

- Only people with an accounting role or `System Manager` see the app. Before, everybody saw its icon.
- What you rearranged in the sidebar of `Pak Compliance` is kept, in the sidebar of `FBR E-Invoicing`.
- `POS Invoice` and `UOM` are no longer in the sidebar, only on the home page of the app.

### Fixed

- A POS Invoice or a unit of measure that you opened in ERPNext appeared with the sidebar of `Pak Compliance`.
- Messages about a company whose name ends in "Ltd." no longer end with two full stops.

## 1.14.0 (December 2026)

Every screen of the app now looks and works like the current desk of Frappe, in light and dark mode, on computers and phones.

### New

- `Pak Compliance` has its own icon on the left edge of the desk, below ERPNext's modules. In the first releases of version 16, it stays on the apps screen.
- Dashboard: `Try Again`, if the figures could not be loaded.

### Changed

- The home page of `Pak Compliance` begins with the setup steps that are left, followed by the figures and the chart. The shortcuts are gone, because the sidebar and the lists below lead to the same places.
- A status has the same shape and color wherever it appears: on forms, in lists, reports and dialogs.
- The setup steps have a progress bar.
- `Post to FBR` on the FBR tab is no longer highlighted, because ERPNext highlights the main button of the invoice itself.
- The states above the dashboard's list can be changed with the arrow keys, on versions that support it.

### Fixed

- Links on the dashboard and in the setup steps can be opened in a new tab.
- A figure of 0 is no longer red if there is nothing to do, for example `Left to Correct This Month` when nothing was sold last month.
- Uninstalling the app in the first releases of version 16 left its icon on the apps screen.

## 1.13.0 (December 2026)

Withholding tax from the invoice to the certificate, and many corrections in reports, prints and in what FBR gets.

### After upgrading

1. **Withholding tax.** Existing Companies keep their old categories. If you withhold tax, open `FBR E-Invoicing Setup`, click `Create Missing Accounts and Templates`, and choose the new categories, whose names begin with `WHT`, on your suppliers or items. The old ones do not know who is a filer, and they take the tax from the amount without sales tax. By law, it is taken from the amount with sales tax. [How to switch](docs/administration.md#withholding-tax).
2. **Payment receipts:** enter tax that a customer has withheld with the new button `Tax Withheld by Customer`, on the draft of the Payment Entry.
3. **Freight and other charges on advance receipt invoices:** look at final invoices that are still drafts. When you save them, they take off only the charges that were really invoiced in advance.

### New

- `WHT` categories for 18 kinds of payment (sections 153, 155, 233, 236G and 236H) with the rates of tax year 2027. The app chooses the rate by the type and the filer status of the supplier, and warns if it does not fit.
- `FBR Withholding Statement`: the figures for the quarterly statement (section 165), and what is still missing
- `FBR Tax Deposit`: the challan (CPR) for the tax you withheld, compared with what was withheld
- `FBR Withholding Certificate`: certificates for all suppliers at once, in the wording of the Income Tax Rules
- `Tax Withheld by Customer` on payments you receive: calculates the tax and books it, so that the invoice is fully paid
- `HS Code for New Items` and `Sale Type for New Items` on the Item Group, and a filter for the Item Group in `FBR Data Check`
- `Post Selected to FBR` in the report `FBR Invoice Status`
- The setup steps go to the field that is meant

### Changed

- If you change `Mode` on the Company, invoices that were waiting for the other system are taken out of the queue. Until now, a test could have been reported as a real sale.
- If a gateway in front of FBR fails (HTTP 502), the invoice is not sent again by itself, because FBR may have it. You look it up in IRIS first, as after a lost answer.
- Sales tax can be charged on the value with FED. The app stopped such invoices, although this is how the Sales Tax Act defines the value. It now asks you to check the first one with `Validate with FBR`.
- If a customer withholds only a part of the sales tax, FBR is told that nothing was withheld, because it accepts only all or nothing. The app tells you so, and the print shows the amount.
- If FBR wants another unit for an HS Code, the app also looks at the units in the item's own table.
- Prints name each charge that FBR does not get, such as freight, instead of adding them up. They show paid loyalty points, and what was paid since the invoice was written.
- `FBR Comparison` leaves out what is cancelled at FBR on both sides, counts all invoices of a period, and has the same result for everybody.
- `FBR Input Tax Report` also finds cash paid by Journal Entry, and payments made after more than 180 days.
- Buttons on forms save first what you have typed, instead of working with the old values.
- An `FBR Incident` gets new findings about the same document, or a new incident is created if the old one is dealt with. If the report of a failure could not be emailed, it is sent once more when the connection is back.
- Asking FBR about many customers or suppliers is divided into several jobs, so that none of them runs out of time.
- After uninstalling the app, no document or till uses its print formats any more.

### Fixed

- Final invoices after an advance: freight and other charges were taken off by the share of the goods, not by what had been invoiced. Withheld tax was taken off as well.
- Final invoices after an advance: a discount in percent on the whole invoice was calculated wrongly.
- The taxes of an invoice made from several delivery notes were lost for FBR when the invoice was saved again.
- The taxes of an invoice that another program inserted and submitted in one step were missing.
- `FBR Sales Tax Report`: a discount as a line of its own raised the tax instead of lowering it.
- Registered customers without an address were rejected by FBR if the app only learned during sending that they are registered. FBR now gets the province as the address.
- Dashboard: if there were many open invoices, those of some states and of last month were missing in the lists and counts.
- Dashboard: updating by itself took away the focus and closed what was open. Invoices that were ticked but not visible could be sent.
- Reports with ticks: after a new filter, other rows than before were ticked.
- `Rate and SRO` on the item offered the SROs of the rate chosen before.
- Payment vouchers showed the amount before the withheld tax as paid.

## 1.12.0 (December 2026)

Who is a filer, and who is active for sales tax: the app now asks FBR by CNIC, NTN and STN, and says what to do about it.

### After upgrading

1. **`NIC` is now called `CNIC`** on the Customer. Only the label has changed. The field is still `nic`, so your own prints, reports and integrations keep working. In files for `Data Import`, rename the column.
2. **Enter the CNICs of sole proprietors**, for suppliers in the new field on the Tax tab. FBR may know them only by it.
3. `Filer Status` fills up within a week, if a Company is in `Production` mode. To have it at once, open the report `FBR Taxpayer Status`, tick the rows and click `Check Selected with FBR`.

### New

- `Filer Status (Income Tax)` on customers and suppliers, concluded from FBR's answers about sales tax. FBR's interface does not answer about income tax itself, so read [what the statuses prove](docs/user-guide.md#active-taxpayers-and-filers).
- FBR is asked as soon as a new CNIC, NTN or STN is saved, no longer only at night
- `Check Taxpayer Status` asks FBR about the NTN, the CNIC and the STN, shows each answer and says what to do
- `FBR Taxpayer Status`: a report on all customers or suppliers, with what to do about each
- `CNIC` and `STN` on the Supplier. They are used for checks, purchases, prints and `FBR Comparison`.
- `Add Further Tax` on drafts, if it is usually due and missing
- `Filer Status` in the `FBR Input Tax Report`
- If a status changes, the history of the customer or supplier says when

### Changed

- `Taxpayer Status at FBR` is now called `Sales Tax Status`. It counts every number of a customer or supplier, not only the first one.
- `FBR Registration` of a customer follows FBR's answer about the number that invoices carry.
- A CNIC is written as `35202-1234567-1` by itself, and the app tells you if digits are missing.
- Prints say `CNIC` or `NTN`, whichever it is, instead of `NTN / CNIC`.
- Suppliers in other countries are no longer checked with FBR.
- If FBR's server refuses a question about a taxpayer, the app asks it again in the way that FBR's documentation describes.

## 1.11.0 (December 2026)

Print formats for every document between you and your customers and suppliers, and important corrections for tills that sell at the same time.

### After upgrading

1. **Upgrade soon if several tills or users submit invoices at the same moment.** A sale could be lost although the till showed it as submitted, above all with MariaDB 11.6.2 or newer in its standard settings. See the first point under `Fixed` below. The invoice of such a sale is still a draft, or it does not exist at all. So look for old drafts of Sales Invoices and POS Invoices, and compare the cash of each shift.
2. **Print formats.** Open `FBR E-Invoicing Setup`, click `Choose Print Formats` and tick what you want to use. Until you do, only the formats that you already use change: they have a new design.
3. **Your own look.** On the FBR tab of the Company, under `Printing`, you can now choose a color, add a picture of the signature and stamp, and enter how customers pay you. [What each setting does](docs/administration.md#color-signature-and-payment).
4. If your till creates Sales Invoices instead of POS Invoices (`POS Settings`), use the new `FBR Sales Receipt` in the POS Profile. `Choose Print Formats` does this for you.

### New

- `Pak Quotation`, `Pak Sales Order`, `Pak Delivery Challan`, `Pak Purchase Order` and `Pak Payment Receipt`: the papers around an invoice, in the same design
- `FBR Debit Note` for goods you send back to a supplier (rule 20), with a `Reason for Note` on the Purchase Invoice
- `FBR Sales Receipt` for tills that create Sales Invoices
- `FBR Comparison Report` to file with the tax return
- `Choose Print Formats` on `FBR E-Invoicing Setup`: changes all documents and POS Profiles at once
- `Print Color`, `Signature and Stamp`, `Payment Details` and `Print Balance of the Customer` on the Company
- `FBR Comparison` lists sales of the period that FBR does not have as `Not Reported`, and counts invoices without a number

### Changed

- A new design for all prints. Totals, signature and FBR's block always stay together on one page, the heading of the table is repeated, and every page of a PDF says which one it is.
- Invoices show the name of the item, the customer's order, the delivery challan, the due date, the payment schedule, the terms, and the total in a foreign currency. Taxes that are zero share one line.
- Credit and debit notes show the original invoice, earlier notes, this note and the revised amounts (rule 21), and a line for signature and seal.
- The number on a return is called `Credit Note No` instead of `Invoice No`.
- Every invoice has only one entry in the `FBR Queue`, and it is named after the invoice.

### Fixed

- **Two tills that submitted at the same moment could lose a sale.** The database undid one of them, but the app went on and the till said that it was submitted. Now ERPNext reports the error and the cashier submits again. It also happens far less often, because tills no longer wait for a common counter.
- `Post to FBR` and `Send Now` could send an invoice a second time without a warning, if its answer got lost after the form was opened.
- An invoice that FBR had accepted could be marked as an error if the database was busy while its record was written.
- An `FBR Closing` that somebody left as a draft stopped the automatic one of the same day. It is now completed, and drafts can be deleted.
- `FBR Comparison` said that everything matches although some sales had no FBR Invoice Number.
- `FBR Comparison` could propose the number of a sale for a return that never goes to FBR.
- `FBR Comparison` could refuse a file that the user had uploaded, if somebody else had uploaded the same one before.
- The nightly check of taxpayers got stuck if many customers had an NTN or CNIC of the wrong length, or if FBR did not answer for a few of them.
- `Fill In for Selected` changed 20 or more rows in the background and did not say which ones failed.
- On early releases of version 16, some logos were missing on prints, because Frappe took the picture for text.

## 1.10.0 (December 2026)

Everything for the monthly sales tax return: purchases, a comparison with FBR's own list, and a card on the dashboard that shows what is still open.

### After upgrading

1. **Purchases.** Ask whoever enters Purchase Invoices to fill in the new field `Supplier's FBR Invoice Number`. Since July 2026, input tax that FBR's system cannot match costs a penalty of 20% on top of the tax. [How it works](docs/user-guide.md#purchases-and-input-tax).
2. **Customers and suppliers.** If a Company is in `Production` mode, the app now asks FBR every week whether they are active taxpayers. To stop this, untick `Check Customers and Suppliers with FBR` on `FBR E-Invoicing Setup`.
3. **Emails to customers** are off. Switch them on per Company, see [Invoices by email](docs/administration.md#invoices-by-email).
4. **Signing certificate.** Until now, everybody who may read the Company could download its file. To use it, they would also need its password. If you do not trust everybody who had access, renew the certificate.

### New

- `FBR Comparison`: compares sales or purchases with the list you download from FBR's portal, says what to do about each difference, and enters numbers whose answers got lost
- `FBR Input Tax Report`: purchases with the taxes on them, and what could keep FBR from accepting the input tax
- `Supplier's FBR Invoice Number` on the Purchase Invoice, to scan or type, with a warning if it belongs to somebody else or was used before
- a card `Sales Tax Return` on the FBR Dashboard
- `Taxpayer Status at FBR` on customers and suppliers, and a hint on invoices when further tax is usually due
- accepted invoices go to customers by email as a PDF, with your own text if you want
- the document event `on_fbr_accepted` [for other apps and Notifications](docs/administration.md#connecting-other-apps)
- a filter for the FBR Invoice Number in the lists of invoices
- a group `Tax Return` in the menu of the workspace. `Reports` and `Records` are one group now.
- [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md)

### Fixed

- If the database was locked at the moment FBR's answer was saved, the invoice could be marked for looking up in IRIS although the answer was known. It is now saved again, and from the log if that fails as well.
- Somebody who saved an invoice that was opened before FBR had answered could remove its FBR Invoice Number. The same could happen when a shift was closed. The answer now stays, and POS Invoices wait until the shift is closed.
- Posting many invoices at once could fail as a whole if one of them changed at the same time.
- Two final invoices submitted at the same time could use up the same advance twice.
- Invoices in a foreign currency could be stopped because ERPNext rounds taxes in that currency.
- The dashboard counted freight, advances and other amounts that FBR does not get as sales of the month.
- The file of the signing certificate could be downloaded by everybody who may read the Company. Now only those who may change it can.
- Sales figures of the month and the limit for corrections are only shown to those who may see the invoices.
- `FBR Sales Tax Report` added up tax by item wrongly for invoices whose tax was entered with `Don't Recompute Tax`.

## 1.9.0 (December 2026)

A new design for everything the app prints.

### After upgrading

The top of every FBR print shows who it comes from. Open the Company and enter what is missing. The setup steps on the `FBR Dashboard` list it. [Where each detail comes from](docs/administration.md#the-top-of-every-print).

### Changed

- All six print formats have the company at the top: logo, name, address, telephone and mobile number, NTN and STRN.
- Next to it is a new QR code with the details of the document as plain text: number, date, value, sales tax and total on an invoice or receipt. Any phone can read it, also without a network.
- Everything that belongs to FBR stays together at the bottom: its logo, the FBR Invoice Number, the software registration number, the digital signature and FBR's QR code of 1 x 1 inch.
- The body of the failure report's email has no pictures, because many mail programs do not show them. The attached PDF has them.

### New

- `Sales Tax Registration No (STRN)` on the Company
- a setup step that lists what the top of the prints still lacks

### Fixed

- The automatic tests on GitHub failed on both versions, because GitHub's servers have neither a list of web assets nor a program that makes PDFs. The app itself was not affected.

## 1.8.0 (December 2026)

For Frappe and ERPNext 16.0.0 and newer, including 17. The version before this one was numbered 0.0.1.

### After upgrading

Make a backup before you upgrade. Then check these points on every site that already used the app:

1. **Invoices FBR does not have.** Open the new `FBR Dashboard`. It lists all of them since the day FBR first accepted an invoice of the Company. If that day is wrong, change `Reporting to FBR Since` on the Company. Copies and returns of an invoice used to show its FBR Invoice Number, although FBR never got them. The upgrade removes these numbers and leaves a comment on each of them, so they are listed as well.
2. **Invoices to look up in IRIS.** When FBR's answer to an invoice got lost, the old version did not warn that FBR may have it. These invoices are now marked `Look Up in IRIS` and are not sent by themselves. Look each one up before you send it again. The old version repeated such attempts by itself, so FBR may have some invoices twice. To find them, filter `FBR Logs` by `Validation Errors` like `%Read timed out%`.
3. **Tax rates.** The standard rate on services is 15% in Sindh since July 2024 and 15% in Islamabad since July 2022. Your templates still have 13% and 16%, because the app never changes existing ones. `FBR Data Check` with the type `Tax Templates` shows them, and any template that charges several sales taxes at once. [How to correct a rate](docs/administration.md#when-rates-change).
4. **Where the tax comes from.** `Sales Taxes on Invoices` on the Company is `By Province of the Customer`, as before. If you sell goods, `From the Item Tax Templates` is the better choice.
5. **3rd Schedule goods**, such as soap, soft drinks and cement in retail packing. Enter the `FBR Retail Price` on these items. Their sales tax is now charged on it, so do not add it by hand any more. [How it works](docs/user-guide.md#3rd-schedule-goods).
6. **Print formats.** Invoices and receipts need FBR's logo and QR code, which ERPNext's own formats do not have. The setup steps on the dashboard show whether one is missing. For receipts on 80 mm paper there is the new `FBR Receipt`. [Where to choose them](docs/administration.md#printing).
7. **Returns** now stay in ERPNext unless you choose otherwise in `Returns` on the Company. The old version could send them to FBR as ordinary sale invoices. [What to consider](docs/user-guide.md#returns-and-debit-notes).
8. **The encryption key.** Records of what was sent are now encrypted. Keep a safe copy of `encryption_key` from `site_config.json`. [Why](docs/administration.md#encrypted-records).

### New

**Seeing and solving problems**
- `FBR Dashboard` with every invoice FBR should have but does not, the reason, and a button to send them
- a warning on the dashboard if the site's scheduler is off, because nothing would be sent again then
- `Correct Rejected Invoices` on the item: corrects a wrong HS Code or Sale Type on all rejected invoices and sends them again, including POS Invoices of closed shifts
- explanations of FBR's error codes, with a hint where to correct the cause
- notifications for the person who sent a rejected invoice, and a daily summary for the Accounts Managers
- `FBR Data Check` report: items, customers and tax templates that would cause rejections, with a way to complete many at once
- `Check FBR Data` and `Validate with FBR` on invoices: a check on your own server, and one by FBR without recording the invoice

**Special invoices**
- sales tax on the retail price for 3rd Schedule goods, from the quotation to the invoice (needs ERPNext 16.33 or newer)
- advance receipt invoices for payments before the supply (rule 160)
- a record of invoices that were cancelled or edited in FBR's portal, with FBR's deadline and monthly limit. An amended invoice is not sent while FBR still has the one it replaces.
- `Buyer Province` for sales to another province than the customer's own
- a choice whether and how returns are reported

**Printing**
- `FBR Receipt` for the 80 mm paper of a till
- the invoice formats now have everything rule 150R(13) asks for, with a QR code of exactly 1 x 1 inch
- `FBR Closing Report`, `FBR Failure Report` and `FBR Signboard`

**Records FBR asks for**
- daily, weekly and monthly closings with a seal that shows later changes
- `FBR Incident`, with the report to FBR and the Commissioner that is due within 24 hours
- digital signatures with the company's own certificate
- a list of outlets with their signboard and camera
- accepted invoices and their records are protected for six years, also from ERPNext's `Transaction Deletion Record`

**Setting up**
- separate tokens for the sandbox and for production, stored encrypted
- `Test Connection`, and setup steps that tick themselves off
- the 28 scenarios of FBR's sandbox, with the ones that were accepted
- Sales Invoices can be sent automatically when they are submitted
- a [user guide](docs/user-guide.md) and a guide to [administration](docs/administration.md)

### Changed

- The queue sends the invoices of a Company one after the other. If FBR cannot be reached, all of them wait without using up attempts. An invoice whose answer was lost is never sent again by itself.
- Receipts wait up to 10 seconds for FBR's answer, so that they show the number and QR code.
- One `FBR Sales Tax Report` with a filter replaces the seven reports of the provinces. Saved versions, scheduled emails and charts are moved to it.
- HS Codes and units are updated every week.
- Results from FBR's test system are marked, and no longer count as reported once a Company goes live.
- Opening invoices are never sent, and neither are invoices on which nothing has a value.
- Free items are reported together with the paid ones if they are the same. Others are only printed.
- Buyers who are not registered need no address. FBR gets their province instead.
- The tax accounts and templates are created once per Company. What you change or delete stays that way.
- Withholding tax categories get an entry for each new tax year.
- The workspace and the sidebar were rebuilt for versions 16 and 17.
- For your own scripts: `bulk_submit_invoices` is now `post_invoices_to_fbr`, and `build_fbr_payload` is `get_payload_preview`. `post_invoice_to_fbr` and `add_to_queue` are still there. Other methods that were only used by the app's own screens are gone.

### Fixed

- Further tax, extra tax, FED and withheld tax were not reported.
- 3rd Schedule goods were reported without their retail price, which FBR rejects.
- Discounts on an item were reported for one piece only, and discounts on the whole invoice not at all.
- Invoices in a foreign currency were reported as if their amounts were rupees.
- Items sold in another unit than their stock unit were reported with the wrong quantity.
- Debit notes were sent without the FBR number of the original invoice.
- Buyers who only have an NIC were reported as registered.
- Copies and returns of an invoice kept its FBR number, and were then never reported.
- Tax could be charged twice, because the app filled in a rate in the taxes table as well as in the Item Tax Template.
- Invoices that do not go to FBR also got today's date as their posting date.
- New Companies did not get tax accounts and templates.
- The province `KHYBER PAKHTUNKHWA` was misspelled. Existing records are renamed.
- Updating the app no longer undoes what you changed with `Customize Form` on items, customers and invoices.

### Removed

- Three client scripts, now part of the app itself, and two number cards that the dashboard replaces.
- Form settings for items, customers and invoices that came from the site where the app was first developed. Settings you changed yourself are kept.
- Fields of other apps on the Customer, if they are empty.
- The plain-text token field and the settings for the whole site. Their values are moved to the Company.
