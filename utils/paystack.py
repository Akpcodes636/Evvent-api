"""Small read-only client for the Paystack API."""
from __future__ import annotations

import time
from urllib.parse import quote

import httpx

from core.config import settings
from core.exceptions import AppError
from logger import logger

PAYSTACK_API = "https://api.paystack.co"

_BANKS_TTL_SECONDS = 24 * 60 * 60
_banks_cache: tuple[float, list[dict]] | None = None

# Test keys can only look up a few real accounts a day, but have no limit on
# this bank. Paystack leaves it out of its bank list.
_TEST_BANK = {"name": "Test Bank (Paystack test mode)", "code": "001"}


def _is_test_mode() -> bool:
    return (settings.PAYSTACK_SECRET_KEY or "").startswith("sk_test_")


def _error_message(resp: httpx.Response) -> str:
    """Return Paystack's reason for an error, which may not be JSON."""
    try:
        return str(resp.json().get("message"))
    except (ValueError, AttributeError):
        return resp.text[:200]


def _get(path: str, params: dict | None = None) -> httpx.Response:
    if not settings.PAYSTACK_SECRET_KEY:
        raise AppError(
            "Payment service is not configured. Please contact support.",
            status_code=503,
        )
    try:
        with httpx.Client(timeout=15) as client:
            return client.get(
                f"{PAYSTACK_API}{path}",
                params=params,
                headers={"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}"},
            )
    except httpx.RequestError as exc:
        raise AppError(
            "Could not reach payment provider. Please try again.",
            status_code=503,
        ) from exc


def fetch_transaction(reference: str) -> dict | None:
    """Return Paystack's record of a transaction, or None if it has none."""
    resp = _get(f"/transaction/verify/{quote(reference, safe='')}")
    if resp.status_code in (400, 404):
        return None
    if resp.status_code != 200:
        logger.error("Paystack verify failed for %s: HTTP %s", reference, resp.status_code)
        raise AppError("Could not verify payment. Please try again.", status_code=502)
    return resp.json().get("data")


def list_banks() -> list[dict]:
    """Return active Nigerian banks as {name, code}, sorted by name (cached for a day)."""
    global _banks_cache

    if _banks_cache and time.monotonic() - _banks_cache[0] < _BANKS_TTL_SECONDS:
        return _banks_cache[1]

    resp = _get("/bank", {"currency": "NGN"})
    if resp.status_code != 200:
        logger.error(
            "Paystack bank list failed: HTTP %s: %s", resp.status_code, _error_message(resp)
        )
        raise AppError("Could not load the list of banks. Please try again.", status_code=502)

    # Paystack lists some codes more than once; a dropdown needs unique values.
    by_code: dict[str, dict] = {}
    for bank in resp.json()["data"]:
        if bank.get("active"):
            by_code.setdefault(bank["code"], {"name": bank["name"], "code": bank["code"]})

    if _is_test_mode():
        by_code.setdefault(_TEST_BANK["code"], _TEST_BANK)

    banks = sorted(by_code.values(), key=lambda b: b["name"].lower())
    _banks_cache = (time.monotonic(), banks)
    return banks


def resolve_account(account_number: str, bank_code: str) -> dict:
    """Look up the name on a bank account; raise if the bank or account is invalid."""
    bank = next((b for b in list_banks() if b["code"] == bank_code), None)
    if not bank:
        raise AppError("Please select a valid bank", status_code=400)

    resp = _get(
        "/bank/resolve",
        {"account_number": account_number, "bank_code": bank_code},
    )
    if resp.status_code in (400, 404, 422):
        logger.warning("Paystack could not resolve an account: %s", _error_message(resp))
        raise AppError(
            "Could not confirm this account. Check the bank and account number.",
            status_code=400,
        )
    if resp.status_code == 429:
        logger.warning("Paystack account resolve limit reached: %s", _error_message(resp))
        raise AppError(
            "Paystack's test-mode limit for checking real bank accounts has been reached. "
            f"Use {_TEST_BANK['name']}, code {_TEST_BANK['code']}, or try again tomorrow."
            if _is_test_mode()
            else "Too many account checks right now. Please wait a moment and try again.",
            status_code=429,
        )
    if resp.status_code != 200:
        logger.error(
            "Paystack account resolve failed: HTTP %s: %s",
            resp.status_code, _error_message(resp),
        )
        raise AppError(
            "Account confirmation is unavailable right now. Please try again.",
            status_code=502,
        )

    return {
        "bank_name": bank["name"],
        "bank_code": bank_code,
        "bank_account_number": account_number,
        "bank_account_name": resp.json()["data"]["account_name"],
    }


