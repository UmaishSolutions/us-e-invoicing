"""Tax accounts, tax templates and withholding categories of a Pakistani Company.

They are created once, when the Company gets its chart of accounts. After that they belong to
the user: what was changed or deleted stays that way until somebody asks for the missing
ones on FBR E-Invoicing Setup.

Withholding categories are the exception. ERPNext wants a rate for every period, so they get
one for the new tax year each July, with the same rate as before.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cstr, escape_html, flt, getdate, nowdate

from fbr_e_invoicing.api.fbr_withholding import GROUPS, get_group_name

SALES_TEMPLATE = "Sales Taxes and Charges Template"
PURCHASE_TEMPLATE = "Purchase Taxes and Charges Template"
WITHHOLDING_CATEGORY = "Tax Withholding Category"
# ERPNext creates this one itself for every Company in Pakistan.
ERPNEXT_ACCOUNT = "GST"


# ============================================================
# WHEN IT RUNS
# ============================================================


def on_company_update(doc, method=None):
    if _is_pakistani(doc.name) and _has_chart_of_accounts(doc.name) and not _is_set_up(doc.name):
        _show_errors(create_tax_setup(doc.name))


def set_up_new_companies():
    """After installing or updating the app."""
    for company in _get_pakistani_companies():
        if _has_chart_of_accounts(company) and not _is_set_up(company):
            create_tax_setup(company)


@frappe.whitelist(methods=["POST"])
def create_missing(company: str | None = None):
    """Create what a Company, or every Pakistani one, does not have (any more)."""
    frappe.only_for(("System Manager", "Accounts Manager"))
    companies = [company] if company else _get_pakistani_companies()
    created, errors = defaultdict(int), []
    for name in companies:
        frappe.has_permission("Company", "write", doc=name, throw=True)
        if not _is_pakistani(name):
            frappe.throw(_("{0} is not a Company in Pakistan.").format(name))
        result = create_tax_setup(name)
        errors.extend(result.errors)
        for doctype, count in result.created.items():
            created[doctype] += count
    extend_withholding_rates(errors)
    return {"companies": companies, "created": created, "errors": errors}


def _get_pakistani_companies():
    return frappe.get_all("Company", filters={"country": "Pakistan"}, order_by="lft", pluck="name")


def _is_pakistani(company):
    return cstr(frappe.db.get_value("Company", company, "country")).strip().casefold() == "pakistan"


def _has_chart_of_accounts(company):
    """ERPNext creates its own accounts first. Any account before that would stop it."""
    defaults = frappe.db.get_value(
        "Company", company, ["default_receivable_account", "default_payable_account"]
    )
    return all(defaults or [None]) and bool(
        frappe.db.exists("Account", {"company": company, "root_type": "Income", "is_group": 0})
    )


def _is_set_up(company):
    accounts = [
        row["account_name"]
        for row in _load("tax_accounts")
        if row.get("account_type") == "Tax"
        and row["account_name"] != ERPNEXT_ACCOUNT
        and not row.get("optional")
    ]
    return bool(
        frappe.db.exists("Account", {"company": company, "account_name": ["in", accounts], "is_group": 0})
        or frappe.db.exists(
            "Item Tax Template",
            {"company": company, "title": ["in", [row["title"] for row in _load("item_tax_templates")]]},
        )
    )


# ============================================================
# WHAT IT CREATES
# ============================================================


def _load(name):
    return frappe.get_file_json(frappe.get_app_path("fbr_e_invoicing", "data", f"{name}.json"))


def get_former_rates():
    """Provinces whose standard rate on services was another one when many sites were set up."""
    return [row for row in _load("province_tax_templates") if row.get("former_rate")]


def create_tax_setup(company):
    """Create what this Company does not have. Returns `created` {doctype: number} and `errors`."""
    result = frappe._dict(company=company, created=defaultdict(int), errors=[])
    accounts = _create_accounts(result)
    _create_item_tax_templates(result, accounts)
    _create_province_templates(result, accounts)
    _create_withholding_categories(result, accounts)
    return result


def _create(result, **values):
    """Insert a document. One that fails does not keep the others from being created."""
    save_point = f"fbr_{frappe.generate_hash(length=8)}"
    frappe.db.savepoint(save_point)
    try:
        doc = frappe.get_doc(values)
        # Accounts of a subsidiary need not exist in its parent company.
        doc.flags.ignore_root_company_validation = True
        doc.insert(ignore_permissions=True)
    except frappe.QueryDeadlockError:
        # The database has undone everything that was created so far.
        raise
    except Exception as error:
        frappe.db.rollback(save_point=save_point)
        frappe.clear_last_message()
        title = values.get("title") or values.get("account_name") or values.get("name")
        result.errors.append(f"{result.company}, {_(values['doctype'])} {title}: {error}")
        frappe.log_error(title=f"Pakistan Tax Setup: {title}", message=frappe.get_traceback())
        return None
    result.created[doc.doctype] += 1
    return doc.name


def get_or_create_account(company, key):
    """One ledger of `tax_accounts.json`, for whoever has just decided to use it."""
    result = frappe._dict(company=company, created=defaultdict(int), errors=[])
    account = _get_finder(result)(key)
    _show_errors(result)
    return account


def _show_errors(result):
    if result.errors:
        errors = "<br>".join(escape_html(error) for error in result.errors)
        frappe.msgprint(errors, title=_("Pakistan Tax Setup"), indicator="orange")


def _create_accounts(result):
    """Returns {(account name, root type): account} of the ledgers."""
    get = _get_finder(result)
    # Groups come with the first account in them, and the optional ones once somebody needs them.
    return {
        (row["account_name"], row["root_type"]): get(row["key"])
        for row in _load("tax_accounts")
        if not (row.get("is_group") or row.get("optional"))
    }


def _get_finder(result):
    """A function that finds or creates an account of `tax_accounts.json`."""
    company = result.company
    currency = frappe.get_cached_value("Company", company, "default_currency")
    existing, roots, ledgers = {}, {}, {}
    for account in frappe.get_all(
        "Account",
        filters={"company": company},
        fields=["name", "account_name", "root_type", "is_group", "parent_account"],
        order_by="lft",
    ):
        existing.setdefault((account.account_name, account.root_type, account.is_group), account.name)
        if not account.parent_account:
            roots.setdefault(account.root_type, account.name)
        elif not account.is_group:
            ledgers.setdefault((account.account_name, account.root_type), account.parent_account)

    rows = {row["key"]: row for row in _load("tax_accounts")}

    def get(key):
        row = rows[key]
        is_group = row.get("is_group", 0)
        found = (row["account_name"], row["root_type"], is_group)
        if found not in existing:
            if is_group and found[:2] in ledgers:
                # A name is only free once. What would be in the group goes next to that ledger.
                return ledgers[found[:2]]
            if row["parent"]:
                parent = get(row["parent"])
            elif row["root_type"] in roots:
                # The chart calls it something else.
                return roots[row["root_type"]]
            else:
                parent = None
            existing[found] = (parent or not row["parent"]) and _create(
                result,
                doctype="Account",
                company=company,
                account_name=row["account_name"],
                parent_account=parent,
                is_group=is_group,
                root_type=row["root_type"],
                report_type="Balance Sheet"
                if row["root_type"] in ("Asset", "Liability")
                else "Profit and Loss",
                account_type=row.get("account_type"),
                tax_rate=row.get("tax_rate"),
                account_currency=currency,
            )
        return existing[found]

    return get


def _get_tax_account(accounts, name):
    return accounts.get((name, "Liability")) or accounts.get((name, "Asset"))


def _create_item_tax_templates(result, accounts):
    existing = set(frappe.get_all("Item Tax Template", filters={"company": result.company}, pluck="title"))
    for row in _load("item_tax_templates"):
        account = _get_tax_account(accounts, row["account_name"])
        if row["title"] not in existing and account:
            _create(
                result,
                doctype="Item Tax Template",
                title=row["title"],
                company=result.company,
                taxes=[{"tax_type": account, "tax_rate": row["tax_rate"]}],
            )


def _create_province_templates(result, accounts):
    """The standard sales tax on services of each province, chosen by the Tax Category."""
    for row in _load("province_tax_templates"):
        if not frappe.db.exists("Tax Category", row["tax_category"]):
            _create(result, doctype="Tax Category", title=row["tax_category"])
        for doctype, kind, account_name in (
            (SALES_TEMPLATE, "Sales", row["sales_account"]),
            (PURCHASE_TEMPLATE, "Purchase", row["purchase_account"]),
        ):
            title = f"{row['label']} {kind} Tax"
            account = _get_tax_account(accounts, account_name)
            # ERPNext allows one template per Tax Category.
            if (
                not account
                or frappe.db.exists(doctype, {"company": result.company, "tax_category": row["tax_category"]})
                or frappe.db.exists(doctype, {"company": result.company, "title": title})
            ):
                continue
            _create(
                result,
                doctype=doctype,
                title=title,
                company=result.company,
                tax_category=row["tax_category"],
                taxes=[
                    {
                        "charge_type": "On Net Total",
                        "account_head": account,
                        "description": title,
                        "rate": row["rate"],
                    }
                ],
            )


# ============================================================
# WITHHOLDING TAX
# ============================================================


def _get_tax_year(date=None):
    """The tax year runs from July to June."""
    date = getdate(date or nowdate())
    start = date.year if date.month >= 7 else date.year - 1
    return getdate(f"{start}-07-01"), getdate(f"{start + 1}-06-30")


def _create_withholding_categories(result, accounts):
    """One for each kind of payment that the law has a rate for.

    Which of its rates counts is decided by the Tax Withholding Group of the supplier or customer.
    """
    from_date, to_date = _get_tax_year()
    for group in GROUPS:
        if not frappe.db.exists("Tax Withholding Group", group):
            _create(result, doctype="Tax Withholding Group", group_name=group)
    for row in _load("withholding_categories"):
        account = accounts.get((f"Income Tax Withheld {row['section']}", "Liability"))
        if not account:
            continue
        if frappe.db.exists(WITHHOLDING_CATEGORY, row["name"]):
            _add_company_to_category(result, row["name"], account)
            continue
        _create(
            result,
            doctype=WITHHOLDING_CATEGORY,
            name=row["name"],
            category_name=row["description"],
            custom_fbr_section=row["section"],
            # The law takes the tax from the gross amount, with sales tax.
            tax_deduction_basis="Gross Total",
            round_off_tax_amount=1,
            rates=[
                {
                    "from_date": from_date,
                    "to_date": to_date,
                    "tax_withholding_group": get_group_name(kind, is_filer),
                    "tax_withholding_rate": rate,
                    # Without the first one, ERPNext takes the second for reached at once.
                    "single_threshold": row["threshold"],
                    "cumulative_threshold": row["threshold"],
                }
                for kind, rates in row["rates"].items()
                for is_filer, rate in zip((True, False), rates, strict=True)
            ],
            accounts=[{"company": result.company, "account": account}],
        )


def _add_company_to_category(result, name, account):
    """All Companies share the categories. Each one needs an account in them."""
    doc = frappe.get_doc(WITHHOLDING_CATEGORY, name)
    if any(row.company == result.company for row in doc.accounts):
        return
    doc.append("accounts", {"company": result.company, "account": account})
    _save_category(doc, result.errors)


def _save_category(doc, errors=None):
    try:
        doc.save(ignore_permissions=True)
    except frappe.QueryDeadlockError:
        # The database has undone everything that was created so far.
        raise
    except Exception as error:
        frappe.clear_last_message()
        frappe.log_error(title=f"Pakistan Tax Setup: {doc.name}", message=frappe.get_traceback())
        if errors is not None:
            errors.append(f"{doc.name}: {error}")


def extend_withholding_rates(errors=None):
    """Every month: a rate for the current tax year where the last one has run out."""
    names = [row["name"] for row in _load("withholding_categories")]
    names += _load("former_withholding_categories")
    from_date, to_date = _get_tax_year()
    for name in frappe.get_all(WITHHOLDING_CATEGORY, filters={"name": ["in", names]}, pluck="name"):
        doc = frappe.get_doc(WITHHOLDING_CATEGORY, name)
        latest = {}
        for row in doc.rates:
            group = cstr(row.tax_withholding_group)
            if group not in latest or getdate(row.to_date) > getdate(latest[group].to_date):
                latest[group] = row
        ended = [row for row in latest.values() if getdate(row.to_date) < getdate(nowdate())]
        for row in ended:
            doc.append(
                "rates",
                {
                    "from_date": max(from_date, getdate(add_days(row.to_date, 1))),
                    "to_date": to_date,
                    "tax_withholding_group": row.tax_withholding_group,
                    "tax_withholding_rate": flt(row.tax_withholding_rate),
                    "single_threshold": flt(row.single_threshold),
                    "cumulative_threshold": flt(row.cumulative_threshold),
                },
            )
        if ended:
            _save_category(doc, errors)
