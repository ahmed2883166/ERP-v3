"""صيغة العرض الموحّدة للتاريخ في الرسائل التي يراها المستخدم.

نفس صيغة الشاشة: dd/mm/yyyy، وللوقت dd/mm/yyyy hh:mm، بأرقام لاتينية.
الرسائل التي يبنيها الخادم (تنبيهات، أخطاء تحقق، نصوص مساعدة) تمر من هنا
حتى لا يظهر تاريخ ISO في الواجهة.
"""

from __future__ import annotations

import datetime as _dt
import re

_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?")


def fmt_date_ar(value) -> str:
    """تاريخ للعرض: dd/mm/yyyy — والوقت يُضاف إن كان للقيمة ساعة."""
    if value is None or value == "":
        return "—"
    if isinstance(value, _dt.datetime):
        if (value.hour, value.minute) == (0, 0):
            return value.strftime("%d/%m/%Y")
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, _dt.date):
        return value.strftime("%d/%m/%Y")
    match = _ISO.match(str(value).strip())
    if match:
        day, month, year, hour, minute = match.groups()
        if hour and minute:
            return f"{day}/{month}/{year} {hour}:{minute}"
        return f"{day}/{month}/{year}"
    return str(value)


def fmt_datetime_ar(value) -> str:
    """تاريخ ووقت للعرض: dd/mm/yyyy hh:mm (والفارغ شرطة)."""
    if value is None or value == "":
        return "—"
    if isinstance(value, _dt.datetime):
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, _dt.date):
        return value.strftime("%d/%m/%Y")
    text = str(value).strip()
    match = _ISO.match(text)
    if match:
        day, month, year, hour, minute = match.groups()
        if hour and minute:
            return f"{day}/{month}/{year} {hour}:{minute}"
        return f"{day}/{month}/{year}"
    return text
