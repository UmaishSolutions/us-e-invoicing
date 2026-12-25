# User Guide

For the people who write invoices and file returns. Setup, taxes, permissions and troubleshooting are in [Administration](administration.md). What each sale type is for, with the law behind it, is in [Sale Types, Schedules and SROs](sale-types.md).

**Every day**
- [Finding your way](#finding-your-way)
- [The FBR Dashboard](#the-fbr-dashboard)
- [Sales Invoices](#sales-invoices)
- [POS Invoices](#pos-invoices)
- [When FBR rejects an invoice](#when-fbr-rejects-an-invoice)
- [When FBR cannot be reached](#when-fbr-cannot-be-reached)
- [When FBR's answer got lost](#when-fbrs-answer-got-lost)

**Special cases**
- [Advance receipt invoices](#advance-receipt-invoices)
- [Returns and debit notes](#returns-and-debit-notes)
- [Correcting an invoice FBR has accepted](#correcting-an-invoice-fbr-has-accepted)
- [Goods between your own premises](#goods-between-your-own-premises)

**Returns and deadlines**
- [Tax deadlines](#tax-deadlines)
- [Before the sales tax return](#before-the-sales-tax-return)
- [The sales tax return](#the-sales-tax-return)
- [The annexes](#the-annexes)
- [The stock statement](#the-stock-statement)
- [The steel statement](#the-steel-statement)
- [Purchases and input tax](#purchases-and-input-tax)
- [Goods declarations](#goods-declarations)
- [Comparing with FBR's list](#comparing-with-fbrs-list)

**Withholding tax**
- [Tax you withhold](#tax-you-withhold)
- [Sales tax you withhold](#sales-tax-you-withhold)
- [Tax that customers withhold from you](#tax-that-customers-withhold-from-you)

**Items, customers and records**
- [Preparing items and customers](#preparing-items-and-customers)
- [Active taxpayers and filers](#active-taxpayers-and-filers)
- [What is reported](#what-is-reported)
- [3rd Schedule goods](#3rd-schedule-goods)
- [Free items](#free-items)
- [Printing](#printing)
- [Reports](#reports)
- [Closings](#closings)
- [Failures and the 24-hour report](#failures-and-the-24-hour-report)

## Finding Your Way

`Pak Compliance` is an app of its own, next to ERPNext. To open it, click the logo at the top left of the desk and choose the green icon with the shield.

![The apps screen with ERPNext and Pak Compliance](images/apps-screen.png)

Its modules are on the left edge:

| Module | What you find there |
| --- | --- |
| `FBR E-Invoicing` | the home page, the dashboard, invoices and the queue, customers and suppliers, goods on the road between your own premises, what is missing in your data, and the records of what was sent |
| `Tax Return` | tax deadlines, the sales tax return with its annexes and statements, goods declarations, the comparison with FBR's list, and closings |
| `Withholding Tax` | the quarterly statement, deposits and certificates |
| `FBR Setup` | the settings, outlets, licensed integrators, FBR's test cases, items with their HS Codes and sale types, and what the law says about them |

Invoices, customers and items are the same in both apps. If you open them from the sidebar of `Pak Compliance`, you stay there. POS Invoices are on its home page, and open in ERPNext.

You can rearrange the sidebar and the left edge for yourself, as in ERPNext. In the first releases of version 16, all modules are in one sidebar.

## The FBR Dashboard

Open `Pak Compliance` and choose `Dashboard`.

The dashboard lists every invoice that FBR should have but does not, the most urgent first.

| State | What it means | What to do |
| --- | --- | --- |
| `Look Up in IRIS` | The invoice was sent, but the answer got lost. FBR may have it. | [Look it up](#when-fbrs-answer-got-lost) before you send it again. |
| `Rejected` | FBR refused the invoice and said why. | [Correct it](#when-fbr-rejects-an-invoice) and send it again. |
| `Could Not Be Sent` | All attempts failed. | Read the message, fix the cause and post it again. |
| `Not Sent` | Nobody has posted it yet. | Post it. |
| `Waiting` | It is in the queue. | Nothing. It is sent automatically. |

To send several invoices at once, tick them and click `Post to FBR`. Click a state to see only its invoices.

The boxes above the list count the invoices that need attention, and show the sales and taxes FBR accepted this month. Click `Waiting to Be Sent`, `Accepted This Month` or `Taxes This Month` to see the invoices behind the figure. `Left to Correct This Month` is FBR's [limit for corrections](#correcting-an-invoice-fbr-has-accepted).

If FBR does not accept an invoice you sent, ERPNext notifies you as well.

As long as the Company only sends to FBR's test system, the dashboard also shows `FBR's Test Cases`, and [sends them for you](sale-types.md#sending-fbrs-test-cases).

In lists and in the report `FBR Invoice Status`, each invoice has an `FBR Status`:

| `FBR Status` | What it means |
| --- | --- |
| `Valid` | FBR has accepted the invoice. |
| `Valid (Test)` | Only FBR's test system has accepted it. It is not a tax invoice. |
| `Invalid` | FBR refused it. On the dashboard, it is under `Rejected`. |
| `Error` | It could not be sent, or the answer got lost. On the dashboard, it is under `Could Not Be Sent` or `Look Up in IRIS`. |
| `Not Posted` | Nobody has posted it, or it still waits in the queue. |
| `Return, Not Sent` | A return, and your Company [does not send returns](#returns-and-debit-notes). |
| `Paid in Advance`, `No Value` | There is [nothing to report](#free-items). |
| `Not for FBR` | `Submit to FBR` is not ticked, or it is an opening invoice. |

`Connections` on an invoice leads to everything that was sent to FBR and answered, and to its place in the queue.

## Sales Invoices

1. Write and save the invoice. Its FBR tab says `Ready for FBR`, or lists what FBR would not accept.
2. Submit it. The posting date becomes today.
3. If your Company sends invoices automatically, it now goes to FBR. Otherwise use `FBR > Post to FBR`.
4. Once the FBR tab says `Accepted by FBR`, print the invoice. It has FBR's number and QR code. If your Company [emails invoices](administration.md#invoices-by-email), the customer gets it as a PDF by itself.

In the list of Sales Invoices, tick several and use `Actions > Post to FBR` to send them together.

**Sales that do not go to FBR**, such as exports, or [services that a province taxes](sale-types.md#services-electricity-and-gas): untick `Submit to FBR` on the FBR tab. You can change this until FBR has the invoice, even after submitting. Opening invoices are never sent. For exported goods, enter the [goods declaration](#goods-declarations).

**Sales to another province**: `Buyer Province` on the FBR tab comes from the customer. Change it if this sale goes elsewhere.

**Goods at a reduced rate for some buyers only**: use `Rate and SRO` in the `FBR` menu of the invoice, as long as FBR does not have it. It looks up the rate and the SRO in FBR's lists and writes them into one row. They then count before those of the item.

The `FBR` menu also has the following. If you have typed something, the first two save the invoice before they check it.

| Menu | What it does |
| --- | --- |
| `Check FBR Data` | Checks the invoice on your own server, also for what FBR [wants with each sale type](sale-types.md#what-the-app-checks). Nothing is sent. |
| `Validate with FBR` | Asks FBR whether it would accept the invoice, without recording it. It also warns if a registered buyer is not on the Active Taxpayers List. |
| `Show FBR Payload` | Shows exactly what FBR gets from the invoice as it was last saved. |
| `Add Further Tax` | On drafts for buyers who are not registered or not active, if there is no further tax yet. Adds it to the taxes and saves the invoice. It is charged on all items, so check them. |

### Sending an invoice by WhatsApp

On a submitted invoice, open the menu with the three dots and choose `Send by WhatsApp`. WhatsApp opens with a short text and a link to the print, addressed to the mobile number of the contact on the invoice or of the customer. You check it and send it from there.

- **Whoever has the link can read this invoice** without logging in, as with a link in an email from ERPNext. It works for as many days as `Document Share Key Expiry` in the `System Settings` says.
- Customers can only open it if your site can be reached from the internet.
- Wait until FBR has accepted the invoice. Until then, the customer sees it without FBR's number.

## POS Invoices

A POS Invoice goes to FBR when the sale is completed. There is nothing to click.

If your tills have to collect FBR's fee of Rs 1, an administrator [adds it once](administration.md#pos-service-fee). It is then on every receipt.

The receipt waits up to 10 seconds for FBR's answer, so that it can show the number and the QR code. If FBR takes longer or cannot be reached, the receipt says `ISSUED IN OFFLINE MODE` and the invoice is sent later.

Walk-in customers need no address. FBR then gets their province as the address.

A rejected sale can be corrected like any other invoice, also after the shift was closed.

## When FBR rejects an invoice

The FBR tab shows what FBR said and where to look. FBR has not recorded the invoice, so nothing has to be corrected in IRIS.

| What is wrong | What to do |
| --- | --- |
| HS Code or Sale Type | Correct it on the Tax tab of the item. [`FBR > Find Sale Type`](sale-types.md#finding-the-right-sale-type) there shows what the law says. Then use `FBR > Correct Rejected Invoices`: it lists the rejected invoices that still have the old value, corrects them and sends them again. To correct a single invoice, change the value in its row. |
| FBR Rate or SRO | Correct the item. `FBR > Rate and SRO` there shows what FBR accepts. Then use `Post to FBR` on the invoice. If only this sale has another one, change it in the row of the invoice. |
| Number, name, address or registration of the customer | Correct the customer, then use `Post to FBR` on the invoice. |
| Retail price | The tax changes with it. Correct the price on the item, then cancel the invoice, amend it and correct the price in its row as well. |
| Taxes, quantities or amounts | Cancel the invoice and amend it. |

## When FBR cannot be reached

You do not have to do anything. Invoices wait in the queue and are sent when FBR answers again. Until then they print with `ISSUED IN OFFLINE MODE`.

They have to be uploaded within 24 hours after the connection is back (rule 150XC). The report `FBR Invoice Status` shows how long each one has been waiting, and the dashboard warns you when invoices are older than that.

## When FBR's answer got lost

If the connection breaks right after an invoice was sent, nobody knows whether FBR recorded it. The app does not send it again by itself, because FBR might then have the sale twice.

1. Look for the invoice in IRIS.
2. If it is there, use `FBR > Record FBR Invoice Number` and enter the number FBR gave it. For many invoices at once, [compare with FBR's list](#comparing-with-fbrs-list).
3. If it is not there, use `FBR > Post to FBR`, and confirm that you looked. If you have looked up several, tick them on the dashboard under `Look Up in IRIS` and click `Not in IRIS, Send Again`.

If FBR does not have the invoice and you want to correct or cancel it first, open its entry in the `FBR Queue` and click `Not in IRIS`. Nothing is sent then.

## Advance receipt invoices

A payment received before the supply needs its own invoice at that moment (rule 160). Its tax belongs in the return of that month. The final invoice then only covers the rest.

1. Submit the customer's `Payment Entry` against the `Sales Order`.
2. On the Payment Entry, use `Create > Advance Receipt Invoice`. The draft covers the paid share of every item, with its tax, and is settled by the payment.
3. Submit it and post it to FBR like any other invoice.
4. Invoice the Sales Order as usual. When you first save the invoice, the advances of its orders appear on the FBR tab and are taken off in the taxes table. FBR gets only the remaining value, quantity and tax.

Good to know:
- The value of an advance becomes income when the supply is invoiced. Until then it is in the `Advance Receipt Invoice Account` of the Company.
- An advance keeps the tax rate of the day it was received. The rest is taxed at the rate on the final invoice.
- With partial deliveries, each invoice uses up the advances until nothing is left. To keep some for a later invoice, lower the value on the FBR tab.
- An invoice that was fully paid in advance has nothing left to report. It is not sent and shows `Paid in Advance`.
- To refund an advance, make a return of its advance receipt invoice.
- `FBR Invoice Status` lists advance payments that still need an invoice as `Advance, No Invoice`.

FBR's published API has no document type for advance receipt invoices, so they are sent as a `Sale Invoice`. The Sales Tax Act (sections 2 and 23) also lets FBR decide who may issue them in its system, and in which format. Confirm both with PRAL. `FBR > Document Types at FBR` on the Company shows the types FBR accepts today.

## Returns and debit notes

FBR's API accepts only a `Sale Invoice` and a `Debit Note`. By law, a supplier's debit note *raises* the value of a sale (rules 20 and 21). A return lowers it. It is documented by the registered buyer's own debit note or, for an unregistered buyer, by your credit note.

`Returns` on the FBR tab of the Company therefore has three choices:

| Choice | What happens |
| --- | --- |
| `Do Not Post` (default) | Returns stay in ERPNext. `FBR Invoice Status` lists them as `Return, Not Sent`. |
| `Post as Debit Note` | Returns go to FBR as a `Debit Note`. |
| `Post as Credit Note` | Returns go to FBR as a `Credit Note`. This is not in the published API. |

Ask PRAL, your licensed integrator or your tax adviser before you choose one of the last two.

ERPNext's own debit notes, with `Is Rate Adjustment Entry (Debit Note)` ticked, are always sent as a `Debit Note`.

A note that goes to FBR needs the original invoice in `Return Against`, the FBR Invoice Number of that invoice, and a `Reason for Note`. FBR rejects notes more than 180 days after the original.

Both kinds of notes show the value and the tax of the original invoice, of the note, and what is left (rule 21). They have a line for the signature and seal. Print them twice: the buyer gets the original and you keep the duplicate.

### Goods you send back to a supplier

If you are registered, you issue a debit note for goods you return (rule 20). In ERPNext this is a return of the Purchase Invoice:

1. On the Purchase Invoice, use `Create > Return / Debit Note` and enter the quantities you return.
2. Choose the `Reason for Note` and submit.
3. Print it with the format `FBR Debit Note`, sign and stamp it, and send it to the supplier.

If the supplier has given you a credit note for it, enter its number in `Supplier Invoice No`.

## Correcting an invoice FBR has accepted

FBR has no API for this. The correction is made in FBR's portal first and then recorded here:

1. **In FBR's portal**, cancel the invoice or edit its items. This is possible for 72 hours after it was generated, or until the end of the month if that is earlier. Afterwards, apply in IRIS for the Commissioner's approval.
2. **On the invoice**, use `FBR > Record FBR Correction`. Choose `Edited` if only some items were cancelled, and enter the value that was corrected. After 72 hours you also need the approval reference.
3. **Cancel the invoice** in ERPNext. This is not possible before step 2.
4. **If it was edited** at FBR, amend it and enter the details as they are at FBR now. The amended invoice keeps the FBR Invoice Number and is not sent again. Date and customer cannot change.

FBR lets each item be edited once. An invoice that was edited can no longer be cancelled.

**If the invoice is already cancelled in ERPNext:** this happens when FBR was switched off for the Company at that time. FBR still counts the invoice as a sale, so the dashboard points it out, and the amended invoice is not sent. Do steps 1 and 2 with the cancelled invoice. After `Cancelled`, send the amended one with `FBR > Post to FBR`. After `Edited`, it gets the FBR Invoice Number of the original.

**The monthly limit:** corrections may not exceed 10% of last month's sales. The dashboard, the dialog and `FBR Invoice Status` show how much is left. This is an estimate from the records in ERPNext, so it warns you but blocks nothing. FBR's portal decides. Corrections approved by the Commissioner do not count.

## Goods between your own premises

If you bring goods from your factory to your own warehouse, you sell nothing, so there is no digital invoice. Since September 2026, a Stock Transfer Note has to go with them (Sales Tax General Order 25 of 2026). At a check on the road or in an audit, goods with neither of the two count as a sale without an invoice.

1. **Write the `Stock Entry`** with the type `Material Transfer` as usual. If the two warehouses have different addresses, the app reminds you of the note when you submit it.
2. **Use `Create > Stock Transfer Note`** on it, before the goods leave. The goods, their cost and both addresses are filled in.
3. **Enter the vehicle and the CNIC of the driver**, and submit the note.
4. **Click `Print Note`.** One copy goes with the goods, and one stays at each end.
5. **When the goods have arrived**, the warehouse opens the note, clicks `Acknowledge Receipt` and enters what it has got.

![A Stock Transfer Note of a made-up company](images/stock-transfer-note.png)

**Once a month**, compare the notes with your books, as the order asks for. The `FBR Stock Transfer Register` does this. `What to Do` shows goods that went without a note, notes without a Stock Entry, goods that were not acknowledged after 7 days, and differences. If goods left without a note in the last 7 days, the FBR Dashboard says so as well.

Good to know:
- **Several lorries for one Stock Entry** each need a note of their own. The next one starts with what is left.
- **Addresses:** the app compares those of the warehouses. Enter them on the `Warehouse`, or on the group it is in. The register names warehouses that have none.
- **If the other premises have an STRN of their own**, this is a sale: it needs a digital invoice with sales tax. The same goes for goods for another Company.
- The notes have to be kept for six years, so they cannot be deleted before. Cancelled ones stay too, because the numbers must have no gaps.

## Tax Deadlines

The app keeps a list of what is due, and reminds you in time. It is off at first. Somebody who may edit the Company turns it on with `Remind of Tax Deadlines` on its [FBR tab](administration.md#tax-deadlines).

The FBR Dashboard shows what comes next. The whole list is under `Tax Return` > `Tax Deadline`, where you can also change to the calendar.

![The list of tax deadlines of a made-up company](images/tax-deadlines.png)

| What is due | When |
| --- | --- |
| Sales of a month and its debit and credit notes (Annex-C and Annex-I) | submit by the 10th of the next month, before the return itself (rule 18(3) of the Sales Tax Rules). Your customers claim their input tax with this data. |
| Sales tax of a month | pay by the 15th, file by the 18th of the next month (rule 18) |
| Sales tax on services, for a province | usually the same days |
| Withheld income tax | deposit within 7 days after the week ends on Sunday (rule 43 of the Income Tax Rules) |
| Withholding statement of a quarter | by the 20th of the next month (section 165 of the Income Tax Ordinance) |
| Advance income tax of a quarter | companies and AOPs by 25 September, 25 December, 25 March and 15 June. Individuals by the 15th of these months (section 147). |
| Income tax return | by 31 December for companies whose tax year ends from January to June, by 30 September for everybody else (section 118) |

**When something is done**, open it and click `Mark as Done`. You can enter the number of the challan (CPR) or the acknowledgement and the amount. To keep the receipt, attach it to the entry. If it does not apply to you, click `Not Needed`. `Show the Figures` opens the report with the amounts, and `Open the Return` the [sales tax return](#the-sales-tax-return) of that month. Once you mark that return as filed and paid, its entries here are done.

**If FBR extends a date**, change the `Due Date`.

**For anything else** that is due, such as EOBI or professional tax, add a `Tax Deadline` with `What Is Due` = `Other`.

The people in charge are reminded some days before, on the day itself, on the day after, and then every week until it is done.

Good to know:
- Withheld income tax has no entry in the list, because it depends on your payments. It appears on the dashboard and in the reminders as long as [no deposit](#tax-you-withhold) was entered for a week. Weeks more than a month ago are added up in one line.
- **Provinces have dates of their own for some services.** Ask your tax adviser, and change the date.
- Nothing is filed or paid by this. You do that in IRIS and at your bank.

## Before the sales tax return

FBR fills in the sales of your return (Annexure-C) from the invoices it has, and matches your purchases with what your suppliers have reported. What is missing on either side has to be found before you file.

The FBR Dashboard has a card `Sales Tax Return` for last month, which shows what is done and what is still open:

| It checks | More about it |
| --- | --- |
| whether FBR has all sales of the month | [The FBR Dashboard](#the-fbr-dashboard) |
| whether the month is closed, and balanced | [Closings](#closings) |
| whether sales and purchases match FBR's own lists | [Comparing with FBR's list](#comparing-with-fbrs-list) |
| whether something on a purchase could cost you its input tax | [Purchases and input tax](#purchases-and-input-tax) |
| whether imports and exports of goods have their papers from the customs | [Goods declarations](#goods-declarations) |

It also shows the [sales tax you have withheld](#sales-tax-you-withhold) from suppliers, which you pay with this return, and whether [the return itself](#the-sales-tax-return) has been calculated and filed.

The card changes nothing at FBR and does not file the return.

## The sales tax return

An `FBR Sales Tax Return` works out the return of a month from your invoices. It has the rows of form STR-7 as FBR has replaced it in November 2026 (SRO 2271(I)/2026), so you see beforehand what you have to pay, and can compare it with what FBR's portal calculates. FBR takes the return only on its portal. The app does not file it.

![The sales tax return of a made-up company](images/sales-tax-return.png)

1. **Create it** under `Tax Return` > `FBR Sales Tax Return`. Choose the month and save.
2. **Go through `To Check`.** It lists what is still open: invoices that FBR does not have, purchases that are missing in FBR's list, input tax that was left out, and tax that ERPNext cannot put into a row by itself.
3. **Complete what ERPNext cannot know:**

| Field | What to enter |
| --- | --- |
| `Credit Brought Forward` | Row 6. It comes from the return of the month before. Enter it yourself the first time. |
| `Claim Sales Tax on Services` | Tick it if you claim the provincial sales tax on services you bought. The law allows it, except for services that FBR has excluded (section 2(14)(d) of the Sales Tax Act). |
| `Limit on Input Tax` | How much of the output tax you can set off: usually 90% (section 8B). SRO 1190(I)/2019 has other limits, such as 95% for wholesalers of yarn. |
| `No Limit on Input Tax` | Tick it if the same SRO excludes you from the limit, as it does with several sectors. |
| `Refund Claimed` | Row 29 |
| `Arrears` | What you owe for earlier months, with default surcharge and penalties. For sales tax it goes to row 23 and Annex-G, for excise duty (FED) to row 33 and Annex-E. |
| `Federal Excise Duty on Inputs` | Only if you make excisable goods: the FED that was paid on what they are made of (section 6 of the Federal Excise Act). It lowers what you pay in row 33. If you have paid more for goods that you exported than you owe, the rest is your drawback in row 31. |
| `Adjustments` | Everything else, by row. The amount is added to what the documents say. Enter a minus to take something off. Example: input tax that is not admissible (row 6a). |

4. **Add a statement if you need one.** `To Check` tells you if it is missing. `Create` on the return makes it for the same month:

| Statement | Who needs it | What it fills in |
| --- | --- | --- |
| [Stock statement](#the-stock-statement) | who sells exempt goods, imports goods with value addition tax, or claims a refund | rows 7 and 27, Annex-F and Annex-H |
| [Steel statement](#the-steel-statement) | steel makers, re-rollers and ship breakers | rows 19 and 20, 1a and 23c, Annex-K |

5. **Compare it with FBR's portal**, and submit it once the two agree. If invoices, goods declarations or statements were added since you saved it, click `Calculate Again`.
6. **File the return on the portal**, then click `Mark as Filed`. When it is paid, enter the date and the number of the challan (CPR). The [deadlines](#tax-deadlines) of this month are then done.
7. **`Create Journal Entry`** makes a draft that moves the month's sales tax from your tax accounts to the `Payable Account`. Check it before you submit it. The payment to FBR is then booked against that account.

**To revise a return**, cancel it and amend it. What was paid on the ones before is taken off.

**The figures behind it** are under `Show`: `Sales`, `Purchases`, [`Annexes`](#the-annexes) and the statements of the month.

Good to know:
- FBR has not explained the new columns `Gross Value` and `Taxable Value`. The app takes the value without sales tax as the gross value, and the part of it on which sales tax is charged as the taxable value.
- The tax on purchases from suppliers who are not registered is not claimed. If a [comparison](#comparing-with-fbrs-list) did not find a purchase in FBR's list, its tax is in row 7a, which takes it off again.
- If there is more credit than you can set off, the rest is carried forward in row 30. On FBR's form, rows 8 and 25 leave it open what happens to a part of it. Compare this row with the portal.
- Sales tax on services belongs to the return of the province. Only services in Islamabad are taxed by FBR.
- The sales tax on imports comes from your [goods declarations](#goods-declarations). Do not enter it as an adjustment as well.
- The [POS service fee](administration.md#pos-service-fee) is in row 35a. It is not part of the balance in row 37: you pay it on its own, to the account that FBR's form names.
- If you manufacture or import, and sell to distributors who are not registered and whose CNIC or NTN is not on the invoice, the input tax for these sales is not admissible (section 8(1)(m) of the Sales Tax Act). `To Check` tells you how much of your sales went to customers without a number. Ask your tax adviser whether this applies to you.
- Excise duty (FED) on your sales is in row 33, unless it is collected like sales tax. Then it is in row 9.
- The petroleum levy, the climate support levy and the NEV adoption levy are in rows 34, 34a and 34b. [How the app knows them](administration.md#levies)
- Not calculated, because FBR works them out in its own way: gas for CNG stations (row 14) and electricity for retailers (row 18). Their tax is in row 9. `To Check` tells you how much you have to move.
- The app does not know which purchases the law excludes. Ask your tax adviser before you file the first one.

## The annexes

A return is invalid if an annex that applies to you is not filled in (rule 18(1) of the Sales Tax Rules). The report `FBR Return Annexes` has all of them, with FBR's columns in FBR's order. Export one, for example to Excel, and compare it with the portal or copy it from there.

| Annex | What it lists | Good to know |
| --- | --- | --- |
| A | purchases in Pakistan | FBR fills it in from the invoices of your suppliers. The `Purchase Type` comes [from the row, the item or the tax](sale-types.md#purchase-types). |
| B | imports | from your [goods declarations](#goods-declarations) |
| C | sales in Pakistan | FBR fills it in from your digital invoices. Due by the 10th. |
| C1 | payments that customers in Pakistan have made for their invoices | with the number of the cheque or transfer. The bank is that of the `Party Bank Account` on the Payment Entry. |
| D | exports | from your goods declarations. Enter yourself what is admissible for a refund. |
| E | federal excise duty: what you have charged, what you owe, and your drawback | The arrears and the duty on inputs come from the [return](#the-sales-tax-return). |
| E1 | excise duty on natural gas (HS Code 2711.21) | Enter yourself where the well is. |
| F | value, sales tax and value addition tax that are carried forward | from your [stock statement](#the-stock-statement) |
| G | arrears of sales tax | from the return |
| H | what you have bought, and what it was used for | from your stock statement. FBR pays no refund without this annex, and takes it until 120 days after the return was due. |
| H1 | goods you have bought and sold, by HS Code | for commercial importers, distributors and wholesalers (rule 14(1)) |
| I | debit and credit notes, with the original and the revised amounts | Due by the 10th, like Annex-C. |
| J | goods you have made and sold, by item | for manufacturers (rule 14(1)) |
| K | electricity, production and supplies of steel makers. Part B is for ship breakers, and `Ships` lists what they are breaking. | from your [steel statement](#the-steel-statement) |
| L | petroleum products with the petroleum levy and the climate support levy, in liters | for sales with one of the levies or the sale type `Petroleum Products` |
| P | services on which FBR charges sales tax or FED, by province | FBR divides the tax among the provinces by it. |

**F, H and K** are about one month: the one in which the period of the report ends. They also show a statement that is still a draft.

**H1 and J** come from the stock ledger. All values are what the goods have cost, not what you have sold them for, because FBR calculates the closing balance from the other columns. If the stock has changed in other ways too, for example by a `Stock Reconciliation`, this is in the last two columns. They are not on FBR's form, and FBR's closing balance is then not that of your books. An item is in Annex-J as soon as you have made it once.

What only the portal knows stays empty.

## The stock statement

FBR wants to know what has become of the goods you have bought: how much was used for taxable, exempt and zero-rated sales, and how much is left. An `FBR Stock Statement` works this out for a month. Three things in the return depend on it:

- **Row 7:** input tax on what you have used for exempt sales cannot be claimed (rule 25 of the Sales Tax Rules).
- **Row 27:** value addition tax on imports is not refunded. What is left of it is carried forward.
- **Annex-H,** without which FBR pays no refund.

![The stock statement of a made-up company](images/stock-statement.png)

1. **Create it** under `Tax Return` > `FBR Stock Statement`, or with `Create` > `Stock Statement` on the return. Choose the month and save. The app fills it in.
2. **Go through `To Check`**, and through the rows. Change the quantities if something was used in another way. Value and tax follow when you save.
3. **Submit it.** Then click `Calculate Again` on the return.

How the app fills it in:

| | Where it comes from |
| --- | --- |
| What was there | From the statement of the month before. In the first one it is an estimate: what was in stock, at the value and tax of your last purchases within 12 months. Compare it with the last Annex-F or Annex-H that you have filed. |
| What came in | The same purchases and imports as in rows 1, 3 and 4 of the return |
| What is left | What the stock ledger has at the end of the month. The rest was used. Services, and items that you do not keep in stock, are used at once. |
| What it was used for | How the item itself was sold in this month, or the goods that were made of it. If that does not tell, for example for electricity, the value of all your sales decides. |
| `Item Type` | A suggestion, by the HS Code and by how you use the item. The next statement takes over what you choose. |

Good to know:
- What was made of a material comes from Stock Entries (`Manufacture`, `Repack` and `Material Consumption for Manufacture`) and from Subcontracting Receipts.
- If you have bought the same item in Pakistan and abroad, it has two rows. Open a row, and `Origin` tells you which one it is. Nobody can tell which of them was used, so both are used in equal parts.
- `Fill In Again` replaces all rows. Do this if purchases were added later. The statement tells you if that has happened.
- If you claim a refund, the return tells you if FBR will pay less: only the input tax of what was used counts, less your output tax.

## The steel statement

For steel makers and ship breakers, the law fixes how much they must have produced at least (Thirteenth Schedule to the Sales Tax Act). If they have supplied less, they owe the tax on the difference as well. An `FBR Steel Statement` works this out for a month, for rows 19 and 20 of the return and for Annex-K.

![The steel statement of a made-up steel maker](images/steel-statement.png)

1. **Create it** under `Tax Return` > `FBR Steel Statement`, or with `Create` > `Steel Statement` on the return. Choose the month and save. The app fills in your supplies.
2. **`Meters`:** enter the units that each electricity meter has counted. Tick `Own Generation` for your own generators. From the electricity bill, enter the additional sales tax.
3. **`Retail Price of Steel Bars`:** enter the average of the six cities that the Pakistan Bureau of Statistics publishes. The minimum values follow from it (SRO 2402(I)/2025).
4. **`Supplies in Pakistan`:** check the product and the quantity in metric tons of each row.
5. **`Ships under Breakage`:** the app adds ships from your [goods declarations](#goods-declarations) (HS Code 8908). Enter how many months it takes to break each of them.
6. **Submit it.** Then click `Calculate Again` on the return.

What counts:

| | |
| --- | --- |
| Billets and ingots | one metric ton for every 700 units of electricity |
| Bars and other long profiles | one metric ton for every 110 units, or 810 if you make the billets yourself |
| Ships | 85% of the weight (LDT), in equal parts for the months that breaking takes |
| Value of a supply | what you have charged, but at least the minimum value |

**If you generate electricity yourself**, you owe Rs 35 for each unit that you use for steel (SRO 1245(I)/2026). This is an advance on your sales tax:

1. The statement tells you how much it is. Pay it by the 5th of the next month, with the special PSID that FBR has for it (STGO 31 of 2026). Book the payment to the `Payable Account` of your return.
2. Enter the CPR No on the statement. You can also do that after you have submitted it.
3. Only then does the return have this tax: in row 23c, and as input tax in row 1a. It is a part of the balance in row 37. `To Check` tells you that you have paid it already.

If another rate applies to you, change `Sales Tax per Unit of Own Generation`. For those who only re-roll steel, FBR's notification has a rate of Rs 30 as well. Ask your tax adviser which one counts for own generation.

Good to know:
- What you have paid on the minimum production comes back in a later month with more supplies, but only within the same financial year. The app carries it forward from one statement to the next.
- Your supplies come from invoices with the sale types `Steel melting and re-rolling` and `Ship breaking`. Their tax is in row 9. Annex-C does not have exports, so they are left out here too.
- If an item is not sold by weight, give it a conversion factor for `Kg` or `Tonne` in its `UOMs` table. Otherwise, enter the quantity yourself.
- If you have charged less than the minimum value, `To Check` tells you how much sales tax is missing on the invoices.
- The additional tax on your electricity bill is part of the purchase in row 1. The app moves it to row 1a.

## Purchases and input tax

You can only claim the sales tax on a purchase if the supplier has reported the same invoice to FBR. Since July 2026, input tax that FBR's system cannot match costs a penalty of 20% on top of the tax (section 33 of the Sales Tax Act, serial 30).

**When you enter a Purchase Invoice**, fill in `Supplier's FBR Invoice Number`. Click into the field and scan the QR code on the supplier's invoice, or type the number below it. You can also add it after submitting. The app warns you if the number belongs to another NTN than the supplier's, or is on another purchase already. It never stops a purchase.

**FBR also wants to know what kind of purchase it is**, in the same words as for sales. The app sees it by the item and the tax. If a purchase is something else, open its row and choose the `Purchase Type` under `Sales Tax Return`. You can do that after submitting, too. [How the app decides](sale-types.md#purchase-types)

**Before you file**, open the report `FBR Input Tax Report`. It lists the purchases with the taxes on them. Tick `Only Invoices to Check` to see those with a problem:

| What it finds | Rule |
| --- | --- |
| No FBR Invoice Number, one of somebody else, or one that is used twice | section 7 |
| Supplier without an NTN or CNIC, not registered, or not on the Active Taxpayers List | sections 7 and 21A |
| Supplier Invoice No is missing, or the invoice is older than six tax periods | section 7 |
| More than Rs 50,000 a month from one supplier, but paid in cash or not paid within 180 days | section 73 |
| FBR's list does not have the invoice, or has another amount | [Comparison](#comparing-with-fbrs-list) |

Good to know:
- `Sales Tax on Services` is provincial and has its own column. You can claim it in FBR's return, except for the services that FBR has excluded (section 2(14)(d)). In the [return](#the-sales-tax-return), you decide that with `Claim Sales Tax on Services`.
- Tax with the category `Valuation and Total` becomes part of the value of stock and assets, so it is not listed for them.
- Tax that you book to an expense account counts as not claimed and is left out.
- Imports have a [goods declaration](#goods-declarations) instead of an FBR Invoice Number, so none is asked for.
- The report cannot know whether the law lets you claim the tax on a purchase at all. Section 8 lists what is excluded. For steel makers, makers of ghee and cooking oil, and exporters of textiles, carpets, leather, surgical or sports goods, FBR also has lists of HS Codes without input tax (STGO 12 of 2022 and STGO 09 of 2023, with their additions). Ask your tax adviser.

## Goods declarations

The sales tax on imports is paid at the customs and not to the supplier. So it is on the goods declaration (GD), and not on the invoice. An `FBR Goods Declaration` is the copy of it for your books and your return.

**Imports**

1. Enter the Purchase Invoice of the supplier abroad **without sales tax** and submit it. The app sees by the `Country` of the Supplier that it is an import.
2. On this invoice, use `Create > Goods Declaration`. Take the number, the dates and the amounts from the papers of the customs. The value that they have assessed counts, even if it is not the price on the invoice.
3. Submit it, and use `Create > Journal Entry` for what was paid at the customs. Choose under `Paid From` your bank, or what you owe to your clearing agent. The next declaration takes over all accounts.
4. Use `Create > Landed Cost Voucher` if the goods are in stock. It adds the customs duties, FED and other charges to their value.

![The goods declaration of a made-up import: three items with duties and taxes](images/goods-declaration.png)

**Exports:** on the Sales Invoice, use `Create > Goods Declaration`, and enter what was declared in rupees.

What happens with them:

| | In the return | In the annexes |
| --- | --- | --- |
| Imports | The sales tax and the value addition tax are input tax in row 3, or in row 4 if `Fixed Asset` is ticked for the goods. | Annex-B |
| Exports | The sale is in row 11, even if the customer has no address abroad. Without a declaration, the address decides, or without one the currency. | Annex-D |

Good to know:
- `Posting Date` decides in which month the tax is claimed. If you leave it blank, it is the day on which you paid at the customs.
- An invoice can have several declarations, and a declaration several invoices.
- FBR does not refund value addition tax. A [stock statement](#the-stock-statement) works out how much of it you carry forward.
- The income tax paid at the customs (section 148) goes to an account of its own. You need it for your income tax return.
- The [FBR Dashboard](#before-the-sales-tax-return) and the return show how many imports and exports of the month have no declaration yet. The return also names those that are not booked.
- A declaration can only be cancelled after its Journal Entry.

## Comparing with FBR's list

FBR has no interface that tells ERPNext which invoices it has. But you can download the list from its portal and compare it here.

1. In FBR's portal, open the Invoice Dashboard, search for the invoices of the month and download the list.
2. In ERPNext, create an `FBR Comparison`. Choose `Sales` or `Purchases`, check the period, attach the file and save.
3. Go through the table. It says what to do about each difference:

| Difference | What it usually means |
| --- | --- |
| `Only at FBR` | The answer to a sale got lost, a sale was reported twice, or a purchase was not entered yet. |
| `Only in ERPNext` | A supplier has not reported the invoice. Ask for it before you claim the tax. |
| `Not Reported` | A sale of this period that has no FBR Invoice Number yet, so it cannot be in the list. |
| `Status Differs` | The invoice was cancelled or edited on one side only. |
| `Amount Differs` | The amounts are not the same, with or without taxes. |

![A comparison of purchases with made-up sample data: one invoice is missing in ERPNext, one at FBR, and one has another amount](images/fbr-comparison.png)

If an invoice in ERPNext fits a number that is only at FBR, `Enter Numbers` gives it that number. You see the list first, and nothing is sent to FBR. When you have corrected something, use `Compare Again`.

`Without FBR Invoice Number` counts all sales of the period that FBR should have but does not. For purchases, it counts invoices of suppliers with an NTN or CNIC on which nobody has entered the supplier's number.

To file the result with your tax return, print it with the format `FBR Comparison Report`.

The file can be Excel or CSV. It needs one row for each invoice or item and a column with the FBR Invoice Numbers. The app finds the columns for the amount and the status by their headings. If it takes the wrong ones, choose others under `Columns of the List` and save. FBR does not describe its file and may change it, so check the totals the first time.

## Tax you withhold

ERPNext calculates the income tax that you withhold from suppliers. The app adds the rates of Pakistan, chooses the one that applies, and prepares the statement and the certificates.

**1. Choose what you pay for.** On the Supplier, choose a `Tax Withholding Category`, for example `WHT 153(1)(b) Services`. If you buy different things from one supplier, choose it on the Tax tab of the Items as well. It comes before that of the supplier. If only the Items have one, tick `Consider for Tax Withholding` on the invoice yourself.

**2. Write the Purchase Invoice as usual.** The tax is taken from the amount with sales tax, as section 153 says, and rounded to rupees. The rate depends on two fields of the supplier:

| Field | Effect |
| --- | --- |
| `Supplier Type` | `Company` has the rate for companies, everything else that for individuals and AOPs. ERPNext takes every new supplier for a `Company`. The app warns you if it has a CNIC and no NTN, because then it is probably a person. |
| `Filer Status (Income Tax)` | `Non-Filer` has the higher rate. All others have the rate of filers. If the status is not known, the app says so: [ask FBR](#active-taxpayers-and-filers). |

Goods are taxed once you have bought for Rs 75,000 from a supplier in the financial year, services from Rs 30,000 on. The tax is then due on the earlier invoices as well, and ERPNext adds it by itself.

**3. Deposit the tax**, then click `Enter Deposit` in the report `FBR Withholding Statement` and enter the number of the challan (CPR). The app fills in the section, the days and the amount that have no deposit yet. One deposit is enough for everything under one section in a week or month. If it was too low, enter a second one for the same days. FBR wants the tax within 7 days after the week ends on Sunday (rule 43), and the app can [remind you](#tax-deadlines).

**4. File the statement.** FBR wants it for every quarter until the 20th of the next month, also if nothing was withheld (section 165). The same report has the figures for it. `What to Check` shows what is missing: the NTN or CNIC, a deposit that is late or too low, or a non-filer who was taxed at the rate of filers.

**5. Give out the certificates.** In the report, click `Create Certificates`. Each supplier gets a draft for each section. Check them, submit and print them. By law, a supplier gets the certificate with the payment. If not, it is due within 15 days after the financial year, or within 7 days if the supplier asks for it (section 164, rule 42). A certificate can only be submitted when the tax is deposited, because it confirms this. If you enter an invoice of the period later, `Create Certificates` tells you which certificate does not have it.

Good to know:
- **ERPNext withholds with the invoice, not with the payment.** The law asks for the tax when you pay. If you pay in another month, enter the deposit for the period in which ERPNext has withheld.
- **Advances:** on the Payment Entry, tick `Consider for Tax Withholding` and choose the category. The later invoice only withholds the rest.
- **Supplier with a reduced rate or an exemption:** enter FBR's certificate as `Lower Deduction Certificate`. ERPNext then uses its rate up to its limit.
- **Rent to a person or an AOP** has a rate that rises with the amount, which ERPNext cannot calculate. Enter this tax as a deduction in the taxes table. It is not in the statement and not on a certificate.
- **No tax to withhold:** leave the category blank, for example for importers who sell the goods as they were imported.
- **Advance tax from customers** (sections 236G and 236H) works in the same way with the categories `WHT 236G` and `WHT 236H` on the Customer. It is added to the invoice and is not sent to FBR with it.

![The withholding statement of a made-up company: two entries need attention](images/withholding-statement.png)

## Sales Tax You Withhold

If you buy taxable goods from a supplier who is not on FBR's Active Taxpayers List, you keep back 5% of their value and pay it to FBR yourself, with your sales tax return (section 3(7) and the Eleventh Schedule of the Sales Tax Act). Since the Finance Act, 2026 this applies to individuals and AOPs as well as companies.

It starts when an administrator ticks `Withhold Sales Tax from Suppliers` on the [FBR tab of the Company](administration.md#sales-tax-withheld-from-suppliers).

**1. Write the Purchase Invoice as usual.** If the `Sales Tax Status` of the supplier is not `Active`, a row in the taxes table takes off 5% of the value of the goods. If the supplier has no NTN, CNIC or STN, the same happens. If there is a number but no status yet, the app keeps nothing back and tells you to [ask FBR](#active-taxpayers-and-filers).

**2. Change it if you have to**, with `Withhold Sales Tax` on the FBR tab of the invoice:

| Choice | For |
| --- | --- |
| Blank | what the app finds out by itself, as above |
| `5% of the Value` | goods that the app does not recognize as taxable |
| `Whole Sales Tax` | advertisements. Also cane molasses, and all goods that government bodies buy, if the supplier is not active. |
| `80% of the Sales Tax` | coal, crushed stone, silica, waste paper and plastic waste. Also lead, if you make batteries, and gypsum and limestone, if you make cement. |
| `1/5 of the Sales Tax` | government bodies and companies that are not registered for sales tax, when they buy from active taxpayers |
| `1/10 of the Sales Tax` | the same, if the supplier is registered as a wholesaler, dealer or distributor |
| `Nothing` | when the law makes an exception, for example for importers who have paid the value addition tax on the goods |

**3. Give the supplier the certificate.** On the submitted invoice, use `View > Sales Tax Certificate`.

**4. Pay it with the return of the month** in which you bought the goods. If you are not registered for sales tax, use form STR-28. The FBR Dashboard shows the amount. For the single invoices, open `FBR Input Tax Report` and tick `Only with Sales Tax Withheld`.

Good to know:
- What you keep back is **not input tax**. You cannot claim it (rule 150ZZI of the Sales Tax Rules).
- The app leaves out what the Schedule leaves out, such as electricity, gas, petroleum products, cooking oil, telecommunication and 3rd Schedule goods, as well as exempt goods, services, and suppliers abroad. It goes by the `HS Code` and the `Sale Type` of the item.
- A return gives the supplier back the same share.
- Sales tax on services that you keep back belongs to the province, and has an account of its own.
- **Toll manufacturing** has a rule of its own that the app does not calculate. Enter this tax in the taxes table yourself, as a deduction with the type `Actual`. It is then not on the certificate and not in the report.
- The rules have many exceptions. Ask your tax adviser which apply to you.

## Tax that customers withhold from you

A customer who withholds tax pays less than the invoice says. On the draft of the Payment Entry, click `Tax Withheld by Customer`. Enter what is settled altogether and the rate or the amount of the tax. The app books the tax to `Income Tax Withheld by Customers` or `Sales Tax Withheld by Customers`, and the invoice is fully paid.

Do not choose a `Tax Withholding Category` for such a customer. It would add tax to your invoices.

Ask the customer for the certificate. You need it to claim the tax in your return.

## Preparing items and customers

The report `FBR Data Check` lists the items, customers and tax templates whose invoices FBR would reject, and what is missing. Tick rows and use `Fill In for Selected` to complete many at once. With the type `Sale Types`, it finds items that the law names under another sale type than yours or that have none yet, and items with an SRO that has ended. With the type `Tax Templates`, it also finds tills at which nothing adds sales tax, and taxes on purchases that the input tax report does not count.

**New items get their data from the Item Group.** Enter `HS Code for New Items` and `Sale Type for New Items` there. A group without its own values uses those of the group above it. Items that exist already do not change: choose the `Item Group` as a filter in `FBR Data Check` and fill them in together.

**Items**, on the Tax tab:

| Field | When it is needed |
| --- | --- |
| `HS Code` and `Sale Type` | Always. Below the sale type, you see what it is for and what else to fill in. |
| `FBR Retail Price` | For [3rd Schedule goods](#3rd-schedule-goods): the retail price printed on them, without sales tax. |
| `SRO / Schedule No` and `SRO Item Serial No` | For goods and services with a rate of their own, and for exempt and zero-rated goods. The text below the sale type says whether you need them. |
| `FBR Rate` | Only if the rate is not a plain percentage, such as `18% along with rupees 60 per kilogram`. |
| `FED SRO / Schedule No` and `FED SRO Item Serial No` | For goods and services with excise duty. They are printed on the invoice. |

Two entries in the `FBR` menu of the item help you:
- `Find Sale Type` searches the law for the HS Code and the name of the item, and fills in the sale type and the SRO. [How it works](sale-types.md#finding-the-right-sale-type)
- `Rate and SRO` asks FBR which rates and SROs it accepts for the sale type. For a single sale, use it on the [invoice](#sales-invoices).

**Customers:**

| Field | When it is needed |
| --- | --- |
| `Province` | Always. |
| `Tax ID` or `NTN`, and an address | For registered buyers. |
| `CNIC` | For buyers who are not registered, if you have it, and for sole proprietors: FBR may [know them](#active-taxpayers-and-filers) only by it. The Sales Tax Act (section 23) asks for it when a manufacturer or importer supplies a distributor. |
| `STN` | The Sales Tax Registration Number (STRN), if there is one. It is printed, but not sent to FBR. |
| `FBR Registration` | Only for special cases. The app asks FBR whether a buyer is registered, and uses this field when FBR does not answer. |

**Units:** if FBR has another name for a unit, enter it in `FBR UOM` on the UOM.

## Active taxpayers and filers

FBR has two Active Taxpayers Lists (ATL), one for sales tax and one for income tax. The app asks FBR about sales tax and concludes from the answer who is a filer:

| FBR's answer | `Sales Tax Status` | `Filer Status (Income Tax)` |
| --- | --- | --- |
| Registered and active | `Active` | `Filer`. By law, only those who have filed their income tax return are active for sales tax (section 2(1A) of the Sales Tax Act). |
| Registered, not active | `Inactive` | `Likely Non-Filer`. The reason can also be missing sales tax returns, a missing withholding statement or a suspended registration. |
| Not registered | `Not Registered` | Blank: not known. Many who file their income tax return need not register for sales tax. |

**Why it matters**

- **Sales tax:** further tax is usually due on sales to customers who are not active. The input tax on purchases from such suppliers is at risk.
- **Income tax:** [withholding tax](#tax-you-withhold) on payments to non-filers is usually twice as high. The app uses the higher rate only if the status is `Non-Filer`, never for a `Likely Non-Filer`. If you collect advance tax (sections 236G and 236H), non-filers pay more.

**If the filer status is `Likely Non-Filer` or blank, ask FBR by SMS** before you withhold more. Send this to 9966:

| For | Text |
| --- | --- |
| A person or sole proprietor | `ATL`, a space and the CNIC without dashes |
| A company or partnership (AOP) | `ATL`, a space and the NTN with its 7 digits |
| Taxpayers of Azad Jammu and Kashmir | `AJKATL` instead of `ATL`. They have a list of their own. |

Then enter the answer as `Filer Status (Income Tax)`. The app adds the date of today as `Filer Status Entered On`. What you enter stays, whatever FBR answers about sales tax. After 90 days, the app reminds you to ask again. If the answer is the same, just change the date. To hand it back to the app, clear the field.

If you must prove why you withheld less, keep FBR's SMS. A conclusion of the app is no proof.

**Enter all numbers you know.** FBR may know a sole proprietor by the CNIC although you have the NTN. On customers, the fields are under `Compliance Details`, on suppliers on the Tax tab. The app writes a CNIC as `35202-1234567-1` by itself and tells you if digits are missing.

**To check somebody now**, use `Actions > Check Taxpayer Status` on the form. FBR is asked about the NTN, the CNIC and the STN, and you see each answer:

![The answers about a made-up customer: FBR knows the CNIC, but not the NTN that invoices are sent with](images/taxpayer-status.png)

- Next to `Income Tax`, you see whether the status was concluded or entered by hand.
- `FBR Registration` of a customer becomes what FBR says about the number that invoices carry. If FBR knows the customer by another number, the app tells you which one to enter as `Tax ID`.
- FBR does not say whether it can be asked with an STN. So a `yes` counts, and a `no` for the STN alone is shown in gray and changes nothing.
- For many at once, tick them in the list, or in the report `FBR Taxpayer Status`.

Without your doing anything, the app asks FBR when you save a new number, and about everybody once a week. This needs a Company in `Production` mode. If a status changes, the history of the customer or supplier says when.

**`FBR Taxpayer Status`** lists all customers or suppliers. Tick `Only to Check` to see those with something to do.

## What is reported

Amounts are reported in the currency of the Company.

| On the invoice | How it is reported |
| --- | --- |
| Sales tax, further tax, extra tax | Under its own name. The `FBR Tax Type` of the tax account decides. If that is blank, the name of the account does. |
| Sales tax on services | As sales tax, because FBR's interface has one field for both. |
| Excise duty (FED) in sales tax mode | As sales tax. |
| Other excise duty | As FED. |
| Sales tax that the customer withholds | As withheld, if it is the whole sales tax. FBR accepts no part of it, so then it is told nothing. The print shows the amount. |
| Sales tax charged on the value with FED | As it is on the invoice. Use `Validate with FBR` before you send the first one. |
| Freight, the POS service fee and other charges without sales tax | Not at all. The print lists them below FBR's figures. |
| Discount on an item | Without sales tax, on that item. |
| Discount on the whole invoice | Without sales tax, divided among the items. |

An invoice that FBR has accepted is printed exactly as it was sent, even if the item or the customer changes later.

## 3rd Schedule goods

Soap, soft drinks, cement in retail packing and the other goods of the [3rd Schedule](sale-types.md#the-library-of-provisions) are taxed on the retail price printed on them, whatever your customer pays (section 3 of the Sales Tax Act).

1. On the item, choose the `Sale Type` for 3rd Schedule goods and enter the `FBR Retail Price`. This is the printed price of one stock unit, without sales tax.
2. Write the invoice as usual. The `Type` of the sales tax changes to `On Retail Price` by itself. Other goods on the same invoice are still taxed on their value.

Good to know:
- Quotations, Sales Orders and Delivery Notes calculate the tax in the same way.
- Every row keeps its own `FBR Retail Price`. A new price on the item is used for new rows only.
- A return gives back the tax that was charged on its original.
- `Retail Value` in the `FBR Sales Tax Report` is the amount the tax is charged on.
- This needs ERPNext 16.33 or newer. On older versions, you [enter the tax by hand](administration.md#tax-on-the-retail-price).

## Free items

FBR accepts no items without a value. What you give away is therefore handled like this:

| You give away | What happens |
| --- | --- |
| More of an item that the customer also pays for | FBR gets one item with the whole quantity. |
| Another item | It is not reported. The print shows it as `Free of charge`. |
| 3rd Schedule goods the customer does not pay for at all | They are taxed even if they are free, so the invoice needs a small price for them. In a Pricing Rule, this is the `Free Item Rate`. |

If nothing on an invoice has a value, it is not sent and shows `No Value`.

Sales tax can be due on goods you give away, even though the app charges none. Ask your tax adviser if you do this often.

## Printing

All prints of the app have the same design. At the top is the company, with its logo, address, phone, NTN and STRN. The QR code next to it holds the details of the document as plain text. What belongs to FBR is at the bottom.

An administrator [chooses once](administration.md#printing) which formats are used. In the print view you can always pick another one.

**With FBR's data.** Their names begin with `FBR`.

| Print format | For |
| --- | --- |
| `FBR Sales Invoice` | Sales Invoices, credit notes and debit notes to customers |
| `FBR Receipt` | sales at the till, on 80 mm paper |
| `FBR Sales Receipt` | the same receipt, if your till creates Sales Invoices instead of POS Invoices |
| `FBR POS Invoice` | sales at the till, on A4 paper |
| `FBR Debit Note` | [goods you send back](#goods-you-send-back-to-a-supplier) to a supplier |
| `FBR Comparison Report` | a [comparison with FBR's list](#comparing-with-fbrs-list) |
| `FBR Closing Report` | a [closing](#closings) |
| `FBR Sales Tax Return` | the [sales tax return](#the-sales-tax-return) of a month, for approval and for your files |
| `FBR Withholding Certificate` | a certificate of the [income tax you have withheld](#tax-you-withhold) |
| `FBR Sales Tax Certificate` | a certificate of the [sales tax you have withheld](#sales-tax-you-withhold), from the Purchase Invoice |
| `FBR Stock Transfer Note` | [goods between your own premises](#goods-between-your-own-premises), with the particulars that FBR's order prescribes |
| `FBR Failure Report` | the [24-hour report](#failures-and-the-24-hour-report) |
| `FBR Software Declaration` | your [licensed integrator](administration.md#licensed-integrator): which software you use, and your signature that no sales are kept from FBR |
| `FBR Signboard` | the sign that has to be displayed at each [outlet](administration.md#outlets-signboard-and-camera) |

![A sales invoice and a receipt of a made-up company](images/fbr-prints.png)

The first four have the particulars of rule 150R(13), FBR's logo and FBR's own QR code of 1 x 1 inch. ERPNext's own formats do not.

**The papers around an invoice.** FBR has nothing to do with them, and their names begin with `Pak`.

| Print format | For |
| --- | --- |
| `Pak Quotation` | Quotations |
| `Pak Sales Order` | Sales Orders, with a line for the customer's signature |
| `Pak Delivery Challan` | Delivery Notes. It shows transporter, vehicle, driver, bilty, serial numbers and batches, but no prices. |
| `Pak Purchase Order` | Purchase Orders |
| `Pak Payment Receipt` | Payment Entries: a receipt for money you get, a voucher for money you pay or move |

![A quotation, a delivery challan, a payment receipt and a debit note of a made-up company](images/pak-documents.png)

A receipt also shows [tax that the customer has withheld](#tax-that-customers-withhold-from-you), and a voucher the tax that you have withheld.

| The print says | Because |
| --- | --- |
| `ISSUED IN OFFLINE MODE` | FBR has not accepted the invoice yet. Print it again once it has. |
| `DRAFT - NOT A TAX INVOICE` | The invoice is not submitted yet. |
| `SANDBOX TEST - NOT A TAX INVOICE` | Only FBR's test system has it. |

## Reports

| Report | What it shows |
| --- | --- |
| `FBR Invoice Status` | Every invoice with its status at FBR, its number, how long it has been waiting, and why. Tick invoices and click `Post Selected to FBR` to send them. Filter by `POS Profile` to see one till, or tick `Only What FBR Does Not Have`. |
| `FBR Sales Tax Report` | Sales and taxes by item, for the monthly return. Choose `Goods` under `Sales Tax On` for the return to FBR. Choose `Services` and a province for the return to its authority. The `Layout` `Annex-C` has the columns of [FBR's annex](#the-sales-tax-return). |
| `FBR Input Tax Report` | Purchases with the taxes on them, and what could keep FBR from accepting the [input tax](#purchases-and-input-tax). The `Layout` `Annex-A` has the columns of [FBR's annex](#the-sales-tax-return). |
| `FBR Return Annexes` | The [annexes](#the-annexes) of the sales tax return, with the columns of FBR's forms. |
| `FBR Stock Transfer Register` | [Goods between your own premises](#goods-between-your-own-premises): what the notes say, what the books say, and what has arrived. |
| `FBR Withholding Statement` | Income tax you have [withheld](#tax-you-withhold), with the deposits, for the quarterly statement. |
| `FBR Data Check` | Items, sale types, customers, tax templates and tills that need attention. |
| `FBR Taxpayer Status` | Customers or suppliers with their numbers, whether they are [active taxpayers and filers](#active-taxpayers-and-filers), and what to do about it. |

## Closings

FBR wants the sales of every day, week and month closed (rule 150R(4)(f)). The app does this every night for the day before, and for the week or month that ended with it, once the Company is in `Production` mode. If the server was off, it catches up on up to 62 days. If a night fails, the dashboard says so. You can also create an `FBR Closing` yourself when a period is over.

A closing shows the sales in ERPNext next to what FBR accepted. `To Check` lists:
- invoices without an FBR Invoice Number, rejected invoices and drafts
- invoices whose amounts differ from what FBR accepted
- advance payments without an invoice
- for weeks and months: days without a closing, and sales that changed after their day was closed

A closing is final, but it does not lock the period. Use ERPNext's accounting period settings for that. You still need the `POS Closing Entry` of each cashier's shift.

The closing of a day also seals its records. `Verify Records` shows whether any of them was changed or removed since. The closings of weeks and months check this for all their days.

## Failures and the 24-hour report

Failures, damage and tampering have to be reported to FBR and the Commissioner within 24 hours, with reasons and evidence (rule 150XA). Each case is an `FBR Incident`.

**The app creates these itself**, in `Production` mode only:

| Type | When |
| --- | --- |
| `Operational Failure` | FBR cannot be reached or refuses the token. It ends by itself when FBR answers again. The app asks every 15 minutes, also when nothing is sold. |
| `Inconsistent Data` | A closing finds an invoice whose amounts differ from what FBR accepted, that has no record, or that was cancelled only in ERPNext. |
| `Tampering` | Records sent to FBR were changed or removed after their day was closed, or cannot be decrypted. Restoring a backup or changing the encryption key also causes this, so look first. |

**Create one yourself** for what the app cannot see: broken equipment, damage, or a power failure that stopped the server.

**Then:**
1. Complete `Reason` and `Action Taken`, and attach photos or bills.
2. Use `Report > Send Report by Email`. Or print the `FBR Failure Report`, hand it in through [PRAL's support portal](https://dicrm.pral.com.pk) or by letter, and use `Report > Mark as Reported`.
3. If nothing has to be reported, use `No Report Needed` and say why.

The people in charge are alerted when it happens, and reminded 6 hours before the time is up.
