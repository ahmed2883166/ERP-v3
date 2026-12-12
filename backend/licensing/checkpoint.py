"""شهود الوقت المحليون: يكشفون رجوع ساعة الجهاز بلا سيرفر وبلا إنترنت.

أربعة شهود مستقلين، وكل واحد فيهم وحده يكفي للحكم:

1. ملفات الحالة — تُكتب في مجلد النسخ ومجلد الترخيص ومجلد المستخدم، فلا يكفي
   حذف واحد.
2. صف `LicenseCheckpoint` في قاعدة البيانات — يُحدَّث في كل تشغيل ناجح.
3. أحدث حدث في سجل التدقيق (`audit.AuditLog.created_at`) — بيانات عمل حقيقية
   غير قابلة للتعديل ولا الحذف عبر التطبيق، فتكشف أن الوقت الحقيقي تجاوزها.
4. أحدث ملف في مجلد النسخ الاحتياطية — زمن تعديل الملف يضعه نظام الملفات
   بساعة صحيحة وقت إنشائه، ولا يتغير بلفّ الساعة لاحقًا.

القاعدة: لو أي شاهد يسبق «الآن» بأكثر من هامش بسيط، فالوقت رجع — والبرنامج
يرفض التشغيل. الهامش موجود لأن فروق التوقيت والساعة البيولوجية للأجهزة
تُنتج فروقًا صغيرة مشروعة.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings

from . import state

_logger = logging.getLogger("erp.licensing")

# هامش التسامح: أوسع من أي فرق توقيت مشروع، وأضيق من أي محاولة تمديد جدية.
TOLERANCE = timedelta(hours=36)


@dataclass(frozen=True)
class Witness:
    """شاهد واحد على الوقت الحقيقي."""

    name: str
    moment: datetime | None
    detail: str = ""

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "moment": self.moment.isoformat() if self.moment else "",
            "detail": self.detail,
        }


def _aware(value) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _dirs() -> dict:
    license_path = Path(getattr(settings, "LICENSE_FILE", "") or (Path(settings.BASE_DIR) / "license" / "license.lic"))
    return {
        "backup_dir": str(getattr(settings, "BACKUP_DIR", "") or ""),
        "license_dir": str(license_path.parent),
    }


def gather() -> list[Witness]:
    """كل الشهود المتاحين الآن — الغائب منهم لا يُحسب، ووجوده ليس شرطًا."""
    dirs = _dirs()
    witnesses: list[Witness] = []
    home = bool(getattr(settings, "LICENSING_HOME_WITNESS", True))
    for path in state.state_paths(backup_dir=dirs["backup_dir"], license_dir=dirs["license_dir"], home=home):
        witnesses.append(Witness("state_file", state.read_moment(path), str(path)))
    witnesses.append(_backup_witness(dirs["backup_dir"]))
    witnesses.extend(_db_witnesses())
    return witnesses


def _backup_witness(directory: str) -> Witness:
    newest = None
    newest_path = ""
    try:
        for item in Path(directory).glob("**/*"):
            try:
                if not item.is_file():
                    continue
                mtime = datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc)
            except OSError:
                continue
            if newest is None or mtime > newest:
                newest, newest_path = mtime, str(item)
    except OSError:
        pass
    return Witness("backup_file", newest, newest_path or str(directory))


def _db_witnesses() -> list[Witness]:
    if not getattr(settings, "LICENSING_DB_WITNESS", True):
        return []
    found: list[Witness] = []
    try:
        from audit.models import AuditLog

        newest = AuditLog.objects.order_by("-created_at").values_list("created_at", flat=True).first()
        found.append(Witness("audit_log", _aware(newest), "أحدث حدث في سجل التدقيق"))
    except Exception as exc:  # noqa: BLE001 — شاهد اختياري: تعذّره ليس دليل رجوع
        found.append(Witness("audit_log", None, f"غير متاح ({exc.__class__.__name__})"))
    try:
        from .models import LicenseCheckpoint

        row = LicenseCheckpoint.objects.filter(pk=1).values("last_seen").first()
        found.append(Witness("db_checkpoint", _aware((row or {}).get("last_seen")), "نقطة تفتيش قاعدة البيانات"))
    except Exception as exc:  # noqa: BLE001
        found.append(Witness("db_checkpoint", None, f"غير متاح ({exc.__class__.__name__})"))
    return found


def evaluate(witnesses: list[Witness], now: datetime) -> Witness | None:
    """يعيد أقوى شاهد يثبت أن الوقت رجع، أو None لو كل الشهود متسقون."""
    now = _aware(now) or datetime.now(timezone.utc)
    offender = None
    for witness in witnesses:
        if witness.moment is None:
            continue
        if witness.moment - now > TOLERANCE and (offender is None or witness.moment > offender.moment):
            offender = witness
    return offender


def record(now: datetime) -> None:
    """يسجّل اللحظة الحالية في كل الشهود القابلة للكتابة — بلا إنقاص أي قيمة."""
    dirs = _dirs()
    home = bool(getattr(settings, "LICENSING_HOME_WITNESS", True))
    for path in state.state_paths(backup_dir=dirs["backup_dir"], license_dir=dirs["license_dir"], home=home):
        state.write_moment(path, now)
    if not getattr(settings, "LICENSING_DB_WITNESS", True):
        return
    try:
        from django.db.models import F

        from .models import LicenseCheckpoint

        row = LicenseCheckpoint.objects.filter(pk=1).first()
        if row is None:
            LicenseCheckpoint.objects.create(pk=1, last_seen=now, first_seen=now, seen_count=1)
        elif now > row.last_seen:
            LicenseCheckpoint.objects.filter(pk=1).update(last_seen=now, seen_count=F("seen_count") + 1)
        else:
            LicenseCheckpoint.objects.filter(pk=1).update(seen_count=F("seen_count") + 1)
    except Exception as exc:  # noqa: BLE001 — الجدول قد لا يكون موجودًا قبل migrate
        _logger.debug("licensing: تعذّر تسجيل نقطة التفتيش: %s", exc)
