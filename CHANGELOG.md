# Changelog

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
