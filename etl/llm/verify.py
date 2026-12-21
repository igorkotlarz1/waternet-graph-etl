"""Verifier for LLM-generated text: every number and object ID must come from the facts JSON.

The project rule is that the LLM never invents data. `Facts.from_json` collects the numbers
and IDs of the JSON that the text must describe; `verify_text` tokenizes the text and reports
every token that is not in the facts, so the caller can send it back as feedback.

Tokenizer rules:
1. Ordered-list markers at the start of a line (`1. `, `2) `, `  3. `) and Markdown heading
   markers (`#` to `######`) are removed first.
2. An ID token is a maximal run of `[A-Za-z0-9_-]` with at least one letter and at least one
   digit, e.g. `V07`, `J-10`, `P_5`, `Net3`, `10a`. Its digits are not numbers. A trailing
   `-` or `_` is stripped.
3. Otherwise a number is digits with optional thousands separators and decimals: `1,234` is
   1234, `1 234` is two numbers, `12.50` is 12.5, `12.5%` is 12.5. Signs are ignored (`-3`
   is 3), a sentence-final period is not a decimal point (`was 12.` is 12) and a range such
   as `20-3000` gives 20 and 3000. Numbers are compared as normalized `Decimal` values, so
   `12.50`, `12.5` and `12.500` are equal and `100` equals `1E+2`.
4. Purely alphabetic words are never checked, because they cannot be told apart from prose.

An ID token that is not in the facts is still accepted in two cases, so that ordinary prose
is not rejected: a compound joined by `-` whose every part is known (`V07-V16`, `Net3-based`:
each part is a known ID, a known number or a plain word), and a number with a unit written
without a space (`5m`, `120mm`), checked as its number.

Limitations: `.5`, decimal commas and scientific notation are not read as numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

# An ID: a run of ID characters that contains at least one letter and at least one digit.
_ID = r"(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]+"
# A number: digits with thousands separators (a comma followed by three digits) and decimals.
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\d)|\d+(?:\.\d+)?"
_TOKEN = re.compile(rf"(?P<id>{_ID})|(?P<number>{_NUMBER})", re.ASCII)

# A number followed by a short lower-case unit written without a space, e.g. `5m`, `120mm`.
_NUMBER_WITH_UNIT = re.compile(r"(\d+(?:\.\d+)?)[a-z]{1,3}", re.ASCII)

# Ordered-list markers and Markdown heading markers at the start of a line.
_MARKER = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|\d{1,3}[.)][ \t]+)+", re.MULTILINE)


def _canonical(written: str) -> Decimal:
    """Numeric value of a number as written in text or JSON: no sign, no trailing zeros."""
    return abs(Decimal(written.replace(",", ""))).normalize()


def _scan(text: str) -> list[tuple[str, Decimal | None]]:
    """Tokens of `text` in order of appearance, as `(as written, value)`; IDs have no value."""
    tokens: list[tuple[str, Decimal | None]] = []
    for match in _TOKEN.finditer(_MARKER.sub("", text)):
        if match.group("id") is None:
            tokens.append((match.group(), _canonical(match.group())))
        else:
            tokens.append((match.group().rstrip("-_"), None))
    return tokens


def extract_tokens(text: str) -> tuple[list[Decimal], list[str]]:
    """Tokenize `text` into numbers and IDs, each in order of appearance, duplicates kept.

    Args:
        text: Text to tokenize, typically a report written by an LLM.

    Returns:
        The numbers as normalized `Decimal` values and the IDs as written in the text.
    """
    tokens = _scan(text)
    numbers = [value for _, value in tokens if value is not None]
    ids = [written for written, value in tokens if value is None]
    return numbers, ids


@dataclass(frozen=True)
class Facts:
    """Numbers and IDs that LLM-generated text may contain, all taken from the facts JSON.

    Attributes:
        numbers: Numeric values in canonical form: no sign, no trailing zeros.
        ids: IDs as written in the JSON; matching is case-sensitive.
    """

    numbers: frozenset[Decimal]
    ids: frozenset[str]

    @classmethod
    def from_json(cls, data: object) -> Facts:
        """Collect every number and ID in `data`.

        Walks dicts (keys and values), lists and scalars. Ints and floats (not booleans)
        become numbers. Strings are tokenized like generated text; a string without
        whitespace is also an ID as a whole, so an object ID such as `10` or `Lake` is
        known even when the tokenizer finds no token in it.

        Args:
            data: Parsed facts JSON, the result of `json.loads`.

        Returns:
            The facts for `verify_text`.
        """
        numbers: set[Decimal] = set()
        ids: set[str] = set()
        _collect(data, numbers, ids)
        return cls(frozenset(numbers), frozenset(ids))


def _collect(data: object, numbers: set[Decimal], ids: set[str]) -> None:
    """Add every number and ID found in `data` to `numbers` and `ids`."""
    if isinstance(data, dict):
        for key, value in data.items():
            _collect(key, numbers, ids)
            _collect(value, numbers, ids)
    elif isinstance(data, (list, tuple)):
        for item in data:
            _collect(item, numbers, ids)
    elif isinstance(data, str):
        found_numbers, found_ids = extract_tokens(data)
        numbers.update(found_numbers)
        ids.update(found_ids)
        stripped = data.strip()
        if stripped and not any(char.isspace() for char in stripped):
            ids.add(stripped)
    elif isinstance(data, bool) or data is None:
        pass  # JSON true, false and null are not numbers
    elif isinstance(data, (int, float)):
        numbers.add(_canonical(str(data)))


@dataclass(frozen=True)
class Verification:
    """Result of checking a text against the facts.

    Attributes:
        unknown_numbers: Numbers in the text that are not in the facts, as written.
        unknown_ids: IDs in the text that are not in the facts, as written.
    """

    unknown_numbers: tuple[str, ...]
    unknown_ids: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Whether the text contains only numbers and IDs from the facts."""
        return not self.unknown_numbers and not self.unknown_ids

    def feedback(self) -> str:
        """One English sentence naming the rejected tokens; empty when `ok`."""
        if self.ok:
            return ""
        rejected = ", ".join([*self.unknown_numbers, *self.unknown_ids])
        return (
            f"These values do not appear in the data: {rejected}. "
            "Use only numbers and IDs from the JSON."
        )


def verify_text(text: str, facts: Facts) -> Verification:
    """Check every number and ID in `text` against `facts`.

    Args:
        text: Text written by an LLM.
        facts: Numbers and IDs the text may contain.

    Returns:
        The unknown numbers and IDs as written in the text, deduplicated and in order of
        first appearance.
    """
    unknown_numbers: list[str] = []
    unknown_ids: list[str] = []
    for written, value in _scan(text):
        if value is None:
            if not _known_id(written, facts) and written not in unknown_ids:
                unknown_ids.append(written)
        elif value not in facts.numbers and written not in unknown_numbers:
            unknown_numbers.append(written)
    return Verification(tuple(unknown_numbers), tuple(unknown_ids))


def _known_id(written: str, facts: Facts) -> bool:
    """Whether an ID token is in the facts, as a whole, as a known compound or as number+unit."""
    if written in facts.ids:
        return True
    unit = _NUMBER_WITH_UNIT.fullmatch(written)
    if unit is not None:
        return _canonical(unit.group(1)) in facts.numbers
    parts = [part for part in written.split("-") if part]
    if len(parts) < 2:
        return False
    return all(
        part.isalpha()
        or part in facts.ids
        or (part.isdigit() and _canonical(part) in facts.numbers)
        or _known_id(part, facts)
        for part in parts
    )
