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
import logging
import os
import subprocess
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.db import connections, transaction
from django.db.models import Count, Sum
from django.utils import timezone

from . import company_graph, ref_identity

EXPORT_SNAPSHOT_ALIAS = "company_export_snapshot"
FORMAT_NAME = "erp-v3-company-backup"
FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
logger = logging.getLogger(__name__)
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


M2M_DIR = "m2m"


def m2m_fields(model):
    """حقول many-to-many ذات جدول وصل تلقائي في موديل."""
    for field in model._meta.local_many_to_many:
        through = field.remote_field.through
        if through is not None and through._meta.auto_created:
            yield field


# هوية الهدف الخارجي (خارج نطاق الشركة) لإعادة ربط M2M بهويته لا برقمه:
# مجموعة الصلاحيات باسمها، وصلاحية Django بكودها ونوع محتواها. أي هدف
# خارجي آخر له حقل فريد code/name يُربط به، وما لا هوية له يُذكر في
# التصدير كتحذير بدل أن يضيع بصمت (بند 18).
EXTERNAL_M2M_IDENTITY = {
    "auth.Group": ("name",),
    "auth.Permission": ("codename", "content_type__app_label", "content_type__model"),
}


def _external_identity_fields(target):
    label = target._meta.label
    if label in EXTERNAL_M2M_IDENTITY:
        return EXTERNAL_M2M_IDENTITY[label]
    for name in ("code", "name"):
        try:
            field = target._meta.get_field(name)
        except Exception:
            continue
        if getattr(field, "unique", False):
            return (name,)
    return ()


def collect_m2m_entries(model, rows, scoped_labels, using=None):
    """روابط many-to-many لصفوف موديل: {اسم: {model, field, target, rows}}.

    جدول الوصل التلقائي لا يمر على `company_graph` (لا حقل company فيه)،
    فكان يُهمَل كليًا في التصدير: قرار «زيادة ٤٠ موظفًا» في مجموعة أو
    مستخدم في عدة أدوار يرجع صفرًا بعد الاسترجاع. هنا تُقرأ روابط
    الصفوف المصدَّرة نفسها فقط.
    """
    out = {}
    ids = [row.get("id") for row in rows if row.get("id") is not None]
    if not ids:
        return out
    for field in m2m_fields(model):
        target = field.related_model
        target_label = target._meta.label
        external = target_label not in scoped_labels
        identity_fields = _external_identity_fields(target) if external else ()
        if external and not identity_fields and target_label not in ref_identity.GLOBAL_IDENTITY_FIELDS:
            # هدف خارج نطاق الشركة وبلا هوية ثابتة (لا في سجل المراجع
            # العامة ولا حقل فريد code/name): لا يُنقل، لكن عدده يُسجَّل
            # ليظهر تحذيرًا في البيان ويفشل الاسترجاع بدل أن يختفي
            # بصمت (بند 18). أما ذو الهوية (مجموعات/صلاحيات مستخدم)
            # فيُصدَّر وتُكتب هويته في الـmanifest فيعيد الاسترجاع ربطه
            # بها لا برقمه (بندا ١٨/٢٠).
            through = field.remote_field.through
            count = through._default_manager.using(using).filter(**{f"{field.m2m_field_name()}__in": ids}).count()
            if count:
                out[f"{model._meta.label}.{field.name}"] = {
                    "model": model._meta.label,
                    "field": field.name,
                    "target": target_label,
                    "external": True,
                    "unidentifiable": count,
                    "rows": [],
                }
            continue
        through = field.remote_field.through
        source_name = field.m2m_field_name()
        target_name = field.m2m_reverse_field_name()
        pairs = list(
            through._default_manager.using(using)
            .filter(**{f"{source_name}__in": ids})
            .values_list(source_name, target_name)
        )
        if not pairs:
            continue
        rows_out = [{"left": left, "right": right} for left, right in pairs]
        entry = {
            "model": model._meta.label,
            "field": field.name,
            "target": target_label,
            "global_target": external,
            "rows": rows_out,
        }
        if external and identity_fields:
            # الهدف العام يُربط بهويته (اسم المجموعة/كود الصلاحية) لا
            # برقمه: الرقم نفسه على تنصيب آخر قد يعني مجموعة أخرى.
            right_ids = {right for _left, right in pairs}
            identities = {}
            for values in target._default_manager.using(using).filter(pk__in=right_ids).values("pk", *identity_fields):
                identities[values["pk"]] = {name: values[name] for name in identity_fields}
            for row in rows_out:
                row["right_identity"] = identities.get(row["right"])
            entry["external"] = True
            entry["identity_fields"] = list(identity_fields)
        out[f"{model._meta.label}.{field.name}"] = entry
    return out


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


