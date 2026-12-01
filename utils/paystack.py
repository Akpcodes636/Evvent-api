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
