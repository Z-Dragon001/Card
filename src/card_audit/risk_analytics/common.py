"""Date helpers shared by the builders and the queries. All business dates are Beijing calendar days."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from card_audit.enterprise_profiles import credit_key  # noqa: F401  (re-exported: the one normalisation of 统一社会信用代码)
from card_audit.enterprise_risk import CANCELLED_STATUS  # noqa: F401

CST = timezone(timedelta(hours=8))
_DATE = re.compile(r'(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})')
_COMPACT = re.compile(r'^(\d{4})(\d{2})(\d{2})$')


def today_cn() -> date:
    return datetime.now(CST).date()


def to_date(value) -> date | None:
    """A date from a date, datetime, ISO string or Qichacha-style text. Aware timestamps become Beijing days."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return (value.astimezone(CST) if value.tzinfo else value).date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    if re.search(r'(Z|[+-]\d{2}:?\d{2})$', text) and 'T' in text:
        try:
            return to_date(datetime.fromisoformat(text.replace('Z', '+00:00')))
        except ValueError:
            pass
    match = _DATE.search(text) or _COMPACT.match(text)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def normalize_date(value) -> str | None:
    parsed = to_date(value)
    return parsed.isoformat() if parsed else None


def iso(value) -> str | None:
    """ISO text of a datetime/date, or None."""
    return value.isoformat() if value else None


def month_range(start: date, end: date) -> list[str]:
    out, cursor = [], date(start.year, start.month, 1)
    while cursor <= end:
        out.append(cursor.strftime('%Y-%m'))
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return out
