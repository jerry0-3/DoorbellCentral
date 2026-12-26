"""
Algorithmic calculator for Polish statutory public holidays (dni ustawowo wolne od pracy w Polsce).
Zero external dependencies; 100% offline/LAN.

Covers all holidays defined in:
  - Ustawa z dnia 18 stycznia 1951 r. o dniach wolnych od pracy
  - Ustawa z dnia 6 grudnia 2024 r. (dodająca Wigilię Bożego Narodzenia 24.12 od 2025 r.)
"""

from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

# Kod dnia używany w regułach harmonogramu dla polskich świąt (obok 0=Pn .. 6=Nd)
HOLIDAY_DAY_CODE = 7


def compute_easter_sunday(year: int) -> date:
    """Computes Gregorian Easter Sunday using Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def get_polish_public_holidays(year: int) -> Dict[date, str]:
    """Returns a mapping of `date -> Polish holiday name` for a given year."""
    easter = compute_easter_sunday(year)
    holidays: Dict[date, str] = {
        date(year, 1, 1): "Nowy Rok",
        date(year, 1, 6): "Święto Trzech Króli",
        easter: "Wielkanoc",
        easter + timedelta(days=1): "Poniedziałek Wielkanocny",
        date(year, 5, 1): "Święto Pracy",
        date(year, 5, 3): "Święto Konstytucji 3 Maja",
        easter + timedelta(days=49): "Zielone Świątki",
        easter + timedelta(days=60): "Boże Ciało",
        date(year, 8, 15): "Wniebowzięcie NMP / Święto Wojska Polskiego",
        date(year, 11, 1): "Wszystkich Świętych",
        date(year, 11, 11): "Narodowe Święto Niepodległości",
    }
    if year >= 2025:
        holidays[date(year, 12, 24)] = "Wigilia Bożego Narodzenia"
    holidays[date(year, 12, 25)] = "Boże Narodzenie (pierwszy dzień)"
    holidays[date(year, 12, 26)] = "Boże Narodzenie (drugi dzień)"

    return dict(sorted(holidays.items(), key=lambda kv: kv[0]))


def is_polish_public_holiday(d: date) -> Tuple[bool, Optional[str]]:
    """Checks whether date `d` is a Polish statutory public holiday."""
    name = get_polish_public_holidays(d.year).get(d)
    return (name is not None), name


def effective_routing_day(d: date) -> Tuple[int, Optional[str]]:
    """
    Returns `(HOLIDAY_DAY_CODE=7, holiday_name)` if `d` is a Polish public holiday,
    otherwise `(d.weekday() in 0..6, None)`.
    """
    is_hol, name = is_polish_public_holiday(d)
    if is_hol:
        return HOLIDAY_DAY_CODE, name
    return d.weekday(), None


def list_holidays_for_api(year: int) -> List[Dict[str, str]]:
    """Formats Polish statutory public holidays for `year` as JSON-serializable date/name pairs."""
    return [
        {"date": dt.isoformat(), "name": name}
        for dt, name in get_polish_public_holidays(year).items()
    ]
