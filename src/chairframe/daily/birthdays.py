"""Birthdays in calendars: whose it is, when the title says so clearly ("Emmas bursdag", "Jonas turns 40").

A party, a present to buy or a public "birthday" is not one: such an event stays among the plans, as it was written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WORD = r"(?:bursdag(?:en)?|fødselsdag(?:en)?|gebursdag(?:en)?|birthday|bday|b-day)\b"
_NAME = r"(?P<name>[^\W\d_][^\d,:;!?()/\\|@]*?)"
_AGE = r"(?P<age>\d{1,3})"
_FORMS = [
    re.compile(p, re.I)
    for p in (
        rf"{_NAME}\s+(?:har|sin|has a|has)?\s*{_AGE}[.-]?\s*(?:års|years?|st|nd|rd|th)?[\s-]*{_WORD}",
        rf"{_NAME}\s+(?:har\s+|sin\s+|has a\s+|has\s+)?{_WORD}(?:\s+{_AGE}(?:\s*(?:år|years?))?)?",
        rf"(?:gratulerer med |happy )?{_WORD}\s*(?::|-|–|for|til)?\s*{_NAME}(?:\s+{_AGE}(?:\s*(?:år|years?))?)?",
        rf"{_NAME}\s+(?:fyller|turns|blir)\s+{_AGE}(?:\s*(?:år|years?(?: old)?))?",
        rf"{_NAME}\s+fyller år",
    )
]
_ONLY_A_NAME = re.compile(rf"{_NAME}(?:\s+{_AGE}(?:\s*(?:år|years?))?)?", re.I)
_IN_BRACKETS = re.compile(r"\s*[(\[]\s*(?:f\.?|født|born|b\.?|\*)?\s*(\d{1,4})\s*(?:år|years?)?\s*[)\]]\s*$", re.I)
_CALENDAR = re.compile(r"bursdag|fødselsdag|birthday", re.I)
# Words that make it something else: a party, a chore, a holiday, or nobody by name.
_NOT_WORDS = (
    "hos med på i fra kjøp kjøpe handle bestill bestille bake lag lage husk invitasjon invitasjoner gave gaver kake "
    "fest feire feiring selskap selskapet party gift gifts cake buy order plan at with from the a an my your our "
    "his her their min mitt mine din ditt vår våre hans hennes deres felles klassens barnas kong kongen kongens "
    "dronning dronningen dronningens kronprins kronprinsen kronprinsesse kronprinsessen prins prinsesse king king's "
    "kings queen queen's queens emperor emperor's president presidents washington's washington lincoln's lincoln "
    "buddha buddha's jesus prophet prophet's guru gandhi's gandhi firmaet firma bedriften company avlyst "
    "cancelled canceled middag lunsj dinner lunch besøk bryllupsdag anniversary jubileum hotell hotel"
)
_NOT = frozenset(_NOT_WORDS.split())
# Names that end in s: "Jonas bursdag" is Jonas's, "Emmas bursdag" is Emma's.
_WITH_S_NAMES = (
    "agnes alexis amos anders andreas boris carlos chris claus curtis dennis denis doris elias elis ellis frans "
    "francis gladys hannes hans hermes iris jacques james janis jens johannes jonas josias julius klaus kris lars "
    "laurits lewis linus lis lois louis lucas lukas magnus marcus marius markus mathias mats matias mattias mavis "
    "morris moses nicholas nicolas niklas nikolas nils otis phyllis rasmus silas simonas syvers theis thomas tobias "
    "tomas travis truls ulysses zakarias nes ås"
)
_WITH_S = frozenset(_WITH_S_NAMES.split())


@dataclass(frozen=True, slots=True)
class Found:
    name: str
    age: int | None = None  # as the title says; only right the year it was written for
    born: int | None = None


def is_birthday_calendar(name: str) -> bool:
    return bool(_CALENDAR.search(name))


def find(title: str, own_calendar: bool = False) -> Found | None:
    """Whose birthday this is, or None when it is not clearly one. In a calendar of birthdays a name is enough."""
    if len(title) > 100:
        return None
    text = "".join(c if c.isalnum() or c in " .,:;!?()[]/\\|@'’`´-–+&*" else " " for c in title)  # no 🎂
    text = " ".join(text.replace("’", "'").replace("´", "'").replace("`", "'").split()).strip(" !.-–")
    age = born = None
    if m := _IN_BRACKETS.search(text):
        n = int(m[1])
        if 1900 <= n <= 2100:
            born = n
        elif n < 130:
            age = n
        text = text[: m.start()].strip(" !.-–")
    for form in (*_FORMS, *([_ONLY_A_NAME] if own_calendar else [])):
        m = form.fullmatch(text)
        if not m:
            continue
        name = _name(m["name"], text[m.end("name") :])
        if name is None:
            continue
        if "age" in m.re.groupindex and m["age"]:
            age = int(m["age"])
        return Found(name, age if age and age < 130 else None, born)
    return None


def _name(text: str, after: str) -> str | None:
    words = text.strip(" -–.").split()
    if not 1 <= len(words) <= 5 or any(w.lower().strip(".") in _NOT for w in words):
        return None
    last = words[-1]
    if re.match(rf"\s+(?:\d|{_WORD})", after, re.I):  # directly before "bursdag" or "8-årsdag": whose
        if last.lower().endswith("'s"):
            last = last[:-2]
        elif last.endswith("'") or (last[-1:] == "s" and last[-2:] != "ss" and last.lower() not in _WITH_S):
            last = last[:-1]
    words[-1] = last
    return " ".join(words) if last else None


def person(name: str) -> str:
    """The name in an occasion that people named themselves: "Emmas bursdag" is Emma's, "Emma" is as it is."""
    found = find(name)
    return found.name if found else name.strip()


def _keys(name: str) -> tuple[str, ...]:
    return tuple(w.rstrip("s'") or w for w in re.findall(r"[^\W_]+", name.casefold()))


def same(a: str, b: str) -> bool:
    """Whether two names, on the same day, are the same person: "Emma" and "Emma Hansen"."""
    x, y = _keys(a), _keys(b)
    if not x or not y:
        return x == y
    few, many = sorted((x, y), key=len)
    return few[0] == many[0] and set(few) <= set(many)
