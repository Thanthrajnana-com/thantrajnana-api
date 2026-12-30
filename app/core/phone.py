"""Mobile numbers, checked and saved in one form so the same number can't be registered twice.

The website and both studios check the same rule before they send the form (`isMobileNumber`
in their `mobile.ts`), so change it in all four places.
"""

import re

_SEPARATORS = re.compile(r"[\s().-]")
# Ten digits starting with 6 to 9, on their own or after +91, 91 or 0.
_INDIAN = re.compile(r"(?:\+?91|0)?([6-9][0-9]{9})")
# Any other country: + and the country code, 8 to 15 digits in all.
_OTHER = re.compile(r"\+(?!91)[1-9][0-9]{7,14}")


def normalise_mobile(value: str) -> str:
    """The number as "+919876543210", however it was typed. ValueError if it isn't a mobile number."""
    number = _SEPARATORS.sub("", value)
    if indian := _INDIAN.fullmatch(number):
        return f"+91{indian[1]}"
    if _OTHER.fullmatch(number):
        return number
    raise ValueError("Enter a valid mobile number")


def saved_forms(number: str) -> list[str]:
    """How a number from `normalise_mobile` may be saved: accounts made before it kept what was typed."""
    if not number.startswith("+91"):
        return [number]
    digits = number.removeprefix("+91")
    return [number, digits, f"0{digits}", f"91{digits}"]
