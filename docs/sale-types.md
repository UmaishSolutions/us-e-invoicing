# Sale Types, Schedules and SROs

For the people who set up items, and for those who prepare the sales tax return.

FBR wants a sale type for every item on an invoice. It decides which rates FBR accepts, and whether FBR also wants the SRO or schedule with its serial number. This page explains each sale type and the law behind it, how to find the right one, and how the app sends FBR's test cases.

- [Finding the right sale type](#finding-the-right-sale-type)
- [All sale types](#all-sale-types)
- [What the app checks](#what-the-app-checks)
- [Purchase types](#purchase-types)
- [The library of provisions](#the-library-of-provisions)
- [Sending FBR's test cases](#sending-fbrs-test-cases)
- [Which test cases FBR wants](#which-test-cases-fbr-wants)

The texts are as of December 2026: the Sales Tax Act and the Federal Excise Act as updated to 30 June 2026, and the SROs since then. They are short summaries to find your way. The law itself decides, and in doubt your tax adviser.

## Finding the right sale type

1. Open the item and click `FBR > Find Sale Type`. The app looks for the HS Code and the name of the item in its [library](#the-library-of-provisions).
2. Read what was found. The label says how sure it is:

   | Label | Meaning |
   | --- | --- |
   | `Names the HS Code` | The law lists exactly this HS Code, or its heading or chapter. |
   | `Usual for the HS Code` | The law describes the goods in words only. Such goods usually have this HS Code. |
   | `Similar Words` | Only the words are alike. |
   | `If Nothing Else Fits` | The standard rate of 18%. It is always the last one. |

3. Read the conditions. The same goods can be in two places: imported cosmetics are taxed at 25% under SRO 297(I)/2023, and cosmetics made in Pakistan on their retail price.
4. Click `Use`. It fills in the sale type, the SRO, the serial number and, where it is not a plain percentage, the rate in FBR's words. Save the item.
5. Choose an `Item Tax Template` with the rate of the provision. For 3rd Schedule goods, also enter the `FBR Retail Price`.

![Find Sale Type for a notebook computer: exempt if it is made in Pakistan, 10% if it is imported](images/find-sale-type.png)

Rows with the label `Federal Excise Duty` are about the duty, not the sales tax. `Use` then fills in `FED SRO / Schedule No` and its serial number, and the taxes of the invoice have to include the duty.

Below `Sale Type` on the item, you then see what the type is for, what to fill in, and the law. Below `SRO Item Serial No`, you see what the serial number says.

**FBR's own list** can be newer than the app. `FBR > Rate and SRO` on the item asks FBR which rates, SROs and serial numbers it accepts today for the sale type. If the two differ, use what FBR says.

**Many items at once:** open `FBR Data Check` and choose `Sale Types`. It lists the items whose HS Code the law names under another sale type or that have none yet, and those with an SRO that has ended. Tick rows and click `Fill In for Selected`. If all of them have the same provision, its values are there already: read its conditions, and correct them if you need to.

## All sale types

These are the 28 sale types with a test case of FBR. The names are FBR's own. FBR has one name for sales at the standard rate, so the app adds who the buyer is.

| Test case | Sale type | Rate | SRO / Schedule No |
| --- | --- | --- | --- |
| [SN001](#sn001-goods-at-standard-rate-default---registered-buyer) | Goods at standard rate (default) - Registered Buyer | 18% | – |
| [SN002](#sn002-goods-at-standard-rate-default---unregistered-buyer) | Goods at standard rate (default) - Unregistered Buyer | 18% and 4% further tax | – |
| [SN003](#sn003-steel-melting-and-re-rolling) | Steel melting and re-rolling | 18% | – |
| [SN004](#sn004-ship-breaking) | Ship breaking | 18% | – |
| [SN005](#sn005-goods-at-reduced-rate) | Goods at Reduced Rate | 1% to 16%, by serial number | `EIGHTH SCHEDULE Table 1` |
| [SN006](#sn006-exempt-goods) | Exempt goods | Exempt | `6th Schd Table I`, `II` or `III` |
| [SN007](#sn007-goods-at-zero-rate) | Goods at zero-rate | 0% | `5th Schedule`, `327(I)/2008` and others |
| [SN008](#sn008-3rd-schedule-goods) | 3rd Schedule Goods | 18% of the retail price | – |
| [SN009](#sn009-cotton-ginners) | Cotton ginners | 18% | – |
| [SN010](#sn010-telecommunication-services) | Telecommunication services | 19.5% | – |
| [SN011](#sn011-toll-manufacturing) | Toll Manufacturing | 18% | – |
| [SN012](#sn012-petroleum-products) | Petroleum Products | As FBR's list says on the day of the sale | as in FBR's list |
| [SN013](#sn013-electricity-supply-to-retailers) | Electricity Supply to Retailers | 5% up to Rs. 20,000 a month, 7.5% above | as in FBR's list |
| [SN014](#sn014-gas-to-cng-stations) | Gas to CNG stations | 18% of the notified value | – |
| [SN015](#sn015-mobile-phones) | Mobile Phones | 18%; 25% on the import of sets above US$ 500 | `NINTH SCHEDULE` |
| [SN016](#sn016-processingconversion-of-goods) | Processing/Conversion of Goods | 18% | – |
| [SN017](#sn017-goods-fed-in-st-mode) | Goods (FED in ST Mode) | Rs. 80 per litre of excise duty, and the sales tax | – |
| [SN018](#sn018-services-fed-in-st-mode) | Services (FED in ST Mode) | 16% for most | – |
| [SN019](#sn019-services) | Services | 15% for most; 5% or 0% for some | `ICTO TABLE I` or `II` |
| [SN020](#sn020-electric-vehicle) | Electric Vehicle | 1%; 12.5% for imported cars up to 50 kWh | `EIGHTH SCHEDULE Table 1` |
| [SN021](#sn021-cement-concrete-block) | Cement /Concrete Block | Rs. 2 to Rs. 10 per piece or square foot | – |
| [SN022](#sn022-potassium-chlorate) | Potassium Chlorate | 18% and Rs. 60 per kg | `EIGHTH SCHEDULE Table 1` |
| [SN023](#sn023-cng-sales) | CNG Sales | Rs. 200 per unit in FBR's list | `581(1)/2024` |
| [SN024](#sn024-goods-as-per-sro297i2023) | Goods as per SRO.297(I)/2023 | 25% | `297(I)/2023-Table-I` or `II` |
| [SN025](#sn025-non-adjustable-supplies) | Non-Adjustable Supplies | 1% | `EIGHTH SCHEDULE Table 1` |
| [SN026](#sn026-goods-at-standard-rate-default---end-consumer) | Goods at standard rate (default) - End Consumer | 18% | – |
| [SN027](#sn027-3rd-schedule-goods---end-consumer) | 3rd Schedule Goods - End Consumer | 18% of the retail price | – |
| [SN028](#sn028-goods-at-reduced-rate---end-consumer) | Goods at Reduced Rate - End Consumer | 1% to 16%, by serial number | `EIGHTH SCHEDULE Table 1` |

FBR has more sale types than these, such as `SIM`, `DTRE goods` or `Goods under SRO 649(I)/2013`. The app adds what FBR's list has when you click `Fetch from FBR` on `FBR E-Invoicing Setup`, and once a week. They are `Disabled` at first, so nobody can choose them by mistake. If you need one, take off the tick in its `FBR Sale Type`. These have no description, and FBR's test system has no test case for them. You can also tick `Disabled` in those of the 28 that you never use.

### Goods by their rate

#### SN001: Goods at standard rate (default) - Registered Buyer

Goods with the standard rate, sold to a buyer who is registered for sales tax. This is the usual type for goods that no schedule and no SRO names.

- **Buyer:** Registered
- **Rate:** 18%
- **What to fill in:** HS Code, unit and value. SRO and serial number stay empty. FBR has one name for this type and the one for unregistered buyers; the app sends it with the registration of the customer.
- **Law:** Sales Tax Act 1990, section 3(1)
- **Input tax:** A registered buyer can claim it.

#### SN002: Goods at standard rate (default) - Unregistered Buyer

Goods with the standard rate, sold to a buyer without a sales tax registration.

- **Buyer:** Not registered
- **Rate:** 18% and 4% further tax
- **What to fill in:** The CNIC or NTN of the buyer, and further tax in the tax template. SRO 648(I)/2013 lists the goods and buyers without further tax.
- **Law:** Sales Tax Act 1990, sections 3(1) and 3(1A); SRO 648(I)/2013
- **Input tax:** None for the buyer. Without the CNIC or NTN of an unregistered distributor on the invoice, the seller loses input tax too: section 8(1)(m).

#### SN005: Goods at Reduced Rate

Goods with a lower rate than 18%, which the Eighth Schedule names, such as tractors, animal feed, stationery, solar cells, second-hand clothing and imported laptops.

- **Buyer:** Registered or not
- **Rate:** 1% to 16%, by serial number
- **What to fill in:** The rate, "EIGHTH SCHEDULE Table 1" as SRO, and the serial number. Further tax on top for buyers who are not registered.
- **Law:** Sales Tax Act 1990, section 3(2)(aa) and Eighth Schedule
- **Input tax:** A registered buyer can claim it, except where the serial number says that no input tax can be set off, such as 78 (jewellery) and 82 (raw materials of medicines).

#### SN006: Exempt goods

Goods without sales tax, which the Sixth Schedule names, such as wheat, rice, vegetables, fruit, meat, seeds, fertilizers other than DAP, petrol and diesel.

- **Buyer:** Registered or not
- **Rate:** Exempt
- **What to fill in:** The table as SRO, such as "6th Schd Table I", and the serial number. Table I is for imports and supplies, Table II only for supplies in Pakistan, Table III only for imports. No sales tax and no further tax.
- **Law:** Sales Tax Act 1990, section 13 and Sixth Schedule
- **Input tax:** There is none. The seller cannot claim the input tax that belongs to exempt goods either: section 8(1)(a) and 8(2).

#### SN007: Goods at zero-rate

Goods taxed at 0%: exports, the goods of the Fifth Schedule, stores for ships and aircraft that leave Pakistan, and supplies to export oriented units.

- **Buyer:** Registered or not
- **Rate:** 0%
- **What to fill in:** The SRO or schedule, such as "5th Schedule" or "327(I)/2008", and the serial number. A buyer in Pakistan who is not registered still pays further tax, except on goods of the Fifth Schedule.
- **Law:** Sales Tax Act 1990, sections 4 and 49(2) and Fifth Schedule; SRO 327(I)/2008
- **Input tax:** There is none for the buyer. The seller keeps the input tax and can ask for a refund.

#### SN008: 3rd Schedule Goods

Consumer goods that are taxed on the retail price printed on the pack, such as soap, shampoo, cosmetics, tea, biscuits, cement in bags, paints, tyres and household appliances. The Third Schedule names them.

- **Buyer:** Registered or not
- **Rate:** 18% of the retail price
- **What to fill in:** The retail price on the Item, from which the app calculates the tax. SRO and serial number stay empty. No further tax.
- **Law:** Sales Tax Act 1990, sections 2(27) and 3(2)(a) and Third Schedule; SRO 648(I)/2013, serial 6
- **Input tax:** A registered buyer can claim it.

#### SN024: Goods as per SRO.297(I)/2023

Luxury goods: 36 kinds of imported goods, such as chocolates, cosmetics, pet food, furniture and ready-made vehicles, and cars from 1400 cc or above Rs. 4 million and double cabin pick-ups made in Pakistan.

- **Buyer:** Registered or not
- **Rate:** 25%
- **What to fill in:** "297(I)/2023-Table-I" for imported goods or "297(I)/2023-Table-II" for vehicles made in Pakistan as SRO, and the serial number. Not for goods of the Eighth Schedule.
- **Law:** Sales Tax Act 1990, section 3(2)(b); SRO 297(I)/2023, 370(I)/2024 and 1525(I)/2026
- **Input tax:** A registered buyer can claim it.

### Certain goods

#### SN012: Petroleum Products

Petroleum products that refineries, oil marketing companies and dealers sell.

- **Buyer:** Registered or not
- **Rate:** As FBR's list says on the day of the sale
- **What to fill in:** Take rate, SRO and serial number from FBR's list with FBR > Rate and SRO on the Item. Petrol, high speed diesel, kerosene and light diesel oil are exempt at present: Sixth Schedule Table I, serial 176. PRAL's sample uses SRO 1450(I)/2021, which has ended.
- **Law:** Sales Tax Act 1990, sections 3 and 13 and Sixth Schedule Table I, serial 176; SRO 923(I)/2024
- **Input tax:** A registered buyer can claim it.

#### SN015: Mobile Phones

Mobile phones and satellite phones, imported or made in Pakistan.

- **Buyer:** Registered or not
- **Rate:** 18%; 25% on the import of sets above US$ 500
- **What to fill in:** "NINTH SCHEDULE" as SRO, and 1(A) as serial number up to US$ 500 per set or 1(B) above.
- **Law:** Sales Tax Act 1990, section 3(3B) and Ninth Schedule
- **Input tax:** A registered buyer can claim it.

#### SN020: Electric Vehicle

Electric cars, buses, trucks, three-wheelers and motorcycles.

- **Buyer:** Registered or not
- **Rate:** 1%; 12.5% for imported cars up to 50 kWh
- **What to fill in:** "EIGHTH SCHEDULE Table 1" as SRO, and 70, 71, 79 or 80 as serial number. PRAL's sample uses "6th Schd Table III", 20.
- **Law:** Sales Tax Act 1990, section 3(2)(aa) and Eighth Schedule, serial 70, 71, 79 and 80
- **Input tax:** A registered buyer can claim it.

#### SN021: Cement /Concrete Block

Pavers, blocks and kerb stones of cement or concrete, with a fixed tax per piece or square foot instead of a rate.

- **Buyer:** Registered or not
- **Rate:** Rs. 2 to Rs. 10 per piece or square foot
- **What to fill in:** The rate in FBR's words, such as Rs.3, and the quantity in pieces or square feet. SRO and serial number stay empty.
- **Law:** Sales Tax Act 1990, section 3(1B) and Tenth Schedule
- **Input tax:** The maker can set off no input tax against it.

#### SN022: Potassium Chlorate

Potassium chlorate, imported or sold in Pakistan. Match makers use it.

- **Buyer:** Registered or not
- **Rate:** 18% and Rs. 60 per kg
- **What to fill in:** "18% along with rupees 60 per kilogram" as rate, the quantity in KG, "EIGHTH SCHEDULE Table 1" as SRO and 56 as serial number.
- **Law:** Sales Tax Act 1990, section 3(2)(aa) and Eighth Schedule, serial 56
- **Input tax:** A registered buyer can claim it.

#### SN023: CNG Sales

CNG that filling stations sell to motorists.

- **Buyer:** Registered or not
- **Rate:** Rs. 200 per unit in FBR's list
- **What to fill in:** Rs.200 as rate, "581(1)/2024" as SRO, and the region as serial number: Region-I for Khyber Pakhtunkhwa, Balochistan and the Potohar, Region-II for Sindh and the rest of Punjab.
- **Law:** Sales Tax Act 1990, section 3(8); SRO 581(I)/2024
- **Input tax:** A registered buyer can claim it.

#### SN025: Non-Adjustable Supplies

Medicines that are registered as drugs. The tax of the maker or importer is final.

- **Buyer:** Registered or not
- **Rate:** 1%
- **What to fill in:** "EIGHTH SCHEDULE Table 1" as SRO and 81 as serial number.
- **Law:** Sales Tax Act 1990, section 3(2)(aa) and Eighth Schedule, serial 81
- **Input tax:** None, for nobody in the supply chain.

### Steel, cotton and work for others

#### SN003: Steel melting and re-rolling

Billets, ingots, bars and other long profiles that a steel melter or re-roller sells.

- **Buyer:** Registered or not
- **Rate:** 18%
- **What to fill in:** Quantity in MT. The value is at least the minimum value of SRO 2402(I)/2025. SRO and serial number stay empty. No further tax.
- **Law:** Sales Tax Act 1990, sections 3(1) and 6(2); SRO 2402(I)/2025; SRO 1245(I)/2026; SRO 648(I)/2013, serial 14
- **Input tax:** A registered buyer can claim it.

#### SN004: Ship breaking

Ship plates, re-rollable scrap and other scrap that a ship breaker sells.

- **Buyer:** Registered or not
- **Rate:** 18%
- **What to fill in:** Quantity in MT. The value of ship plates is at least 75% of the minimum value of steel bars. SRO and serial number stay empty.
- **Law:** Sales Tax Act 1990, sections 3(1) and 3(9AA) and Thirteenth Schedule; SRO 2402(I)/2025
- **Input tax:** A registered buyer can claim it.

#### SN011: Toll Manufacturing

Billets, ingots and bars that a steel maker makes for somebody else from that person's material.

- **Buyer:** Registered or not
- **Rate:** 18%
- **What to fill in:** The value is the charge for the work. FBR wants this type, not Processing/Conversion of Goods, from the steel sector (error 0101).
- **Law:** Sales Tax Act 1990, sections 2(33)(d) and 2(46)(f) and Eleventh Schedule, serial 14
- **Input tax:** A registered buyer can claim it.

#### SN009: Cotton ginners

Ginned cotton that a ginner sells to a registered buyer, such as a spinning mill.

- **Buyer:** Only registered
- **Rate:** 18%
- **What to fill in:** The buyer pays the sales tax with a challan that names the ginner, so the tax withheld is the whole sales tax, or zero if the ginner pays it. The invoice has the date of despatch.
- **Law:** Sales Tax Act 1990, section 3(3A); SRO 1087(I)/2019
- **Input tax:** The buyer claims the tax that it has paid.

#### SN016: Processing/Conversion of Goods

Work on goods that belong to the customer, such as dyeing, printing, stitching, grinding or packing.

- **Buyer:** Registered or not
- **Rate:** 18%
- **What to fill in:** The value is the charge for the work, not the value of the goods. Steel makers use Toll Manufacturing.
- **Law:** Sales Tax Act 1990, sections 2(33)(d) and 2(46)(f)
- **Input tax:** A registered buyer can claim it.

### Services, electricity and gas

**Services that a province taxes:** FBR's rules for digital invoices cover sales tax, excise duty and the services in Islamabad ([SRO 1666(I)/2026](https://download1.fbr.gov.pk/SROs/202693089244653SRO1666dated29-09-2026.pdf)). They do not name services with the sales tax of a province, and some provinces have invoice systems of their own. If an invoice has only such services, untick `Submit to FBR` on it. In February 2026, FBR published a draft that would also connect restaurants, hospitals, courier companies and other service providers ([SRO 288(I)/2026](https://download1.fbr.gov.pk/SROs/2026218112270512SRO288dated18.02.2026.pdf), under the income tax law). By December 2026 we have found no final version. Ask your tax adviser whether it concerns you.

#### SN019: Services

Services supplied in Islamabad Capital Territory. Services in the provinces are taxed by the provinces, not by FBR.

- **Buyer:** Registered or not
- **Rate:** 15% for most; 5% or 0% for some
- **What to fill in:** "ICTO TABLE I" or "ICTO TABLE II" as SRO, and the serial number.
- **Law:** Islamabad Capital Territory (Tax on Services) Ordinance 2001, section 3 and Schedule
- **Input tax:** A registered buyer can claim it for taxable supplies. At the reduced rates the provider can set off no input tax.

#### SN018: Services (FED in ST Mode)

Services on which the federation collects excise duty like sales tax, such as banking, insurance, air travel, franchises and advertisements, where no province taxes them.

- **Buyer:** Registered or not
- **Rate:** 16% for most
- **What to fill in:** The excise duty in the tax template. The app reports it as sales tax, not as FED payable.
- **Law:** Federal Excise Act 2005, sections 3 and 7 and First Schedule Table II
- **Input tax:** A registered buyer can claim it.

#### SN010: Telecommunication services

Calls, data and other services of telecom operators, in areas where no province collects its own sales tax on them, such as Islamabad.

- **Buyer:** Registered or not
- **Rate:** 19.5%
- **What to fill in:** The federal excise duty on the services as the rate. PRAL's sample still has an old rate of 17%. SRO and serial number stay empty.
- **Law:** Federal Excise Act 2005, sections 3 and 7 and First Schedule Table II, serial 6
- **Input tax:** A registered buyer can claim it.

#### SN017: Goods (FED in ST Mode)

Goods whose federal excise duty is collected like sales tax and can be set off against it: since July 2026 petroleum top naphtha, white spirit and solvent oil.

- **Buyer:** Registered or not
- **Rate:** Rs. 80 per litre of excise duty, and the sales tax
- **What to fill in:** The excise duty in the tax template. The app reports it as sales tax, not as FED payable.
- **Law:** Federal Excise Act 2005, section 7, First Schedule Table I, serial 65 and Second Schedule, serial 5
- **Input tax:** A registered buyer can claim it.

#### SN013: Electricity Supply to Retailers

The sales tax that electricity companies collect from shops with the monthly bill. Tier-1 retailers do not pay it.

- **Buyer:** Registered or not
- **Rate:** 5% up to Rs. 20,000 a month, 7.5% above
- **What to fill in:** HS Code 2716.0000 and the quantity in KWH. Take SRO and serial number from FBR's list with FBR > Rate and SRO on the Item. FBR refuses 5% if the value is above Rs. 20,000 (error 0079).
- **Law:** Sales Tax Act 1990, section 3(9)
- **Input tax:** It is the retailer's own tax on their sales, not input tax.

#### SN014: Gas to CNG stations

Natural gas that a gas company sells to CNG stations.

- **Buyer:** Registered or not
- **Rate:** 18% of the notified value
- **What to fill in:** The value is that of the CNG for motorists: Rs. 200 per kg. SRO and serial number stay empty. No further tax.
- **Law:** Sales Tax Act 1990, section 3(8); SRO 581(I)/2024; SRO 648(I)/2013, serial 2
- **Input tax:** A registered buyer can claim it.

### Retail sales to end consumers

#### SN026: Goods at standard rate (default) - End Consumer

Goods with the standard rate that a retailer sells to end consumers. Only for sellers that are registered as retailer with FBR.

- **Buyer:** End consumer
- **Rate:** 18%
- **What to fill in:** HS Code, unit and value. No further tax. SRO and serial number stay empty.
- **Law:** Sales Tax Act 1990, sections 3(1) and 3(9A); SRO 648(I)/2013, serial 4 and 5
- **Input tax:** None, an end consumer cannot claim it.

#### SN027: 3rd Schedule Goods - End Consumer

Goods with a printed retail price that a retailer sells to end consumers. Only for sellers that are registered as retailer with FBR.

- **Buyer:** End consumer
- **Rate:** 18% of the retail price
- **What to fill in:** The retail price on the Item. No further tax. SRO and serial number stay empty.
- **Law:** Sales Tax Act 1990, sections 3(2)(a) and 3(9A) and Third Schedule; SRO 648(I)/2013, serial 4 to 6
- **Input tax:** None, an end consumer cannot claim it.

#### SN028: Goods at Reduced Rate - End Consumer

Goods with a lower rate than 18% that a retailer sells to end consumers. Only for sellers that are registered as retailer with FBR.

- **Buyer:** End consumer
- **Rate:** 1% to 16%, by serial number
- **What to fill in:** The rate, "EIGHTH SCHEDULE Table 1" as SRO, and the serial number. No further tax.
- **Law:** Sales Tax Act 1990, sections 3(2)(aa) and 3(9A) and Eighth Schedule; SRO 648(I)/2013, serial 4 and 5
- **Input tax:** None, an end consumer cannot claim it.

## What the app checks

Before an invoice goes to FBR, `Check FBR Data` and the FBR tab of the invoice tell you what does not fit the sale type. Hints do not stop you.

| What is found | FBR's error |
| --- | --- |
| No SRO or no serial number, although FBR's own example of this sale type has them | 0077, 0078 |
| An SRO or serial number that has ended, such as serial 73 of the Eighth Schedule for hybrid vehicles, which applied until 30 June 2026 | – |
| No further tax for a buyer who is not registered or not active. The app knows the goods without it from SRO 648(I)/2013. | 0080 |
| Cotton of ginners for a buyer who is not registered. This one stops the invoice. | 0100 |
| No retail price for 3rd Schedule goods, or tax that is not calculated from it. This one stops the invoice, too. | 0090, 0102 |
| 5% on electricity for retailers above Rs. 20,000 | 0079 |
| `Processing/Conversion of Goods` for iron or steel | 0101 |
| Potassium chlorate in another unit than KG | 0097 |

## Purchase types

Annex-A of the sales tax return wants to know what kind of purchase each line is, in the same words as the sale types, with the SRO and the serial number. FBR fills in most of Annex-A from the invoices of your suppliers. The report `FBR Return Annexes` has the same columns, so that you can compare them.

The app takes the purchase type from the first of these that it finds:

1. What you have chosen in the row of the Purchase Invoice. Open the row and the section `Sales Tax Return`. You can also change it after submitting.
2. The sale type of the item, unless the tax on the invoice contradicts it: goods with 18% sales tax are not exempt.
3. The tax itself, for items that you only buy: 18% is `Goods at standard rate (default)`, 25% is `Goods as per SRO.297(I)/2023`, any lower rate is `Goods at Reduced Rate`, and tax on services is `Services`.

If there is no tax and no sale type, the column stays empty: the goods can be exempt, or the supplier is not registered.

The sale type of a sale also decides in which columns of the [stock statement](user-guide.md#the-stock-statement), the [steel statement](user-guide.md#the-steel-statement) and [Annex-L and P](user-guide.md#the-annexes) it is.

## The library of provisions

`FBR Provision` in `FBR Setup` lists what the law says about certain goods, services and cases. Each entry has its HS Codes, rate and conditions, the sale type and the SRO as FBR writes them, and a link to the text of the law. To find something, type a word such as `tractor` into `Goods, Services or Case` above the list.

| Part of the law | What it is about | Sale type |
| --- | --- | --- |
| Third Schedule | goods taxed on their retail price | 3rd Schedule Goods |
| Fifth Schedule and section 4 | zero-rated goods | Goods at zero-rate |
| Sixth Schedule, Tables I to IV | exempt goods | Exempt goods |
| Eighth Schedule | goods at a reduced rate | Goods at Reduced Rate, Electric Vehicle, Potassium Chlorate, Non-Adjustable Supplies |
| Ninth Schedule | mobile phones | Mobile Phones |
| Tenth Schedule | bricks, concrete blocks and pavers with a fixed tax | Cement /Concrete Block |
| SRO 297(I)/2023 with its amendments | luxury goods at 25% | Goods as per SRO.297(I)/2023 |
| SRO 581(I)/2024 | CNG by region | CNG Sales |
| Islamabad Capital Territory (Tax on Services) Ordinance | services in Islamabad | Services |
| Federal Excise Act, First Schedule | services and goods with excise duty | Services (FED in ST Mode), Telecommunication services |
| Federal Excise Act, First and Third Schedule | excise duty on goods, and what is exempt from it | – |
| SRO 648(I)/2013 | who pays no further tax | – |
| Eleventh Schedule | sales tax that the buyer withholds | – |
| Twelfth and Thirteenth Schedule, SRO 2402(I)/2025 and others | minimum values and minimum production | – |
| SRO 1222(I)/2021 and 1245(I)/2026 | extra tax, and the electricity of steel makers | – |
| Sections 2 to 73 of the Sales Tax Act | rates, further tax, input tax, invoices and payments | – |

Good to know:
- **What has ended stays in the list** with its last day, in red. The app no longer suggests it, and warns you if an item still refers to it.
- **HS Codes in the Law** are those that the law itself names. **Usual HS Codes** are ours, for goods that the law only describes in words. Check them.
- **Your own entries:** add an `FBR Provision` for a new SRO before the app has it, or for a case of your own. An accounts manager can do that. Updates do not touch it.
- **What comes with the app** cannot be changed, because each update renews it. Tick `Do Not Suggest` for what does not concern you.
- **Every July**, when a Finance Act changes the schedules, [update the app](../README.md#upgrading). Until then, `FBR > Rate and SRO` has what FBR accepts.

The HS Code itself also shows what the law says about it: open it from the item.

## Sending FBR's test cases

Before you get a token for production, FBR's test system has to accept the test cases for your kind of business. The app has PRAL's own examples of all 28 and sends them for you. You need no items, customers or invoices for them, and nothing goes into your books.

1. On the FBR tab of the Company, enter the `Sandbox Token` and choose what the Company does under `Business Activities and Sectors`, as in IRIS. FBR decides by it [which test cases](#which-test-cases-fbr-wants) it wants. Without it, the app takes all 28.
2. Open the FBR Dashboard and click `Run the Tests` under `FBR's Test Cases`. They are sent in the background, and the list `FBR Scenario Test` in `FBR Setup` shows what FBR says. There you can also tick some and send only those.
3. If FBR rejects one, open it and read `FBR's Answer`. Change what FBR complains about, for example the HS Code, and use `Check Only` or `Send Again`. `Use FBR's Example` takes your changes back.
4. When all are accepted, print the `Software Declaration`. It lists them as evidence, with the number that FBR's test system gave each of them.

![The test cases of a made-up company: one was rejected, and two have not been sent](images/test-cases.png)

An invoice of your own that the test system accepts counts as well: a test case is done as soon as one of them has its sale type. But if you delete the invoice before you go live, its evidence goes with it. The tests of the app stay.

After you have gone live, nothing more can be sent to the test system.

**Good to know about the examples:**
- They are only for the test. Some rates in them are old: the example for petroleum products uses SRO 1450(I)/2021, which was replaced in 2022, and the one for telecommunication has 17% instead of 19.5%.
- The app does not copy them blindly. PRAL's `SN005`, `SN006`, `SN012` and `SN013` have an amount of tax withheld that FBR's own rules refuse (error 0008), and the first two also have further tax, excise duty and a discount that do not fit. The app leaves these amounts out. Five examples name the buyer with what looks like the CNIC of a real person. There the app uses the number `1000000000000` from PRAL's other examples.
- `SN026`, `SN027` and `SN028` only work if FBR has registered you as a retailer.

## Which test cases FBR wants

This is section 10 of FBR's [technical documentation](https://download1.fbr.gov.pk/Docs/20257301172130815TechnicalDocumentationforDIAPIV1.12.pdf) in short. The app has the whole table. If you do several things, choose them all: FBR then wants the test cases of each.

| Your business activity | Test cases |
| --- | --- |
| Manufacturer, Importer, Exporter, Other | SN001, SN002, SN005, SN006, SN007, SN015, SN016, SN017, SN021, SN022, SN024 |
| Distributor, Wholesaler, Retailer | SN008, SN026, SN027, SN028. In the sector `All Other Sectors` also those of a manufacturer. |
| Service Provider | SN018, SN019. In the sector `All Other Sectors` also those of a manufacturer. |

Each sector adds its own:

| Sector | Also |
| --- | --- |
| Steel | SN003, SN004, SN011 |
| FMCG | SN008 |
| Textile | SN009 |
| Telecom | SN010 |
| Petroleum | SN012 |
| Electricity Distribution | SN013 |
| Gas Distribution | SN014 |
| Services | SN018, SN019 |
| Automobile | SN020 |
| CNG Stations | SN023 |
| Pharmaceuticals | SN025, except for a manufacturer |
| Wholesale / Retails | SN008, SN026, SN027, SN028. Distributors and wholesalers also SN001 and SN002. |

Manufacturers and retailers in the steel sector only need the three of steel. If IRIS shows you other test cases than this table, IRIS is right.
