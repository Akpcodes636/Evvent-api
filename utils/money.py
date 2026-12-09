"""
Money conversion at the API boundary.

The database, Paystack and all internal code work in **kobo** (integers).
The public API speaks **naira**: clients send and receive naira amounts, and
these annotated types convert at the schema layer so nothing else changes.

- ``NairaIn``:  request field. Accepts naira (e.g. 5000 or 2500.50) and stores
  the value on the model as kobo (500000 / 250050).
- ``NairaOut``: response field. Holds kobo on the model and serializes to
  naira (500000 -> 5000.0).
"""

from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BeforeValidator, PlainSerializer, WithJsonSchema


def naira_to_kobo(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("Amount must be a number in naira")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Amount must be a number in naira")
    if not amount.is_finite():
        raise ValueError("Amount must be a number in naira")
    if amount.as_tuple().exponent < -2:
        raise ValueError("Amount can have at most 2 decimal places")
    return int(amount * 100)


def kobo_to_naira(kobo: int) -> float:
    return float(Decimal(kobo) / 100)


_NAIRA_SCHEMA = {"type": "number", "description": "Amount in naira"}

NairaIn = Annotated[
    int,
    BeforeValidator(naira_to_kobo),
    WithJsonSchema(_NAIRA_SCHEMA, mode="validation"),
]

NairaOut = Annotated[
    int,
    PlainSerializer(kobo_to_naira, return_type=float),
    WithJsonSchema(_NAIRA_SCHEMA, mode="serialization"),
]
