"""تصدير شركة واحدة إلى ملف نسخة احتياطية مستقل.

المخرجات ملف ZIP واحد:
  manifest.json          — الترويسة: الإصدار، الوقت، عدد الصفوف لكل جدول،
                           البصمات (SHA-256)، إجماليات ميزان المراجعة،
                           وما استُثني من أسرار.
  data/<موديل>.jsonl     — صف واحد في كل سطر (JSON) لكل جدول يخص الشركة.
  files/<رقم>-<اسم>      — كل ملف/مرفق تابع للشركة (المرفقات وشعار الشركة).

لماذا JSON وليس pg_dump لشركة واحدة: pg_dump يعمل على قاعدة كاملة أو
مخطط كامل، لا على «صفوف شركة» داخل جداول مشتركة. التصدير هنا يقرأ
صفوف الشركة عبر نفس طبقة النماذج التي يقرأ بها البرنامج (فيعرف نطاق
كل جدول من الكود نفسه، لا من قائمة مكتوبة بيد)، ويحتفظ بمراجع الصفوف
(المفاتيح) كما هي حتى يعيد الاسترجاع ربطها بمفاتيح جديدة.

الأسرار لا تخرج أبدًا: كلمات المرور وتجزئات التوكنات والمفاتيح
مستثناة (company_graph.SECRET_FIELD_RE)، وتُذكر في الـmanifest ضمن
`excluded_fields` مع الموديلات المستثناة كليًا (`excluded_models`)،
فيعرف مالك النسخة ما يجب إعادة ضبطه بعد الاسترجاع.
"""

import hashlib
import json
import os
import subprocess
import tempfile
import zipfile
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

from . import company_graph

FORMAT_NAME = "erp-v3-company-backup"
FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
DATA_DIR = "data"
FILES_DIR = "files"


