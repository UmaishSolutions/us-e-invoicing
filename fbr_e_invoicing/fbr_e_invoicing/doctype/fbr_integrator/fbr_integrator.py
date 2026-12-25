# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import json
import re
from ipaddress import ip_address
from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr

# Another app can translate for an integrator whose interface differs from FBR's:
# fbr_integrator_formats = {"<name>": {"request": "<method>", "answer": "<method>"}}
FORMATS_HOOK = "fbr_integrator_formats"
ADDRESSES = ("production_url", "production_check_url", "sandbox_url", "sandbox_check_url", "lookup_url")
HEADER_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]*"


class FBRIntegrator(Document):
    """A licensed integrator passes the invoices of others on to FBR, rules 150XE and 150XL of the Sales Tax
    Rules. Since STGO 46 of 2026, PRAL gives the tokens to the integrator only. So invoices and questions go
    to its addresses then, with the key that it gives out itself."""

    def validate(self):
        for fieldname in ADDRESSES:
            self.check_address(fieldname)
        self.check_modes()
        self.check_headers()

    def check_address(self, fieldname):
        url = cstr(self.get(fieldname)).strip().rstrip("/")
        self.set(fieldname, url)
        parts = urlparse(url)
        if url and parts.scheme != "https" and not _is_nearby(parts.hostname):
            frappe.throw(
                _(
                    "{0}: the address has to begin with https://. The token and your invoices go there."
                ).format(frappe.bold(_(self.meta.get_label(fieldname))))
            )

    def check_modes(self):
        """Only the address decides whether FBR records an invoice."""
        recording = {self.production_url, self.sandbox_url}
        for fieldname in ("production_check_url", "sandbox_check_url"):
            if self.get(fieldname) and self.get(fieldname) in recording:
                frappe.throw(
                    _("{0}: invoices are sent to this address for good. A check needs another one.").format(
                        frappe.bold(_(self.meta.get_label(fieldname)))
                    )
                )
        if self.production_url and self.production_url == self.sandbox_url:
            frappe.msgprint(
                _(
                    "Production and Sandbox have the same address. Then only the token tells the integrator "
                    "whether an invoice is a test, so take care not to mix up the two tokens."
                ),
                title=_("Please check:"),
                indicator="orange",
            )

    def check_headers(self):
        self.key_header, self.key_prefix = (
            cstr(self.get(fieldname)).strip() for fieldname in ("key_header", "key_prefix")
        )
        if not re.fullmatch(HEADER_NAME, self.key_header):
            frappe.throw(_("Header with the Token: enter only its name, for example X-API-Key."))
        for number, line in enumerate(cstr(self.more_headers).strip().splitlines(), 1):
            if not re.fullmatch(rf"{HEADER_NAME}:\s*\S.*", line.strip()):
                frappe.throw(_("More Headers, line {0}: write it as Name: Value.").format(number))

    def get_address(self, production, check_only=False):
        """Where an invoice goes. With `check_only` the one that records nothing, or ""."""
        mode, kind = "production" if production else "sandbox", "check_url" if check_only else "url"
        return cstr(self.get(f"{mode}_{kind}"))

    def get_headers(self, token):
        headers = {}
        for line in cstr(self.more_headers).strip().splitlines():
            name, _colon, value = line.partition(":")
            headers[name.strip()] = value.strip()
        return {**headers, self.key_header: f"{cstr(self.key_prefix)} {token}".strip()}

    def get_request(self, payload):
        """The invoice in the form that this integrator wants. Nearly all take FBR's own."""
        translate = self.get_translation("request")
        return translate(payload) if translate else payload

    def get_fbr_answer(self, answer):
        """What FBR said, in FBR's own form. The whole answer of the integrator is kept with it."""
        found = answer
        if translate := self.get_translation("answer"):
            try:
                found = translate(answer)
            except Exception:
                # FBR may have recorded the invoice. FBR Logs keeps the answer, so that people can read it.
                frappe.log_error(title=f"{self.doctype}: {self.name}", message=frappe.get_traceback())
                found = None
        elif self.answer_field:
            for key in self.answer_field.split("."):
                found = found.get(key.strip()) if isinstance(found, dict) else None
        if isinstance(found, str):
            try:
                found = json.loads(found)
            except ValueError:
                found = None
        if found is answer or not isinstance(found, dict):
            # An error of the integrator itself has no answer of FBR in it.
            return answer
        return {**found, "integratorAnswer": answer}

    def get_translation(self, kind):
        methods = frappe.get_hooks(FORMATS_HOOK, {}).get(self.name, {}).get(kind)
        return frappe.get_attr(methods[-1]) if methods else None

    def describe_support(self):
        """Whom to ask if invoices do not get through."""
        contact = ", ".join(
            cstr(value) for value in (self.contact_person, self.support_phone, self.support_email) if value
        )
        return f"{self.name}: {contact}" if contact else self.name


def _is_nearby(host):
    """On this server or in its own network, where the program of an integrator may run."""
    if host == "localhost":
        return True
    try:
        return ip_address(cstr(host)).is_private
    except ValueError:
        return False
