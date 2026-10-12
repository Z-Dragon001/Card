from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any


EMPTY_MARKERS = {"", "none", "null", "nan", "无", "暂无", "-", "--"}


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    result = unicodedata.normalize("NFKC", str(value)).strip()
    return "" if result.lower() in EMPTY_MARKERS else result


def compact(value: Any) -> str:
    return re.sub(r"[\s\-—_·,，。.;；:：()（）\[\]【】]+", "", text(value)).lower()


def identifier(value: Any) -> str:
    return re.sub(r"\s+", "", text(value)).upper()


def phone(value: Any) -> str:
    digits = re.sub(r"\D", "", text(value))
    if digits.startswith("86") and len(digits) == 13:
        digits = digits[2:]
    return digits


def valid_phone(value: Any) -> bool:
    return bool(re.fullmatch(r"1\d{10}", phone(value)))


def valid_person_id(value: Any) -> bool:
    value = identifier(value)
    if not re.fullmatch(r"\d{17}[0-9X]", value):
        return False
    return len(set(value)) > 2


def person_key(id_value: Any, name_value: Any) -> str:
    id_text = identifier(id_value)
    if valid_person_id(id_text):
        return f"id:{id_text}"
    name_text = compact(name_value)
    return f"name:{name_text}" if name_text else ""


def address(value: Any) -> str:
    value = compact(value)
    return re.sub(r"(寄送地址|邮寄地址|收件地址|地址)", "", value)


def mailing_address(value: Any, removable_values: tuple[str, ...] = ()) -> str:
    """Extract a comparable address from a free-form mailing field."""
    raw = text(value)
    if not raw:
        return ""
    raw = re.sub(r"(?:收件人|联系人|联系电话|手机|电话)[:：]?", "", raw)
    raw = re.sub(r"(?:\+?86[- ]?)?1\d{10}", "", raw)
    for removable in removable_values:
        if removable:
            raw = raw.replace(text(removable), "")
    return address(raw)


def region(value: Any) -> str:
    raw = text(value)
    matches = re.findall(r"[^省市区县]{1,12}(?:省|市|区|县)", raw)
    if matches:
        return "".join(matches[:3])
    return address(raw)[:8]


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    raw = text(value)
    if not raw:
        return None
    for fmt in (
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def failed_status(value: Any) -> bool | None:
    raw = compact(value)
    if not raw:
        return None
    if any(token in raw for token in ("不通过", "未通过", "失败", "异常", "不匹配")):
        return True
    if any(token in raw for token in ("通过", "正常", "匹配", "成功")):
        return False
    return None


def mask(value: str, keep_start: int = 2, keep_end: int = 2) -> str:
    value = text(value)
    if len(value) <= keep_start + keep_end:
        return "*" * len(value)
    return f"{value[:keep_start]}{'*' * (len(value) - keep_start - keep_end)}{value[-keep_end:]}"