def trial_balance(company, using=None):
    """إجماليات ميزان المراجعة لشركة: مدين/دائن ونص بصمة السطور.

    تُستخدم للتحقق بعد الاسترجاع: نفس الحسابات بنفس الأرصدة = نفس
    الميزان، ولو اختلفت المفاتيح. البصمة مبنية على كود الحساب (ثابت
    بين النسخة والوجهة) لا على معرّفه.
    """
    from accounting.models import JournalLine

    rows = (
        JournalLine.objects.filter(entry__company=company, entry__status="POSTED")
        .using(using)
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
    # بند ١٤٣: الميزان كان يحسب المرحّل فقط، فقيود المسودة تُصدَّر كصفوف لكنها
    # لا تدخل التحقق — ضياعها بعد الاسترجاع كان يمرّ «ناجحًا». تُحسب هنا
    # وتُقارن بعد الاسترجاع، والتصدير يُحذّر منها صراحة.
    unposted = (
        JournalLine.objects.filter(entry__company=company)
        .exclude(entry__status="POSTED")
        .using(using)
        .aggregate(
            lines=Count("pk"),
            entries=Count("entry_id", distinct=True),
            debit=Sum("debit"),
            credit=Sum("credit"),
        )
    )
    return {
        "accounts": len(lines),
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "sha256": digest,
        "unposted_lines": int(unposted.get("lines") or 0),
        "unposted_entries": int(unposted.get("entries") or 0),
        "unposted_debit": str(unposted.get("debit") or Decimal("0")),
        "unposted_credit": str(unposted.get("credit") or Decimal("0")),
    }


# ---------------------------------------------------------------- التصدير


def _jsonl_bytes(rows):
    chunks = []
    for row in rows:
        chunks.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
        chunks.append("\n")
    return "".join(chunks).encode("utf-8")


@contextmanager
def _snapshot():
    """لقطة قراءة واحدة للتصدير على **اتصال مخصص** بمعاملة REPEATABLE READ.

    التصدير لا يقرأ على اتصال الطلب: مسار الـAPI يعمل داخل معاملة
    ATOMIC_REQUESTS، ولا يمكن تغيير مستوى العزل بعد أول استعلام فيها.
    هنا يُفتح alias مؤقت (اتصال ثانٍ لنفس القاعدة) وتُبدأ عليه معاملة
    REPEATABLE READ قبل أي استعلام، فكل الجداول تُقرأ من نقطة زمنية
    واحدة: قيد يُرحَّل أثناء التصدير لا يدخل نصفه في الحزمة.

    يعيد اسم الاتصال الذي تُنفَّذ عليه الاستعلامات (`using`).
    """
    # alias فريد لكل تصدير: الاسم الثابت كان يتصادم عند تصديرين متزامنين
    # (الثاني يستبدل اتصال الأول وأول من ينتهي يغلق اتصال الآخر).
    alias = f"{EXPORT_SNAPSHOT_ALIAS}_{uuid.uuid4().hex[:16]}"
    # اتصال ثانٍ لنفس القاعدة بلا تسجيله في `connections.databases`:
    # التسجيل يعني alias دائمًا يمرّ على كل استعلام، والتسجيل المؤقت
    # يُرفض داخل TestCase (Django يمنع اتصالات غير معلنة). الاتصال
    # يُبنى من إعدادات `default` (وهي إعدادات قاعدة الاختبار أثناء
    # الاختبارات) ويُغلق ويُنسى في النهاية.
    snapshot = connections.create_connection("default")
    snapshot.alias = alias
    setattr(connections._connections, alias, snapshot)
    try:
        with transaction.atomic(using=alias):
            with snapshot.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            yield alias
    finally:
        try:
            snapshot.close()
        except Exception:
            logger.warning("تعذّر إغلاق اتصال لقطة التصدير", exc_info=True)
        try:
            delattr(connections._connections, alias)
        except AttributeError:
            pass


def export_company(company, out_path, *, actor=None, password=None):
    """تصدير شركة إلى حزمة **مشفّرة**. يعيد الـmanifest المكتوب.

    كلمة السر إلزامية: الحزمة تحمل بيانات الشركة كاملة (حسابات وقيود
    وموظفين ومرفقات) — لا كلمة سر قاعدة بيانات ولا مفاتيح فيها، فتلك
    مستثناة أصلًا — لكن ZIP مفتوح على فلاشة أو في إيميل = تسريب بيانات
    الشركة كلها. لو لم تصل كلمة سر يرفض التصدير بدل أن يخرج بحزمة مكشوفة.

    القراءة كلها قبل الكتابة: الصفوف تُجمع في الذاكرة (شركة واحدة،
    وحجمها معقول)، ثم تُكتب الملفات ويُحسب لكل ملف بصمته. أي خطأ أثناء
    الجمع لا يترك ملفًا نصف مكتوب. ملف ZIP المؤقت يُحذف بعد التشفير، فلا
    يبقى على القرص إلا الحاوية المشفرة.
    """
    from . import export_crypto

    if not password:
        raise CompanyBackupError(
            "تصدير الشركة يحتاج كلمة سر للتشفير. الحزمة تحمل بيانات الشركة كاملة "
            "(حسابات وموظفين ومرفقات)، ولا تُكتب غير مشفرة. مرّر كلمة سر من ١٢ حرفًا على الأقل."
        )
    export_crypto.check_password_strength(password)
    scoped = company_graph.scoped_models()
    excluded_models = dict(company_graph.SKIP_MODELS)
    excluded_fields = {}
    table_meta = {}
    m2m_meta = {}
    file_entries = []
    seen_files = set()
    table_rows = 0
    # معرّفات المراجع العامة المستخدمة فعلًا (عملة/موديول/صلاحية/نوع
    # محتوى/جدول ضريبي/مجموعة): هويتها تُكتب في الـmanifest فيعيد
    # الاسترجاع الربط بالهوية لا بالرقم (بندا ٢٠/٢١).
    global_ids = {}
    export_warnings = []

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
        "totals": {},
        "excluded_models": excluded_models,
        "excluded_fields": excluded_fields,
        "counts": {},
    }

    try:
        with zipfile.ZipFile(tmp_name, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            # قراءة كل الجداول من لقطة واحدة: قيد يُرحَّل أثناء التصدير كان
            # يجعل الحزمة نصفها قبل القيد ونصفها بعده، فلا تُستعاد أصلًا
            # (مراجع معلّقة أو ميزان لا يطابق). والكتابة سطرًا بسطر إلى
            # الأرشيف بدل جمع كل الصفوف في الذاكرة.
            with _snapshot() as snapshot_alias:
                manifest["snapshot"] = "repeatable-read"
                for label, (model, path) in scoped.items():
                    excluded = company_graph.excluded_field_names(model)
                    if excluded:
                        excluded_fields[label] = sorted(excluded)
                    queryset = (
                        company_graph.filter_for_company(model, company, path).using(snapshot_alias).order_by("pk")
                    )
                    name = f"{DATA_DIR}/{label}.jsonl"
                    digest = hashlib.sha256()
                    rows = 0
                    row_ids = []
                    file_fields = list(_file_fields(model))
                    global_fk_fields = [
                        (field.attname, field.related_model._meta.label)
                        for field in model._meta.concrete_fields
                        if field.is_relation
                        and field.related_model is not None
                        and field.related_model._meta.label not in scoped
                    ]
                    with archive.open(name, "w") as sink:
                        for obj in queryset.iterator(chunk_size=2000):
                            row = row_to_dict(model, obj, excluded)
                            for attname, target_label in global_fk_fields:
                                value = row.get(attname)
                                if value is not None:
                                    global_ids.setdefault(target_label, set()).add(value)
                            line = (json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
                            sink.write(line)
                            digest.update(line)
                            rows += 1
                            if row.get("id") is not None:
                                row_ids.append({"id": row.get("id")})
                            for field in file_fields:
                                storage_name = row.get(field.attname) or ""
                                if not storage_name:
                                    continue
                                # بند ١٣٢: كل صف يشير للملف يُسجَّل، ولو كان
                                # الملف نفسه مشتركًا بين صفوف. تخطّي الثاني
                                # كان يرجّعه من الاستعادة بلا ملف (حقل يشير
                                # لمسار غير موجود).
                                seen_files.add(storage_name)
                                file_entries.append(
                                    {
                                        "model": label,
                                        "field": field.name,
                                        "row_id": row.get("id"),
                                        "storage_name": storage_name,
                                        "original_name": row.get("original_name") or Path(storage_name).name,
                                    }
                                )
                    table_meta[label] = {"file": name, "rows": rows, "sha256": digest.hexdigest()}
                    table_rows += rows
                    # جداول الوصل (many-to-many) لا تظهر كجداول: تُصدَّر
                    # روابط الصفوف نفسها، وإلا ضاعت المجموعات والأدوار.
                    for key, entry in collect_m2m_entries(model, row_ids, set(scoped), using=snapshot_alias).items():
                        payload = "".join(
                            json.dumps(pair, ensure_ascii=False, sort_keys=True) + "\n" for pair in entry["rows"]
                        ).encode("utf-8")
                        m2m_name = f"{M2M_DIR}/{key}.jsonl"
                        archive.writestr(m2m_name, payload)
                        m2m_meta[key] = {
                            "file": m2m_name,
                            "rows": len(entry["rows"]),
                            "sha256": hashlib.sha256(payload).hexdigest(),
                            "model": entry["model"],
                            "field": entry["field"],
                            "target": entry["target"],
                            "global_target": bool(entry.get("global_target")),
                            "external": bool(entry.get("external")),
                            "identity_fields": entry.get("identity_fields") or [],
                            "unidentifiable": int(entry.get("unidentifiable") or 0),
                        }
                        if entry.get("global_target"):
                            global_ids.setdefault(entry["target"], set()).update(
                                pair["right"] for pair in entry["rows"]
                            )
                        if entry.get("unidentifiable"):
                            export_warnings.append(
                                f"روابط {key} إلى «{entry['target']}» "
                                f"({entry['unidentifiable']}) لا هوية ثابتة لها فلن تُنقل — "
                                "أعد ضبطها يدويًا بعد الاسترجاع."
                            )
                warnings = list(export_warnings)
                # بند 30: سجل التدقيق خارج نسخة الشركة — تحذير بارز في
                # البيان لا مجرد سطر في excluded_models.
                warnings.append(
                    "سجل التدقيق (audit.AuditLog) لا يدخل نسخة الشركة: الشركة "
                    "المسترجعة تبدأ بتاريخ تدقيق فارغ، والسجل الأصلي يبقى في "
                    "قاعدة التنصيب الذي أُخذت منه النسخة."
                )
                totals = trial_balance(company, using=snapshot_alias)
                if totals["unposted_entries"]:
                    # البيانات موجودة في الحزمة، لكن الميزان لا يعكسها؛ المالك
                    # لازم يعرف قبل ما يعتمد النسخة (بند ١٤٣).
                    warnings.append(
                        "النسخة تحوي "
                        + str(totals["unposted_entries"])
                        + " قيدًا غير مرحّل ("
                        + str(totals["unposted_lines"])
                        + " سطرًا). القيود تُصدَّر وتُسترجع، لكن ميزان المراجعة يحسب المرحّل فقط — "
                        "راجعها قبل الاعتماد."
                    )
                # هويات المراجع العامة من نفس لقطة القراءة: الرقم وحده لا
                # يكفي على تنصيب آخر (٥ = EGP هنا وقد تكون USD هناك).
                global_refs = {}
                for target_label, ids in sorted(global_ids.items()):
                    identities = ref_identity.global_identities(target_label, ids, using=snapshot_alias)
                    if identities:
                        global_refs[target_label] = identities
                    missing = {str(pk) for pk in ids} - set(identities)
                    if missing and target_label in ref_identity.GLOBAL_IDENTITY_FIELDS:
                        warnings.append(
                            f"مراجع عامة بلا هوية قابلة للنقل في «{target_label}»: {len(missing)} — "
                            "الاسترجاع على تنصيب آخر سيرفضها صراحة بدل ربطها بالرقم."
                        )
                manifest["global_refs"] = global_refs
            # بصمة مخطط باتجاهين (بند 24): ما يعرفه هذا الإصدار من جداول
            # وحقول، ليكشف الاسترجاع غياب جدول/حقل جديد في نسخة أقدم
            # بدل تمريره بقيم افتراضية صامتة.
            manifest["schema"] = {
                label: sorted(field.attname for field in model._meta.concrete_fields)
                for label, (model, _path) in scoped.items()
            }
            manifest["tables"] = table_meta
            manifest["m2m"] = m2m_meta
            manifest["totals"] = totals
            manifest["warnings"] = warnings
            written_members = {}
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
                if storage_name in written_members:
                    # الملف مكتوب مرة واحدة في الحزمة، وكل صف يشير إليه
                    # له سطر في البيان (بند ١٣٢).
                    manifest["files"].append({**base, **written_members[storage_name]})
                    continue
                zip_path = f"{FILES_DIR}/{index:06d}{Path(storage_name).suffix}"
                # نسخ متدفق قطعة قطعة (بند 19): مرفق 2GB لا يُقرأ كاملًا
                # في الذاكرة، والبصمة والحجم يُحسبان أثناء النسخ.
                digest = hashlib.sha256()
                size = 0
                with disk_path.open("rb") as source, archive.open(zip_path, "w") as sink:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        sink.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                member = {"zip_path": zip_path, "size": size, "sha256": digest.hexdigest()}
                written_members[storage_name] = member
                manifest["files"].append({**base, **member})
            manifest["counts"] = {
                "models": len(table_meta),
                "rows": table_rows,
                "files": len(file_entries),
                "unique_files": len(written_members),
            }
            manifest["checksum"] = _manifest_checksum(manifest)
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True))

        # تشفير متدفق من ملف ZIP المؤقت إلى الحاوية النهائية (بند 19):
        # الحزمة كلها لا تدخل الذاكرة في أي خطوة.
        enc_fd, enc_name = tempfile.mkstemp(prefix=".company-backup-", suffix=".enc", dir=str(out_path.parent))
        os.close(enc_fd)
        try:
            export_crypto.encrypt_file(tmp_name, enc_name, password)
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
        "sha256": sha256_file(out_path),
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