# إصدار البرنامج كما يُسجَّل في الـmanifest (git sha عند التصدير).
def git_sha():
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(Path(settings.BASE_DIR).parent),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return (out.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


class CompanyBackupError(ValueError):
    """خطأ في تصدير/استرجاع نسخة شركة — يُعرض للمستخدم كما هو."""


# ---------------------------------------------------------------- الترميز


def _encode_value(field, value):
    """قيمة الحقل بصيغة JSON قابلة للاسترجاع.

    الأرقام العشرية والتواريخ تُحفظ نصًّا (لا float) حتى لا تفقد دقة
    الكسور العشرية في المبالغ المحاسبية.
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return {"__bytes__": value.hex()}
    if hasattr(value, "hex") and value.__class__.__name__ in {"UUID"}:
        return str(value)
    return value


def row_to_dict(model, row, excluded):
    """صف واحد → قاموس {اسم الحقل: قيمة}، بلا الحقول المستثناة."""
    out = {}
    for field in model._meta.concrete_fields:
        if field.name in excluded:
            continue
        value = getattr(row, field.attname, None)
        if field.get_internal_type() in {"FileField", "ImageField"}:
            # FieldFile → اسم التخزين نصًّا (المحتوى يُجمع في files/).
            value = getattr(value, "name", "") or ""
        out[field.attname] = _encode_value(field, value)
    return out


# ---------------------------------------------------------------- الملفات


def _file_fields(model):
    """حقول الملفات في موديل (FileField/ImageField)."""
    for field in model._meta.concrete_fields:
        if field.get_internal_type() in {"FileField", "ImageField"}:
            yield field


def collect_file_entries(company, rows_by_model):
    """كل ملف تابع للشركة، مع صفّه الأصلي (لربطه بعد الاسترجاع).

    كل عنصر: {model, field, row_id, storage_name, original_name}. التكرار
    يُستبعد بمسار التخزين: ملف واحد لا يُكتب مرتين في النسخة.
    """
    entries = []
    seen = set()
    for label, rows in rows_by_model.items():
        model = apps.get_model(label)
        fields = list(_file_fields(model))
        if not fields:
            continue
        for row in rows:
            for field in fields:
                name = row.get(field.attname) or ""
                if not name or name in seen:
                    continue
                seen.add(name)
                entries.append(
                    {
                        "model": label,
                        "field": field.name,
                        "row_id": row.get("id"),
                        "storage_name": name,
                        "original_name": row.get("original_name") or Path(name).name,
                    }
                )
    return entries


def _storage_path(name):
    """مسار الملف على القرص (لملف التخزين الافتراضي)."""
    storage = apps.get_model("core.Company")._meta.get_field("logo").storage
    try:
        return Path(storage.path(name))
    except (NotImplementedError, ValueError):
        return None


# ---------------------------------------------------------------- ميزان المراجعة


def trial_balance(company):
    """إجماليات ميزان المراجعة لشركة: مدين/دائن ونص بصمة السطور.

    تُستخدم للتحقق بعد الاسترجاع: نفس الحسابات بنفس الأرصدة = نفس
    الميزان، ولو اختلفت المفاتيح. البصمة مبنية على كود الحساب (ثابت
    بين النسخة والوجهة) لا على معرّفه.
    """
    from accounting.models import JournalLine

    rows = (
        JournalLine.objects.filter(entry__company=company, entry__status="POSTED")
        .values("account__code")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("account__code")
    )
    lines = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    for row in rows:
        debit = row["debit"] or Decimal("0")
        credit = row["credit"] or Decimal("0")
        total_debit += debit
        total_credit += credit
        lines.append([row["account__code"], str(debit), str(credit)])
    digest = hashlib.sha256(json.dumps(lines, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {
        "accounts": len(lines),
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "sha256": digest,
    }


# ---------------------------------------------------------------- التصدير


def _jsonl_bytes(rows):
    chunks = []
    for row in rows:
        chunks.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
        chunks.append("\n")
    return "".join(chunks).encode("utf-8")


# المراجع العامة التي تُنقل مع الحزمة بمفتاحها الطبيعي، فتُسترجع على أي تنصيب
# ولو اختلفت مفاتيحها الرقمية. المفتاح الطبيعي هو ما يميّز الصف فعلاً.
GLOBAL_NATURAL_KEYS = {
    "core.Currency": ("code",),
    "modules.Module": ("code",),
    "modules.ActivityType": ("code",),
    "contenttypes.ContentType": ("app_label", "model"),
}
# موديلات عامة يجوز إنشاؤها في الوجهة إن غابت: بذور قياسية لا بيانات عميل.
GLOBAL_CREATABLE = {"core.Currency"}


def global_refs(rows_by_model):
    """الصفوف العامة التي تشير إليها الحزمة — بمفاتيحها الطبيعية وقيمها.

    العملات والموديولات وأنواع المحتوى صفوف عامة لا تخص شركة، وكان الاسترجاع
    يشترط تطابق أرقامها مع الوجهة، فرفض «استرجاع على قاعدة نضيفة». هنا تُنقل
    مع الحزمة (صفوف قليلة قياسية، ليست بيانات عميل) وتُطابق في الوجهة بمفتاحها
    الطبيعي، فتعمل النسخة على أي تنصيب.
    """
    from django.apps import apps

    scoped = company_graph.scoped_models()
    wanted = {}
    for label, rows in rows_by_model.items():
        if label not in scoped:
            continue
        model = scoped[label][0]
        for field in model._meta.concrete_fields:
            if not field.is_relation or field.related_model is None:
                continue
            target = field.related_model._meta.label
            if target in scoped or target == "core.Company":
                continue
            ids = {row.get(field.attname) for row in rows if row.get(field.attname) is not None}
            if ids:
                wanted.setdefault(target, set()).update(ids)
    out = {}
    for target, ids in wanted.items():
        if target not in GLOBAL_NATURAL_KEYS:
            continue
        model = apps.get_model(target)
        fields = [f.name for f in model._meta.concrete_fields if not f.is_relation]
        rows = list(model.objects.filter(pk__in=ids).values(*fields))
        if rows:
            out[target] = rows
    return out


def export_company(company, out_path, *, actor=None, password=None):
    """تصدير شركة إلى حزمة **مشفّرة**. يعيد الـmanifest المكتوب.

    كلمة السر إلزامية: الحزمة تحتوي `client.json` بكلمة سر قاعدة البيانات
    والمفاتيح، فـZIP مفتوح على فلاشة أو في إيميل = تسريب كامل. لو لم تصل
    كلمة سر يرفض التصدير بدل أن يخرج بحزمة مكشوفة.

    القراءة كلها قبل الكتابة: الصفوف تُجمع في الذاكرة (شركة واحدة،
    وحجمها معقول)، ثم تُكتب الملفات ويُحسب لكل ملف بصمته. أي خطأ أثناء
    الجمع لا يترك ملفًا نصف مكتوب. ملف ZIP المؤقت يُحذف بعد التشفير، فلا
    يبقى على القرص إلا الحاوية المشفرة.
    """
    from . import export_crypto

    if not password:
        raise CompanyBackupError(
            "تصدير الشركة يحتاج كلمة سر للتشفير. الحزمة تحمل كلمة سر قاعدة البيانات "
            "والمفاتيح، ولا تُكتب غير مشفرة. مرّر كلمة سر من ١٢ حرفًا على الأقل."
        )
    export_crypto.check_password_strength(password)
    scoped = company_graph.scoped_models()
    excluded_models = dict(company_graph.SKIP_MODELS)
    excluded_fields = {}
    rows_by_model = {}
    table_counts = {}

    for label, (model, path) in scoped.items():
        excluded = company_graph.excluded_field_names(model)
        if excluded:
            excluded_fields[label] = sorted(excluded)
        queryset = company_graph.filter_for_company(model, company, path).order_by("pk")
        rows = [row_to_dict(model, obj, excluded) for obj in queryset.iterator(chunk_size=2000)]
        rows_by_model[label] = rows
        table_counts[label] = len(rows)

    file_entries = collect_file_entries(company, rows_by_model)
    totals = trial_balance(company)

    out_path = Path(out_path)
    # الحزمة المشفرة تحمل امتدادًا صريحًا، فلا تُخلط مع ZIP مفتوح.
    if out_path.suffix.lower() != ".enc":
        out_path = out_path.with_name(out_path.name + ".enc")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".company-backup-", suffix=".zip", dir=str(out_path.parent))
    os.close(tmp_fd)

    manifest = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "created_at": timezone.now().isoformat(),
        "app": {"git_sha": git_sha(), "django": settings.VERSION if hasattr(settings, "VERSION") else ""},
        "company": {
            "id": company.pk,
            "name": company.name,
            "country": getattr(company, "country", ""),
            "currency": getattr(getattr(company, "currency", None), "code", ""),
        },
        "tables": {},
        "files": [],
        "totals": totals,
        "excluded_models": excluded_models,
        "excluded_fields": excluded_fields,
        # مراجع عامة بمفاتيحها الطبيعية: تُطابق في الوجهة بدل اشتراط نفس الأرقام.
        "global_refs": global_refs(rows_by_model),
        "counts": {"models": len(table_counts), "rows": sum(table_counts.values()), "files": len(file_entries)},
    }

    try:
        with zipfile.ZipFile(tmp_name, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for label, rows in rows_by_model.items():
                payload = _jsonl_bytes(rows)
                name = f"{DATA_DIR}/{label}.jsonl"
                archive.writestr(name, payload)
                manifest["tables"][label] = {
                    "file": name,
                    "rows": table_counts[label],
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            for index, entry in enumerate(file_entries):
                storage_name = entry["storage_name"]
                disk_path = _storage_path(storage_name)
                base = {
                    "model": entry["model"],
                    "field": entry["field"],
                    "row_id": entry["row_id"],
                    "storage_name": storage_name,
                    "original_name": entry["original_name"],
                }
                if disk_path is None or not disk_path.exists():
                    # ملف مفقود من التخزين لا يُسقط النسخة: يُسجَّل ناقصًا
                    # في الـmanifest ليعرفه مالكها.
                    manifest["files"].append({**base, "zip_path": "", "missing": True})
                    continue
                data = disk_path.read_bytes()
                zip_path = f"{FILES_DIR}/{index:06d}{Path(storage_name).suffix}"
                archive.writestr(zip_path, data)
                manifest["files"].append(
                    {**base, "zip_path": zip_path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                )
            manifest["checksum"] = _manifest_checksum(manifest)
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True))

        # التشفير من ملف ZIP مؤقت إلى الحاوية النهائية، ثم حذف المؤقت.
        blob = Path(tmp_name).read_bytes()
        container = export_crypto.encrypt_bytes(blob, password)
        enc_fd, enc_name = tempfile.mkstemp(prefix=".company-backup-", suffix=".enc", dir=str(out_path.parent))
        try:
            with os.fdopen(enc_fd, "wb") as handle:
                handle.write(container)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(enc_name, out_path)
        except BaseException:
            Path(enc_name).unlink(missing_ok=True)
            raise
        Path(tmp_name).unlink(missing_ok=True)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    manifest["encrypted"] = True
    manifest["container"] = {
        "format": "admrail-export",
        "cipher": "aes-256-cbc+hmac-sha256",
        "kdf": export_crypto.KDF_NAME,
        "iterations": export_crypto.KDF_ITERATIONS,
        "file": out_path.name,
        "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
    }
    return manifest


def _manifest_checksum(manifest):
    """بصمة الـmanifest نفسه: كل ما فيه ما عدا حقل البصمة."""
    body = {k: v for k, v in manifest.items() if k != "checksum"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def manifest_checksum_ok(manifest):
    return manifest.get("checksum") == _manifest_checksum(manifest)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
