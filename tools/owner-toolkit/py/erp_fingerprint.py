#!/usr/bin/env python3
"""بصمة ميزان المراجعة قبل التحديث وبعده — «الداتا زي ما هي» رقم لا انطباع.

الغرض: التحديث ينسخ كودًا ويشغّل `migrate`. المطلوب دليل أن أرقام العميل
لم تتغيّر. البصمة تلخّص كل أرصدة الحسابات (مدين/دائن لكل حساب في كل شركة)
في بصمة SHA-256 واحدة، فمقارنة قبل/بعد تكشف أي حركة قيد واحدة.

تُشغَّل داخل التثبيت المستهدف (لا داخل الأداة) لأنها تحتاج نماذج البرنامج
وقاعدته:
    python erp_fingerprint.py --install "<مجلد التثبيت>" [--json]

قواعد التصميم:
  * قراءة فقط: لا كتابة ولا تحديث ولا معاملة تُثبَّت.
  * لا تعتمد على أوامر إدارة قد تكون غائبة في نسخة قديمة: تستورد النماذج
    من التطبيق نفسه عبر `apps.get_model`.
  * تتحمّل اختلاف النسخ: تبحث عن أسماء الحقول بدل افتراضها، وتتخطى ما لا
    يوجد بدل الفشل — نسخة قديمة بلا حقل `branch` لا تُفشل الفحص.
  * أي فشل يُطبع بالعربية على stderr بكود خروج 1، فيقرأه المستدعي كتحذير
    لا كنجاح صامت.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from decimal import Decimal
from pathlib import Path


class FingerprintError(Exception):
    """خطأ مقروء بالعربية."""


def _install_backend(install: Path) -> Path:
    backend = install / "backend"
    if (backend / "manage.py").is_file():
        return backend
    raise FingerprintError(f"مجلد التثبيت لا يحتوي backend/manage.py: {install}")


def _setup_django(backend: Path) -> None:
    """تهيئة Django على إعدادات التثبيت نفسه (`.env` في جذر التثبيت)."""
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")
    import django  # noqa: PLC0415 — الاستيراد بعد ضبط المسار عمدًا

    django.setup()


def _model(app_label: str, name: str):
    from django.apps import apps  # noqa: PLC0415

    try:
        return apps.get_model(app_label, name)
    except LookupError as exc:  # pragma: no cover - نسخة بلا النموذج
        raise FingerprintError(f"النموذج {app_label}.{name} غير موجود في هذا الإصدار: {exc}") from exc


def _field_names(model) -> set[str]:
    return {field.name for field in model._meta.get_fields() if getattr(field, "concrete", False)}


def _money(value) -> str:
    """نص ثابت لرقم عشري: لا صيغة عائمة ولا فواصل لغة تختلف بين الأجهزة."""
    if value is None:
        return "0.00"
    return str(Decimal(value).quantize(Decimal("0.01")))


def fingerprint(install: Path) -> dict:
    backend = _install_backend(install)
    _setup_django(backend)

    from django.db.models import Count, Sum  # noqa: PLC0415

    line_model = _model("accounting", "JournalLine")
    entry_model = _model("accounting", "JournalEntry")

    entry_fields = _field_names(entry_model)
    line_fields = _field_names(line_model)
    status_field = "status" if "status" in entry_fields else ("state" if "state" in entry_fields else "")
    posted_value = "POSTED" if status_field == "status" else "posted"

    lines = line_model.objects.all()
    entries = entry_model.objects.all()
    posted = entries
    if status_field:
        posted = entries.filter(**{status_field: posted_value})

    totals = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    debit_total = totals.get("debit") or Decimal("0")
    credit_total = totals.get("credit") or Decimal("0")

    # ميزان المراجعة الحقيقي: مدين/دائن مجمّعين لكل حساب في كل شركة.
    # الترتيب صريح، والقيَم نصية — فالبصمة لا تتغيّر بترتيب استعلام ولا بلغة.
    group_fields = ["entry__company_id", "account_id"]
    rows = (
        lines.values(*group_fields)
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by(*group_fields)
    )
    balances = []
    for row in rows.iterator():
        balances.append(
            [
                int(row.get("entry__company_id") or 0),
                int(row["account_id"]),
                _money(row.get("debit")),
                _money(row.get("credit")),
            ]
        )

    companies = []
    company_field = "company_id"
    per_company = (
        entries.values(company_field)
        .annotate(entries=Count("id", distinct=True))
        .order_by(company_field)
    )
    company_names = {}
    company_model = None
    try:
        company_model = _model("core", "Company")
    except FingerprintError:
        company_model = None
    if company_model is not None:
        for company in company_model.objects.all().iterator():
            company_names[int(company.pk)] = str(getattr(company, "name", "") or "")
    for row in per_company.iterator():
        company_id = int(row.get(company_field) or 0)
        companies.append(
            {
                "company_id": company_id,
                "company": company_names.get(company_id, ""),
                "entries": int(row["entries"] or 0),
            }
        )

    canonical = json.dumps(
        {"balances": balances, "companies": companies, "lines": lines.count()},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    return {
        "install": str(install),
        "entries": entries.count(),
        "posted_entries": posted.count(),
        "lines": lines.count(),
        "debit_total": _money(debit_total),
        "credit_total": _money(credit_total),
        "balanced": _money(debit_total) == _money(credit_total),
        "companies": companies,
        "accounts": len(balances),
        "digest": digest,
    }


def migration_count(install: Path) -> dict:
    """عدد الترحيلات المطبَّقة على قاعدة التثبيت — قبل التحديث وبعده.

    يُقرأ من جدول `django_migrations` نفسه، لا من عدد ملفات الهجرة: المهم
    ما طُبِّق فعلًا على قاعدة العميل.
    """
    backend = _install_backend(install)
    _setup_django(backend)
    from django.db import connection  # noqa: PLC0415

    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM django_migrations")
        row = cursor.fetchone()
        count = int(row[0]) if row else 0
        latest = ""
        try:
            cursor.execute("SELECT app, name FROM django_migrations ORDER BY id DESC LIMIT 1")
            last = cursor.fetchone()
            if last:
                latest = f"{last[0]}.{last[1]}"
        except Exception:  # noqa: BLE001 — العدد يكفي، وآخر هجرة معلومة إضافية
            latest = ""
    return {"install": str(install), "migrations": count, "latest": latest}


def compare(before: dict | None, after: dict | None) -> dict:
    """مقارنة بصمتين: ماذا تغيّر بالضبط، لا «مختلف» فقط."""
    if not before or not after:
        return {"available": False, "changed": False, "detail": "بصمة غير متاحة"}
    changed = before.get("digest") != after.get("digest")
    detail = "ميزان المراجعة لم يتغيّر"
    if changed:
        fields = []
        for key, label in (
            ("entries", "عدد القيود"),
            ("posted_entries", "القيود المرحّلة"),
            ("lines", "عدد السطور"),
            ("debit_total", "إجمالي المدين"),
            ("credit_total", "إجمالي الدائن"),
            ("accounts", "عدد الحسابات"),
        ):
            if str(before.get(key)) != str(after.get(key)):
                fields.append(f"{label}: {before.get(key)} ← {after.get(key)}")
        detail = "ميزان المراجعة تغيّر بعد التحديث" + ((" — " + "؛ ".join(fields)) if fields else "")
    return {
        "available": True,
        "changed": changed,
        "before_digest": before.get("digest"),
        "after_digest": after.get("digest"),
        "detail": detail,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="بصمة ميزان المراجعة لتثبيت ERP-v3.")
    parser.add_argument("--install", required=True, help="مجلد التثبيت (فيه backend/manage.py).")
    parser.add_argument("--json", action="store_true", help="إخراج JSON فقط (الافتراضي أيضًا).")
    parser.add_argument("--migrations", action="store_true", help="عدد الترحيلات المطبَّقة فقط (قبل/بعد migrate).")
    args = parser.parse_args(argv)
    try:
        install = Path(args.install).expanduser().resolve()
        payload = migration_count(install) if args.migrations else fingerprint(install)
    except FingerprintError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — الرسالة للمالك، لا أثر مكدّس
        print(f"تعذّر حساب بصمة ميزان المراجعة: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
