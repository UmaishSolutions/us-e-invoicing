"""FBR's Digital Invoicing API: sending an invoice and understanding what came back."""

import io
from time import perf_counter

import frappe
import requests
from frappe import _
from frappe.utils import cint, cstr
from urllib3.exceptions import NewConnectionError

from fbr_e_invoicing.utils import (
    FBR_GATEWAY,
    get_configuration_error,
    get_endpoint,
    get_integrator,
    get_lookup_address,
    get_mode,
    get_request_headers,
    is_production,
)

CONNECT_TIMEOUT, READ_TIMEOUT = 10, 30
PROVINCES_URL = f"{FBR_GATEWAY}/pdi/v1/provinces"

# How an attempt can fail. "" means that FBR accepted the invoice.
CONFIG_ERROR = "config_error"
NETWORK_ERROR = "network_error"
SERVICE_UNAVAILABLE = "service_unavailable"
UNAUTHORIZED = "unauthorized"
HTTP_ERROR = "http_error"
PAYLOAD_ERROR = "payload_error"
BUSINESS_INVALID = "business_invalid"
HTTP_VALIDATION_ERROR = "http_validation_error"
UNCONFIRMED = "unconfirmed"

# FBR never saw the invoice, or did not look at it. It can be sent again safely.
NOT_SENT = {CONFIG_ERROR, NETWORK_ERROR, SERVICE_UNAVAILABLE, UNAUTHORIZED}
# The invoice itself was rejected, by FBR or by the checks before it is sent.
REJECTED = {PAYLOAD_ERROR, BUSINESS_INVALID, HTTP_VALIDATION_ERROR}

# What FBR has against the seller or the token, not against the invoice: error codes of the DI API, v1.12.
# The next invoice would get the same answer.
SELLER_ERRORS = {"0001", "0082", "0083", "0108", "0401"}

FAILURE_BY_HTTP_STATUS = {
    400: HTTP_VALIDATION_ERROR,
    401: UNAUTHORIZED,
    403: UNAUTHORIZED,
    422: HTTP_VALIDATION_ERROR,
    503: SERVICE_UNAVAILABLE,
    # A gateway got no proper answer from FBR, which may still have finished its work.
    502: UNCONFIRMED,
    504: UNCONFIRMED,
}


class _WatchedBody(io.BytesIO):
    """The body of a request, which knows whether any of it has left this server."""

    was_read = False

    def read(self, *args):
        self.was_read = True
        return super().read(*args)

    def attach(self, request):
        """`requests` calls this with what it is about to send."""
        self.write(request.body)
        self.seek(0)
        request.body = self
        return request


def send(company, payload, validate_only=False, before_send=None, row_numbers=(), sandbox_only=False):
    """Post an invoice to FBR, or to the licensed integrator of its Company.

    With `validate_only` FBR checks the invoice without recording it. `before_send` is called
    right before the invoice leaves this server. `row_numbers` are those of the items on the
    invoice in ERPNext, which may have more rows than FBR gets. With `sandbox_only` nothing
    leaves it once the Company reports to FBR for real.

    Returns `failure_type`, `error`, `response` (FBR's answer), `status_code` and `sandbox`: which
    of FBR's systems was asked.
    """
    # Somebody may change the Mode before the answer is there. It still belongs to this one.
    sandbox = not is_production(company)
    error = get_configuration_error(company)
    if sandbox_only and not sandbox:
        error = _("{0} reports to FBR for real, so the test was not sent.").format(company)
    if error:
        return {**get_failure(CONFIG_ERROR, error), "sandbox": sandbox}

    url, headers, integrator = (
        get_endpoint(company, validate_only),
        get_request_headers(company),
        get_integrator(company),
    )
    if not url:
        # Never the other address: it would record the invoice.
        error = _("{0} has no address that only checks an invoice, so it was not sent.").format(
            integrator.name
        )
        return {**get_failure(CONFIG_ERROR, error), "sandbox": sandbox}
    if integrator:
        payload = integrator.get_request(payload)
    if before_send:
        before_send()
    result = _post(url, headers, payload, validate_only, row_numbers, integrator)
    return {**result, "sandbox": sandbox}