def create_transfer_recipient(
    *,
    name: str,
    account_number: str,
    bank_code: str,
) -> str:
    """
    Create a Nigerian bank transfer recipient.

    Returns the Paystack recipient_code.
    Paystack retrieves an existing record for duplicate account numbers.
    """
    payload = {
        "type": "nuban",
        "name": name,
        "account_number": account_number,
        "bank_code": bank_code,
        "currency": "NGN",
    }

    resp = _post("/transferrecipient", payload)

    if resp.status_code not in (200, 201):
        logger.error(
            "Paystack recipient creation failed: HTTP %s: %s",
            resp.status_code,
            _error_message(resp),
        )
        raise AppError(
            "Could not register the payout bank account with Paystack.",
            status_code=502,
        )

    data = resp.json().get("data") or {}
    recipient_code = data.get("recipient_code")

    if not recipient_code:
        logger.error("Paystack recipient response has no recipient_code")
        raise AppError(
            "Paystack did not return a valid transfer recipient.",
            status_code=502,
        )

    return recipient_code


def initiate_transfer(
    *,
    amount: int,
    recipient_code: str,
    reference: str,
    reason: str,
) -> dict:
    """
    Initiate a Nigerian bank transfer.

    Amount must be in kobo.
    The caller must persist the unique reference before calling this function.

    Never automatically retry this request after an uncertain outcome.
    """
    if amount <= 0:
        raise AppError("Transfer amount must be greater than zero.", status_code=400)

    if not recipient_code:
        raise AppError("A valid transfer recipient is required.", status_code=400)

    if not 16 <= len(reference) <= 50:
        raise AppError(
            "Transfer reference must contain between 16 and 50 characters.",
            status_code=400,
        )

    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-_")
    if any(char not in allowed for char in reference):
        raise AppError(
            "Transfer reference contains unsupported characters.",
            status_code=400,
        )

    payload = {
        "source": "balance",
        "amount": amount,
        "recipient": recipient_code,
        "reference": reference,
        "reason": reason[:100],
        "currency": "NGN",
    }

    resp = _post("/transfer", payload)

    if resp.status_code != 200:
        logger.error(
            "Paystack transfer initiation failed for %s: HTTP %s: %s",
            reference,
            resp.status_code,
            _error_message(resp),
        )
        raise AppError(
            "Paystack could not confirm transfer initiation. "
            "Check the transfer status before attempting another request.",
            status_code=502,
        )

    data = resp.json().get("data") or {}

    if not data.get("reference"):
        logger.error("Paystack transfer response has no reference")
        raise AppError(
            "Paystack returned an incomplete transfer response.",
            status_code=502,
        )

    if data["reference"] != reference:
        logger.error(
            "Paystack returned an unexpected transfer reference: %s",
            data["reference"],
        )
        raise AppError(
            "Paystack returned an unexpected transfer reference. "
            "Manual reconciliation is required.",
            status_code=502,
        )

    return data



def verify_transfer(reference: str) -> dict | None:
    """
    Retrieve Paystack's transfer record using its reference.

    Returns None only when Paystack responds that the transfer
    does not exist.

    Never initiate another transfer from this function.
    """
    if not isinstance(reference, str) or not reference.strip():
        raise AppError(
            "A valid transfer reference is required.",
            status_code=400,
        )

    reference = reference.strip()

    resp = _get(
        f"/transfer/verify/{quote(reference, safe='')}"
    )

    # A 404 means the requested transfer was not found.
    if resp.status_code == 404:
        return None

    # Other non-success responses must not be treated as missing transfers.
    if resp.status_code != 200:
        logger.error(
            "Paystack transfer verification failed for %s: HTTP %s: %s",
            reference,
            resp.status_code,
            _error_message(resp),
        )
        raise AppError(
            "Could not verify the transfer. Check its status before "
            "taking further action.",
            status_code=502,
        )

    try:
        response_data = resp.json()
    except ValueError as exc:
        logger.error(
            "Paystack returned invalid JSON when verifying transfer %s",
            reference,
        )
        raise AppError(
            "Paystack returned an invalid verification response.",
            status_code=502,
        ) from exc

    if not isinstance(response_data, dict):
        raise AppError(
            "Paystack returned an invalid verification response.",
            status_code=502,
        )

    data = response_data.get("data")

    if not isinstance(data, dict):
        raise AppError(
            "Paystack returned incomplete transfer information.",
            status_code=502,
        )

    if data.get("reference") != reference:
        logger.error(
            "Paystack transfer reference mismatch. Expected %s, received %s",
            reference,
            data.get("reference"),
        )
        raise AppError(
            "Paystack returned an unexpected transfer reference.",
            status_code=502,
        )

    return data



"""Paystack API client for payments, bank verification, and transfers."""
def _post(path: str, data: dict) -> httpx.Response:
    """Send an authenticated POST request to Paystack."""
    if not settings.PAYSTACK_SECRET_KEY:
        raise AppError(
            "Payment service is not configured. Please contact support.",
            status_code=503,
        )

    try:
        with httpx.Client(timeout=15) as client:
            return client.post(
                f"{PAYSTACK_API}{path}",
                json=data,
                headers={
                    "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
                    "Content-Type": "application/json",
                },
            )
    except httpx.RequestError as exc:
        logger.exception("Paystack POST request failed for %s", path)
        raise AppError(
            "The payment provider could not confirm the request outcome. "
            "Do not retry this operation until its status has been checked.",
            status_code=503,
        ) from exc