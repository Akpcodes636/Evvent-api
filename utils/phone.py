import re
from typing import Annotated

from pydantic import AfterValidator

# Optional leading "+", then 7-15 digits (15 is the international maximum, E.164).
_PHONE = re.compile(r"\+?\d{7,15}")

PHONE_FORMAT_HINT = (
    "Phone number must contain only digits (with an optional leading +) "
    "and be 7 to 15 digits long, e.g. +2348012345678 or +447911123456"
)


def normalize_phone(value: str) -> str:
    """
    Validate a phone number from any country and return it without separators.

    Spaces and hyphens between digits are ignored; letters, other symbols and
    numbers that are too short or too long are rejected.
    """
    cleaned = re.sub(r"[\s-]", "", value.strip())

    if not _PHONE.fullmatch(cleaned):
        raise ValueError(PHONE_FORMAT_HINT)

    return cleaned


def _optional_phone(value: str | None) -> str | None:
    # Cart attendee forms are saved in progress, so a blank phone is allowed there.
    if value is None or not value.strip():
        return None
    return normalize_phone(value)


Phone = Annotated[str, AfterValidator(normalize_phone)]
OptionalPhone = Annotated[str | None, AfterValidator(_optional_phone)]