def _post(url, headers, payload, validate_only, row_numbers, integrator):
    body = _WatchedBody()
    try:
        answer = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            auth=body.attach,
        )
    except requests.RequestException as error:
        reason, response = describe_connection_error(error), {"connectionError": cstr(error)[:500]}
        if validate_only or _never_arrived(error, body):
            message = _("{0} could not be reached: {1}").format(_get_gateway(integrator), reason)
            return get_failure(NETWORK_ERROR, message, response)
        return _get_unconfirmed(reason, response)

    return _read_answer(answer, validate_only, row_numbers, integrator)


def _get_gateway(integrator):
    """Who is at the other end of the connection."""
    return integrator.name if integrator else "FBR"


def _read_answer(answer, validate_only, row_numbers, integrator=None):
    text = answer.text or ""
    try:
        response = answer.json() if text else {}
    except ValueError:
        response = {}
    if not isinstance(response, dict):
        response = {}
    message = response.get("message") or response.get("error")
    if integrator:
        response = integrator.get_fbr_answer(response)
    code, gateway = answer.status_code, _get_gateway(integrator)
    validation = response.get("validationResponse")
    has_validation = isinstance(validation, dict)

    failure_type = FAILURE_BY_HTTP_STATUS.get(code, HTTP_ERROR) if code >= 400 else ""
    if integrator and has_validation and failure_type not in NOT_SENT:
        # FBR has looked at the invoice. That counts, whatever code the integrator passes it on with.
        failure_type = ""
    if failure_type:
        details = message or (has_validation and validation.get("error")) or text[:300]
        if integrator and code >= 500 and failure_type == HTTP_ERROR:
            # It may have failed after FBR had recorded the invoice.
            failure_type = UNCONFIRMED
        if failure_type == UNCONFIRMED and not validate_only:
            return _get_unconfirmed(f"HTTP {code}", response, code)
        if failure_type == UNAUTHORIZED:
            error = _("{0} refused the token (HTTP {1}). {2}").format(gateway, code, cstr(details))
        else:
            error = _("{0} answered with HTTP {1}. {2}").format(gateway, code, cstr(details))
        return get_failure(failure_type, error.strip(), response, code)

    if not has_validation:
        if validate_only:
            return get_failure(HTTP_ERROR, _("FBR's answer could not be read."), response, code)
        return _get_unconfirmed(text[:300], response, code)

    if not is_accepted(validation):
        if _is_about_seller(validation):
            return get_failure(UNAUTHORIZED, "", response, code)
        for row in validation.get("invoiceStatuses") or []:
            position = cint(row.get("itemSNo")) if isinstance(row, dict) else 0
            if 0 < position <= len(row_numbers):
                row["rowInERPNext"] = row_numbers[position - 1]
        return get_failure(BUSINESS_INVALID, "", response, code)
    if not validate_only and not cstr(response.get("invoiceNumber")).strip():
        return _get_unconfirmed(_("FBR accepted it without giving a number."), response, code)
    validation["status"] = "Valid"
    return {"failure_type": "", "error": "", "response": response, "status_code": code}


def get_failure(failure_type, error, response=None, status_code=""):
    """The outcome of a failed attempt, in the same form FBR uses for its own answers."""
    from fbr_e_invoicing.api.fbr_errors import as_text, get_messages

    response = response or {}
    validation = response.get("validationResponse")
    if not isinstance(validation, dict):
        validation = response["validationResponse"] = {}
    validation["status"] = "Invalid" if failure_type in REJECTED else "Error"
    if error and not validation.get("error"):
        validation["error"] = error
    return {
        "failure_type": failure_type,
        "error": error or as_text(get_messages(response)) or _("FBR rejected the invoice."),
        "response": response,
        "status_code": status_code,
    }


def _get_unconfirmed(details, response=None, status_code=""):
    return get_failure(UNCONFIRMED, describe_lost_answer(details), response, status_code)


def describe_lost_answer(details):
    message = _(
        "FBR may have recorded this invoice, but its answer did not arrive. Look it up in IRIS "
        "before sending it again."
    )
    return f"{message} ({details})" if details else message


def is_accepted(validation):
    """FBR sends statusCode "00" with status "invalid" when only items were rejected."""
    if cstr(validation.get("status")).strip().casefold() != "valid":
        return False
    return not any(
        cstr(row.get("statusCode")).strip() == "01" or cstr(row.get("status")).strip().casefold() == "invalid"
        for row in validation.get("invoiceStatuses") or []
        if isinstance(row, dict)
    )


def _is_about_seller(validation):
    rows = [row for row in validation.get("invoiceStatuses") or [] if isinstance(row, dict)]
    return any(cstr(row.get("errorCode")).strip().zfill(4) in SELLER_ERRORS for row in [validation, *rows])


def _never_arrived(error, body):
    """True only if the connection itself failed, so that sending again cannot duplicate."""
    if isinstance(error, (requests.exceptions.ConnectTimeout, requests.exceptions.ProxyError)):
        return True
    if isinstance(error, requests.exceptions.SSLError):
        # It can fail while it is set up, but also while FBR's answer is on its way.
        return not body.was_read
    reason = getattr(error.args[0], "reason", None) if error.args else None
    return isinstance(error, requests.ConnectionError) and isinstance(reason, NewConnectionError)


def describe_connection_error(error):
    """What happened, in words for everybody. FBR Logs also keeps the original ones."""
    if isinstance(error, requests.Timeout):
        return _("it did not answer in time")
    if isinstance(error, requests.exceptions.SSLError):
        return _("no secure connection was possible")
    if isinstance(error, requests.exceptions.ProxyError):
        return _("the proxy server did not let the connection through")
    text = cstr(error)
    for sign, reason in (
        ("Failed to resolve", _("its address was not found, so this server may be offline")),
        ("Network is unreachable", _("this server is offline")),
        ("No route to host", _("this server is offline")),
        ("Connection refused", _("it refused the connection")),
        ("Connection aborted", _("the connection broke off")),
        ("Connection broken", _("the connection broke off")),
    ):
        if sign in text:
            return reason
    return text[:300]


@frappe.whitelist(methods=["POST"])
def test_connection(company: str):
    """Whether FBR can be reached and accepts the token. No invoice is sent."""
    frappe.has_permission("Company", "write", doc=company, throw=True)
    result = ask_whether_reachable(company)
    if result["ok"]:
        from fbr_e_invoicing.api.fbr_queue import resume, start_worker

        # What waits because of a connection problem does not have to wait any longer.
        resume(company)
        start_worker(company)
    return result


def ask_whether_reachable(company):
    """{ok, message}: whether FBR answers and accepts the token."""
    if error := get_configuration_error(company):
        return {"ok": False, "message": error}
    gateway, mode = _get_gateway(get_integrator(company)), _(get_mode(company))
    options = {"headers": get_request_headers(company), "timeout": (CONNECT_TIMEOUT, READ_TIMEOUT)}
    started = perf_counter()
    try:
        if url := get_lookup_address(PROVINCES_URL, company):
            code = requests.get(url, **options).status_code
        elif url := get_endpoint(company, check_only=True):
            # An invoice with nothing in it, at an address that records none. It is refused, but not
            # because of the token.
            code = requests.post(url, json={}, **options).status_code
            code = 200 if code in (400, 422) else code
        else:
            message = _("{0} has no address for a question. The next invoice shows whether it works.")
            return {"ok": False, "message": message.format(gateway)}
    except requests.RequestException as error:
        reason = describe_connection_error(error)
        return {"ok": False, "message": _("{0} could not be reached: {1}").format(gateway, reason)}
    if code in (401, 403):
        return {"ok": False, "message": _("{0} was reached but refused the {1} token.").format(gateway, mode)}
    if code != 200:
        return {"ok": False, "message": _("{0} answered with HTTP {1}.").format(gateway, code)}
    return {
        "ok": True,
        "message": _("{0} accepts the {1} token. It answered in {2} seconds.").format(
            gateway, mode, round(perf_counter() - started, 1)
        ),
    }
