"""استرجاع نسخة شركة إلى قاعدة البيانات — الافتراضي شركة جديدة.

قواعد الأمان المطبَّقة هنا:

  * الاسترجاع الافتراضي **ينشئ شركة جديدة** ولا يمسّ أي شركة قائمة.
  * الاستبدال (`replace=True`) يحتاج رمز تأكيد صريحًا يُشتق من بصمة
    الملف ومعرّف الشركة وتاريخ اليوم، ويُرفض إن كان في الشركة قيود
    مرحّلة إلا بعلم إضافي (`force_posted`).
  * بصمة الـmanifest وبصمة كل ملف بيانات تُتحقق قبل أي كتابة: ملف
    معدَّل أو مقطوع يُرفض كله.
  * كل الكتابة داخل معاملة واحدة: أي فشل (قيد فريد، مرجع مفقود، فرق
    في الأعداد أو في ميزان المراجعة) يرجّع كل شيء ولا يترك شركة نصف
    مسترجعة.

إعادة الربط: الصفوف تُدرَج بمفاتيح جديدة، وكل مرجع (FK) يُترجم من
المفتاح القديم إلى الجديد عبر خريطة لكل موديل. لذلك يمكن استرجاع نفس
النسخة مرات عديدة، ويمكن استرجاعها في قاعدة فيها صفوف أصلًا.
"""

import json
import os
import tempfile
import time
import zipfile
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from accounting.models import allow_posted_delete
from django.apps import apps
from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.utils import timezone

from audit.services import log_action

from . import company_graph, ref_identity
from .company_export import (
    DATA_DIR,
    FORMAT_NAME,
    FORMAT_VERSION,
    M2M_DIR,
    MANIFEST_NAME,
    CompanyBackupError,
    manifest_checksum_ok,
    trial_balance,
)

USER_LABEL = "core.User"
COMPANY_LABEL = "core.Company"
CONFIRM_TTL_DAYS = 1

# بند ٤٢: حدود الحجم المفكوك لحزمة نسخة الشركة. بلا حد، حزمة مضغوطة
# صغيرة (zip bomb) تنفجر لجيغابايت في الذاكرة عند أول zip.read.
# الحدود سخية لنسخ حقيقية وقابلة للضبط من الإعدادات.
MAX_MEMBER_BYTES = 1024 * 1024 * 1024  # 1 GiB لكل عضو
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB إجمالًا


def _member_limit():
    return int(getattr(settings, "BACKUP_COMPANY_MAX_MEMBER_BYTES", MAX_MEMBER_BYTES) or MAX_MEMBER_BYTES)


def _total_limit():
    return int(getattr(settings, "BACKUP_COMPANY_MAX_TOTAL_BYTES", MAX_TOTAL_BYTES) or MAX_TOTAL_BYTES)


# ------------------------------------------------------------- التحقق من الملف


class BackupPackage:
    """ملف نسخة مفتوح: الـmanifest + الصفوف، بعد التحقق من البصمات."""

    def __init__(self, path):
        self.path = str(path)
        try:
            self.zip = zipfile.ZipFile(self.path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise CompanyBackupError(f"ملف النسخة غير صالح أو تالف: {exc}") from exc
        try:
            self._assert_size_limits()
        except BaseException:
            self.zip.close()
            raise
        try:
            raw = self._read_member(MANIFEST_NAME)
        except KeyError as exc:
            raise CompanyBackupError("الملف ليس نسخة شركة من هذا البرنامج (لا يوجد manifest.json).") from exc
        try:
            self.manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CompanyBackupError("ترويسة النسخة (manifest.json) تالفة.") from exc
        if self.manifest.get("format") != FORMAT_NAME:
            raise CompanyBackupError("نوع الملف ليس نسخة شركة من ERP-v3.")
        if int(self.manifest.get("format_version") or 0) != FORMAT_VERSION:
            raise CompanyBackupError(
                f"إصدار صيغة النسخة ({self.manifest.get('format_version')}) غير مدعوم في هذا الإصدار من البرنامج."
            )
        if not manifest_checksum_ok(self.manifest):
            raise CompanyBackupError("بصمة ترويسة النسخة لا تطابق محتواها — الملف عُدّل بعد إنشائه.")
        self.rows = {}
        self.m2m = {}
        self._load_tables()

    def _assert_size_limits(self):
        """يرفض الحزمة قبل أي قراءة إن تجاوز عضو/الإجمالي حد الفك (٤٢)."""
        member_limit = _member_limit()
        total_limit = _total_limit()
        total = 0
        for info in self.zip.infolist():
            if info.is_dir():
                continue
            if info.file_size > member_limit:
                raise CompanyBackupError(
                    f"عضو في حزمة النسخة أكبر من حد الفك المسموح ({info.filename}: "
                    f"{info.file_size} بايت، الحد {member_limit}) — رُفضت الحزمة قبل قراءتها."
                )
            total += info.file_size
            if total > total_limit:
                raise CompanyBackupError(
                    f"الحجم المفكوك لحزمة النسخة أكبر من الحد المسموح ({total} بايت، "
                    f"الحد {total_limit}) — رُفضت الحزمة قبل قراءتها."
                )

    def _read_member(self, name):
        """قراءة عضو واحد مع إعادة فحص حجمه المفكوك قبل الفك."""
        try:
            info = self.zip.getinfo(name)
        except KeyError:
            raise
        if info.file_size > _member_limit():
            raise CompanyBackupError(f"عضو في حزمة النسخة أكبر من حد الفك المسموح: {name}.")
        return self.zip.read(name)

    def _load_tables(self):
        tables = self.manifest.get("tables") or {}
        if not tables:
            raise CompanyBackupError("النسخة لا تحتوي أي جدول بيانات.")
        for label, meta in tables.items():
            name = meta.get("file") or f"{DATA_DIR}/{label}.jsonl"
            try:
                payload = self._read_member(name)
            except KeyError as exc:
                raise CompanyBackupError(f"جدول ناقص من النسخة: {label}.") from exc
            if sha256(payload).hexdigest() != meta.get("sha256"):
                raise CompanyBackupError(f"بصمة جدول «{label}» لا تطابق الترويسة — الملف تالف.")
            rows = []
            for line in payload.decode("utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise CompanyBackupError(f"سطر تالف في جدول «{label}».") from exc
            if len(rows) != int(meta.get("rows", len(rows))):
                raise CompanyBackupError(f"عدد صفوف «{label}» لا يطابق الترويسة.")
            self.rows[label] = rows
        self._load_m2m()

    def _load_m2m(self):
        """روابط many-to-many المصدَّرة (بصمتها) — قد تكون غائبة في نسخة قديمة."""
        for key, meta in (self.manifest.get("m2m") or {}).items():
            name = meta.get("file") or f"{M2M_DIR}/{key}.jsonl"
            try:
                payload = self._read_member(name)
            except KeyError as exc:
                raise CompanyBackupError(f"جدول وصل ناقص من النسخة: {key}.") from exc
            if sha256(payload).hexdigest() != meta.get("sha256"):
                raise CompanyBackupError(f"بصمة جدول الوصل «{key}» لا تطابق الترويسة — الملف تالف.")
            pairs = []
            for line in payload.decode("utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    pairs.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise CompanyBackupError(f"سطر تالف في جدول الوصل «{key}».") from exc
            self.m2m[key] = {**meta, "pairs": pairs}

    def file_entries(self):
        return [entry for entry in (self.manifest.get("files") or []) if not entry.get("missing")]

    def missing_file_entries(self):
        """ملفات كانت مفقودة أصلًا وقت التصدير (بند ٤٤).

        استبعادها من `file_entries` صحيح للكتابة، لكن إخفاءها من
        التقرير كان يجعل الاسترجاع «ناجحًا» وملف ضائع بلا ذكر.
        """
        return [entry for entry in (self.manifest.get("files") or []) if entry.get("missing")]

    def read_file(self, entry):
        try:
            data = self._read_member(entry["zip_path"])
        except KeyError as exc:
            raise CompanyBackupError(f"ملف مرفق ناقص من النسخة: {entry.get('storage_name')}") from exc
        if entry.get("sha256") and sha256(data).hexdigest() != entry["sha256"]:
            raise CompanyBackupError(f"بصمة الملف المرفق لا تطابق الترويسة: {entry.get('storage_name')}")
        return data

    def close(self):
        try:
            self.zip.close()
        except OSError:
            pass


# ------------------------------------------------------------- ترتيب الإدراج


def _payload_fk_targets(label, row):
    """موديلات يشير إليها الصف (FK/OneToOne) — لترتيب الإدراج."""
    model = apps.get_model(label)
    targets = set()
    for field in model._meta.concrete_fields:
        if not field.is_relation or field.related_model is None:
            continue
        if field.related_model._meta.label == label:
            continue  # مرجع ذاتي: لا يفرض ترتيبًا بين الموديلات
        if row.get(field.attname) is None:
            continue
        targets.add(field.related_model._meta.label)
    return targets


def insertion_order(rows_by_model):
    """ترتيب الموديلات: الأب قبل الابن (ترتيب طوبولوجي على مراجع الصفوف).

    الحلقات (موديلان يشيران أحدهما للآخر) تُكسر بإدراج الموديل الذي
    صار جاهزًا أولًا؛ المراجع غير المحلولة تُعالَج بعد الإدراج (تمريرة
    ثانية) أو يُرفض الصف برسالة واضحة إن كان المرجع مطلوبًا.
    """
    labels = set(rows_by_model)
    edges = {}
    for label, rows in rows_by_model.items():
        targets = set()
        for row in rows:
            targets |= _payload_fk_targets(label, row)
        edges[label] = {t for t in targets if t in labels and t != label}
    order = []
    remaining = set(labels)
    # الشركة أولًا دائمًا.
    if COMPANY_LABEL in remaining:
        order.append(COMPANY_LABEL)
        remaining.discard(COMPANY_LABEL)
    while remaining:
        ready = [label for label in remaining if not (edges[label] & remaining)]
        if not ready:
            # حلقة كاملة: نبدأ بأقل موديل مرجعًا ثم نكمل.
            ready = [min(remaining, key=lambda item: len(edges[item]))]
        ready.sort()
        for label in ready:
            order.append(label)
            remaining.discard(label)
    return order


# ------------------------------------------------------------- التحويل


_AUTO_ADD_FIELDS = {}


def _auto_add_fields(model):
    """حقول auto_now_add في الموديل — التي يكتبها Django بنفسه عند الإدراج."""
    fields = _AUTO_ADD_FIELDS.get(model)
    if fields is None:
        fields = [field for field in model._meta.concrete_fields if getattr(field, "auto_now_add", False)]
        _AUTO_ADD_FIELDS[model] = fields
    return fields


def _parse_row_datetime(raw):
    """قيمة تاريخ من صف النسخة (ISO) → datetime، أو None لو غير صالحة."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    from django.utils.dateparse import parse_datetime

    value = parse_datetime(raw.strip())
    if value is None:
        return None
    if getattr(settings, "USE_TZ", False) and timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    return value


def _decode_row(model, row, excluded):
    """صف JSON → قيم جاهزة للإدراج (FK باسم <field>_id)."""
    values = {}
    for field in model._meta.concrete_fields:
        if field.name in excluded:
            continue
        key = field.attname
        if key not in row:
            continue
        value = row[key]
        if isinstance(value, dict) and "__bytes__" in value:
            value = bytes.fromhex(value["__bytes__"])
        if field.get_internal_type() in {"FileField", "ImageField"}:
            # الملفات تُكتب بعد إدراج الصفوف (تحتاج معرّف الشركة الجديد).
            value = ""
        values[key] = value
    return values


_SCOPED_LABELS = None


def _scoped_labels():
    global _SCOPED_LABELS
    if _SCOPED_LABELS is None:
        _SCOPED_LABELS = set(company_graph.scoped_models())
    return _SCOPED_LABELS


def _remap(values, label, pk_map, unresolved, global_map=None):
    """ترجمة مراجع FK إلى المفاتيح الجديدة.

    المرجع الذي لم يُدرَج بعد (حلقة بين موديلين، أو مرجع ذاتي لصف لاحق)
    يُترك فارغًا إن كان الحقل يقبل الفراغ ويُسجَّل في `unresolved`
    لتعبئته في تمريرة ثانية بعد إدراج كل الموديلات. المرجع المطلوب غير
    المحلول يُرفض قبل الكتابة: نسخة ناقصة لا تُسترجع نصف استرجاع.
    """
    model = apps.get_model(label)
    for field in model._meta.concrete_fields:
        if not field.is_relation or field.related_model is None:
            continue
        key = field.attname
        old = values.get(key)
        if old is None:
            continue
        target = field.related_model._meta.label
        if target == COMPANY_LABEL:
            values[key] = pk_map["__company__"]
            continue
        if target not in _scoped_labels():
            # مرجع عام (عملة، نوع محتوى، موديول...): يُعاد ربطه بهويته
            # من الـmanifest (بند ٢٠) — الرقم وحده على تنصيب آخر قد يعني
            # شيئًا مختلفًا. نسخة قديمة بلا هويات: يبقى الرقم كما هو بعد
            # فحص وجوده في _preflight_global_refs.
            mapped = (global_map or {}).get(target, {}).get(old)
            if mapped is not None:
                values[key] = mapped
            continue
        mapping = pk_map.get(target)
        if mapping is not None and old in mapping:
            values[key] = mapping[old]
            continue
        if not field.null:
            raise CompanyBackupError(
                f"مرجع مطلوب غير موجود في النسخة: {label}.{field.name} ← {target}#{old}. "
                "النسخة غير مكتملة أو من إصدار مختلف."
            )
        values[key] = None
        unresolved.append((key, target, old))
    return values


def _unique_username(username, company_id):
    """اسم مستخدم فريد في الوجهة: نفس الاسم يُلحق به معرّف الشركة الجديدة."""
    User = apps.get_model(USER_LABEL)
    if not User.objects.filter(username=username).exists():
        return username
    base = f"{username}-r{company_id}"
    candidate = base
    counter = 2
    while User.objects.filter(username=candidate).exists():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


# ------------------------------------------------------------- الاسترجاع


def confirmation_code(path, target_id, today=None, *, password=None):
    """رمز تأكيد الاستبدال — يُشتق من **محتوى** الحزمة والشركة واليوم.

    الحزمة المشفرة تُفك قبل الحساب، فرمز المشغّل ورمز الاسترجاع يُحسبان من
    نفس المحتوى (وإلا اختلفا لأن الملف المشفر يتغيّر مع كل تصدير).
    """
    from . import export_crypto

    path = Path(path)
    with path.open("rb") as handle:
        head = handle.read(len(export_crypto.MAGIC))
    if export_crypto.is_encrypted(head):
        if not password:
            raise CompanyBackupError("الحزمة مشفّرة — كلمة السر مطلوبة لحساب رمز التأكيد.")
        # فك متدفق إلى مؤقت ثم بصمة متدفقة (بند 19): الحزمة لا تدخل الذاكرة.
        fd, temp_name = tempfile.mkstemp(prefix=".restore-", suffix=".zip")
        os.close(fd)
        try:
            try:
                export_crypto.decrypt_file(path, temp_name, password)
            except export_crypto.ExportCryptoError as exc:
                raise CompanyBackupError(str(exc)) from exc
            from .company_export import sha256_file

            file_digest = sha256_file(temp_name)
        finally:
            Path(temp_name).unlink(missing_ok=True)
    else:
        from .company_export import sha256_file

        file_digest = sha256_file(path)
    day = (today or timezone.localdate()).isoformat()
    return sha256(f"{file_digest}:{target_id}:{day}".encode("utf-8")).hexdigest()[:8].upper()


def posted_entries_count(company):
    from accounting.models import JournalEntry

    return JournalEntry.objects.filter(company=company, status="POSTED").count()


def _company_field_values(row):
    """حقول الشركة من صف النسخة (بلا المفتاح ولا المالك)."""
    Company = apps.get_model(COMPANY_LABEL)
    excluded = company_graph.excluded_field_names(Company) | {"id", "owner_id", "logo"}
    values = {}
    for field in Company._meta.concrete_fields:
        if field.name in excluded or field.attname == "id":
            continue
        key = field.attname
        if key in row:
            values[key] = row[key]
    return values


def _safety_export(company, *, password):
    """نسخة أمان من الشركة القائمة **قبل** استبدالها (بند ١١١).

    `--replace` يمحو بيانات الشركة نهائيًا ثم يكتب بيانات النسخة. كان ذلك
    يحدث بلا أي نسخة من الحالة التي كانت عليها: خطأ في اختيار الملف أو
    استرجاع نسخة قديمة = ضياع العمل بلا رجعة. النسخة تُؤخذ بنفس كلمة سر
    العملية، ولو فشلت لا يُستبدل شيء.
    """
    from . import services
    from .company_export import export_company

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_path = Path(services.backup_dir()) / f"company-safety-{company.pk}-{stamp}.zip"
    manifest = export_company(company, out_path, password=password)
    packaged = out_path.parent / (manifest.get("container") or {}).get("file", out_path.name)
    if not packaged.is_file() or packaged.stat().st_size == 0:
        raise CompanyBackupError(f"تعذّر أخذ نسخة أمان من الشركة «{company.name}» قبل الاستبدال — لم يُغيَّر شيء.")
    return {"path": str(packaged), "sha256": (manifest.get("container") or {}).get("sha256", "")}


def _create_company(payload_row, actor, currency_code=""):
    """شركة جديدة من صف النسخة: اسم فريد، عملة موجودة، مالك = المنفّذ.

    العملة تُطابق بكودها من البيان؛ ولا تُستبدل بأول عملة في القاعدة
    (بند ١٠٩): الاستبدال الصامت يغيّر كل مبالغ الشركة المستعادة.
    """
    Company = apps.get_model(COMPANY_LABEL)
    Currency = apps.get_model("core.Currency")
    values = _company_field_values(payload_row)
    base_name = (values.get("name") or "شركة مستعادة").strip()
    name = f"{base_name} (مستعادة)"
    counter = 2
    while Company.objects.filter(name__iexact=name).exists():
        name = f"{base_name} (مستعادة {counter})"
        counter += 1
    values["name"] = name
    currency = values.pop("currency_id", None)
    code = payload_row.get("__currency_code__") or currency_code
    if code:
        # بالكود دائمًا متى وُجد (بند ٢١): الرقم الموجود في الوجهة قد
        # يكون عملة مختلفة (مصدر EGP برقم ٥، وجهة رقم ٥ = USD) فكان
        # يُقبل كما هو وتتغيّر كل مبالغ الشركة بصمت.
        currency = _currency_by_code(code)
    elif currency is not None and not Currency.objects.filter(pk=currency).exists():
        currency = _currency_by_code(code)
    if currency is None and not Currency.objects.exists():
        raise CompanyBackupError("لا توجد عملة في الوجهة — لا يمكن إنشاء الشركة المستعادة.")
    if currency is None:
        raise CompanyBackupError("النسخة لا تحمل عملة الشركة.")
    values["currency_id"] = currency
    values["owner_id"] = getattr(actor, "pk", None)
    return Company.objects.create(**values)


def _currency_by_code(code):
    """معرّف العملة من كودها، أو رفض صريح بلا تخمين (بند ١٠٩)."""
    Currency = apps.get_model("core.Currency")
    text = str(code or "").strip()
    if text:
        match = Currency.objects.filter(code__iexact=text).first()
        if match is not None:
            return match.pk
    available = ", ".join(Currency.objects.order_by("code").values_list("code", flat=True)[:10])
    raise CompanyBackupError(
        f"عملة الشركة في النسخة ({text or 'غير مذكورة'}) غير موجودة في هذه القاعدة. "
        "لن تُستبدل بأول عملة متاحة، لأن ذلك يغيّر كل مبالغ الشركة بصمت. "
        f"أضف العملة أولًا ثم أعد الاسترجاع (المتاح حاليًا: {available or 'لا شيء'})."
    )


def model_dependency_order(labels):
    """ترتيب الموديلات من تعريف النماذج نفسها (الأب قبل الابن).

    يُستخدم للحذف (بالعكس): مرجع PROTECT إلى موديل داخل النطاق يُحذف
    ابنه أولًا، فلا تفشل عملية الاستبدال بسبب حماية مرجع داخلي.
    """
    labels = list(labels)
    wanted = set(labels)
    edges = {}
    for label in labels:
        model = apps.get_model(label)
        targets = set()
        for field in model._meta.concrete_fields:
            if not field.is_relation or field.related_model is None:
                continue
            target = field.related_model._meta.label
            if target in wanted and target != label:
                targets.add(target)
        edges[label] = targets
    order = []
    remaining = set(labels)
    while remaining:
        ready = [label for label in remaining if not (edges[label] & remaining)]
        if not ready:
            ready = [min(remaining, key=lambda item: len(edges[item]))]
        ready.sort()
        for label in ready:
            order.append(label)
            remaining.discard(label)
    return order


def _detach_superseded_audit(company):
    """فصل/وسم تدقيق الشركة قبل استبدال بياناتها (بند ٤٧).

    الاستبدال يبقي صف الشركة نفسه بمعرّفه، فتدقيقها القديم («رحّل قيد
    120») كان يبقى منسوبًا لها وقد صار 120 مستندًا آخر بعد الاستبدال.
    السجل لا يُحذف (قاعدة المشروع)، لكنه يُفصل عن الشركة وفروعها
    ويُوسم في تفاصيله أنه يخص بيانات سابقة للاستبدال، فلا يُقرأ على
    المستندات الجديدة. يعيد عدد الصفوف المفصولة.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE audit_auditlog SET branch_id = NULL "
            "WHERE branch_id IN (SELECT id FROM core_branch WHERE company_id = %s)",
            [company.pk],
        )
        cursor.execute(
            "UPDATE audit_auditlog SET company_id = NULL, "
            "details = COALESCE(details, '{}'::jsonb) || "
            "'{\"superseded_by_company_restore\": true}'::jsonb "
            "WHERE company_id = %s",
            [company.pk],
        )
        return cursor.rowcount


def _counter_field_names(model):
    return [
        field.name
        for field in model._meta.concrete_fields
        if field.name.endswith("_counter") and field.get_internal_type() in {"PositiveIntegerField", "IntegerField"}
    ]


def _capture_counters(company):
    """عدّادات ترقيم الشركة القائمة قبل الاستبدال (بند ٥٧).

    ثلاثة مصادر: حقول ``*_counter`` على الشركة (الترقيم القديم)، وصفوف
    ``core.Sequence`` (الترقيم الحديث)، و``procurement.DocumentCounter``.
    الاستبدال بنسخة أقدم كان يرجّعها كلها لقيم النسخة: فاتورة صدرت برقم
    ١٣٠ بعد النسخة (عند ١٠٠) تأخذ التالية ١٠١ من جديد فيتكرر الرقم على
    مستندين مختلفين خارج البرنامج (مطبوع/مرسل للعميل).
    """
    captured = {"company_fields": {}, "sequences": {}, "document_counters": {}}
    for name in _counter_field_names(type(company)):
        captured["company_fields"][name] = int(getattr(company, name) or 0)
    try:
        Sequence = apps.get_model("core.Sequence")
    except LookupError:
        Sequence = None
    if Sequence is not None:
        captured["sequences"] = {row.doc_type: int(row.value or 0) for row in Sequence.objects.filter(company=company)}
    try:
        DocumentCounter = apps.get_model("procurement.DocumentCounter")
    except LookupError:
        DocumentCounter = None
    if DocumentCounter is not None:
        captured["document_counters"] = {
            row.kind: int(row.value or 0) for row in DocumentCounter.objects.filter(company=company)
        }
    return captured


def _raise_counters_to_captured(company, captured):
    """الأعلى بين عدّاد النسخة والعدّاد القائم قبل الاستبدال (بند ٥٧).

    يُنادى بعد `_verify` (إنشاء صف عدّاد غائب من النسخة يغيّر عدد صفوف
    جدوله عن الـmanifest، وهو تغيير مقصود لا فقدان). يعيد قائمة ما رُفع
    فعلًا ليظهر تحذيرًا في التقرير: فجوة أرقام ظاهرة أرحم من رقم مكرر.
    """
    raised = []
    changed_fields = []
    for name, kept in (captured.get("company_fields") or {}).items():
        restored = int(getattr(company, name) or 0)
        if kept > restored:
            setattr(company, name, kept)
            changed_fields.append(name)
            raised.append({"counter": name, "restored": restored, "kept": kept})
    if changed_fields:
        company.save(update_fields=changed_fields)
    for label, key_field, captured_rows in (
        ("core.Sequence", "doc_type", captured.get("sequences") or {}),
        ("procurement.DocumentCounter", "kind", captured.get("document_counters") or {}),
    ):
        if not captured_rows:
            continue
        try:
            model = apps.get_model(label)
        except LookupError:
            continue
        for key, kept in sorted(captured_rows.items()):
            row, _created = model.objects.get_or_create(company=company, **{key_field: key}, defaults={"value": kept})
            restored = int(row.value or 0)
            if kept > restored:
                row.value = kept
                row.save(update_fields=["value"])
                raised.append({"counter": f"{label}:{key}", "restored": restored, "kept": kept})
            elif _created and kept:
                raised.append({"counter": f"{label}:{key}", "restored": 0, "kept": kept})
    return raised


def _detach_journal_reversals(company):
    """فك ربط قيود العكس قبل حذف بيانات الشركة (بند ١٣).

    `JournalEntry.reversal_of` مفتاح أجنبي على الجدول نفسه بـ`PROTECT`، فحذف
    بيانات شركة فيها قيد عكس يرمي `ProtectedError` ويفشل استبدال الشركة
    بنسخة أقدم كله. الربط يُفكّ قبل الحذف لأن القيدين محذوفان في الخطوة
    التالية على أي حال، والقيد الأصلي وحده لا يمنع الحذف.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE accounting_journalentry SET reversal_of_id = NULL "
            "WHERE company_id = %s AND reversal_of_id IS NOT NULL",
            [company.pk],
        )
        return cursor.rowcount


def _delete_company_data(company):
    """حذف بيانات شركة قائمة (للاستبدال) بترتيب عكسي — بلا لمس غيرها."""
    _detach_superseded_audit(company)
    _detach_journal_reversals(company)
    scoped = company_graph.scoped_models()
    order = model_dependency_order([label for label in scoped if label != COMPANY_LABEL])
    # سجل التدقيق لا يُحذف ولا يُستبدل (قاعدة المشروع: أثر لا يُمحى).
    deleted = 0
    # الاسترداد يستبدل بيانات الشركة، فحذف قيودها المرحّلة جزء من الاستبدال
    # لا حذفًا يدويًا. حارس القيود يبقى مغلقًا على الشاشة والـAPI وأي سكربت
    # آخر؛ هذا السياق يفتحه داخل هذا المسار وحده.
    with allow_posted_delete():
        for label in reversed(order):
            model, path = scoped[label]
            queryset = company_graph.filter_for_company(model, company, path)
            count, _ = queryset.delete()
            deleted += count
    return deleted


def restore_company(
    path,
    *,
    target=None,
    replace=False,
    confirm="",
    force_posted=False,
    actor=None,
    dry_run=False,
    password=None,
    allow_repeat=False,
    safety_password=None,
):
    """استرجاع نسخة شركة. يعيد تقريرًا: الشركة الهدف، الأعداد، الميزان.

    `target`: None أو "new" = شركة جديدة؛ وإلا معرّف/اسم شركة قائمة (مع
    `replace`). أي استبدال يحتاج `confirm` = رمز `confirmation_code`.

    الحزمة نفسها لا تُستعاد مرتين على التنصيب نفسه إلا بـ`allow_repeat`:
    الاسترجاع الثاني يكرّر البيانات كاملة أو يستبدل شركة حديثة بنسخة قديمة،
    وكلاهما يحدث بصمت لو لم تُسجّل البصمة.
    """
    fingerprint = package_fingerprint(path)
    # القفل على البصمة يغطي **كل** المسار: الفحص، فك التشفير، والكتابة.
    # حصره في الفحص وحده كان يترك نافذة: الثاني يعدّي الفحص قبل أن يسجّل
    # الأول سطره، فينشئان شركتين من نفس الحزمة.
    with _fingerprint_lock(fingerprint):
        if not dry_run:
            _reject_repeat(fingerprint, allow_repeat)
        plain_path, temporary = open_encrypted(path, password)
        package = BackupPackage(plain_path)
        try:
            return _restore(
                package,
                target=target,
                replace=replace,
                confirm=confirm,
                force_posted=force_posted,
                actor=actor,
                dry_run=dry_run,
                fingerprint=fingerprint,
                filename=Path(path).name,
                allow_repeat=allow_repeat,
                safety_password=safety_password or password,
            )
        finally:
            package.close()
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)


def package_fingerprint(path):
    """بصمة الحزمة كما سُلّمت (المشفرة كما هي) — ثابتة بين محاولات الاسترجاع."""
    from .company_export import sha256_file

    try:
        return sha256_file(path)
    except OSError as exc:
        raise CompanyBackupError(f"تعذّر قراءة ملف النسخة: {exc}") from exc


@contextmanager
def _fingerprint_lock(fingerprint):
    """قفل استشاري (حاجز) على بصمة الحزمة — بند مراجعة الاستعادة المتزامنة.

    `_reject_repeat` بيفحص وجود سجل سابق **قبل** المعاملة، ومفيش قيد فريد
    على البصمة (`--allow-repeat` استرجاع مشروع لنفس الملف، فالقيد الفريد
    كان هيرفضه). طلبان متزامنان لنفس الحزمة كانا يعدّان الفحص معًا
    فينشئان شركتين وبيانات مكررة. القفل بيسلّسلهما: الثاني **ينتظر**،
    وبعدها يلاقي سجل الأول فيرفض برسالة التكرار (أو يعدّي لو
    `--allow-repeat`). القفل على قاعدة الصيانة مثل بقية أقفال المشروع.
    """
    from .services import _maintenance_conn

    key = f"erp-v3-company-restore:{fingerprint}"
    conn = _maintenance_conn()
    try:
        conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (key,))
        try:
            yield
        finally:
            try:
                conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (key,))
            except Exception:  # noqa: BLE001 — إغلاق الاتصال يحرر قفل الجلسة
                pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def previous_restore(fingerprint):
    """سجل استرجاع سابق لنفس البصمة، أو None."""
    from .models import CompanyRestoreRecord

    return CompanyRestoreRecord.objects.filter(fingerprint=fingerprint).order_by("-created_at").first()


def _reject_repeat(fingerprint, allow_repeat):
    """يرفض استرجاع حزمة سبق استرجاعها على هذا التنصيب إلا بإذن صريح."""
    if allow_repeat or not fingerprint:
        return
    previous = previous_restore(fingerprint)
    if previous is None:
        return
    raise CompanyBackupError(
        f"هذه النسخة استُعيدت على هذا التنصيب من قبل ({previous.created_at:%Y-%m-%d %H:%M}) — "
        "استرجاعها ثانيةً يكرّر بياناتها كاملة أو يستبدل شركة أحدث بنسخة أقدم. "
        "إن كنت متأكدًا أعد الأمر بـ--allow-repeat."
    )


def open_encrypted(path, password):
    """يفك الحزمة المشفرة إلى ملف مؤقت ويُعيد (المسار، المؤقت أو None).

    النسخ القديمة المفتوحة تبقى مقروءة. الحزمة المشفرة بلا كلمة سر ترفض
    برسالة صريحة بدل خطأ ZIP غامض.
    """
    from . import export_crypto

    path = Path(path)
    with path.open("rb") as handle:
        head = handle.read(len(export_crypto.MAGIC))
    if not export_crypto.is_encrypted(head):
        return path, None
    if not password:
        raise CompanyBackupError(
            "هذه الحزمة مشفّرة — كلمة السر مطلوبة لفتحها. مرّرها من المدخل القياسي أو ملف، لا في سطر الأوامر."
        )
    fd, temp_name = tempfile.mkstemp(prefix=".restore-", suffix=".zip")
    os.close(fd)
    try:
        # فك متدفق (بند 19): حزمة بمرفقات كبيرة لا تُقرأ كاملة في الذاكرة.
        export_crypto.decrypt_file(path, temp_name, password)
    except export_crypto.ExportCryptoError as exc:
        Path(temp_name).unlink(missing_ok=True)
        raise CompanyBackupError(str(exc)) from exc
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return Path(temp_name), temp_name


def _restore(
    package,
    *,
    target,
    replace,
    confirm,
    force_posted,
    actor,
    dry_run,
    fingerprint="",
    filename="",
    allow_repeat=False,
    safety_password=None,
):
    company_rows = package.rows.get(COMPANY_LABEL) or []
    if len(company_rows) != 1:
        raise CompanyBackupError("النسخة يجب أن تحتوي شركة واحدة بالضبط.")
    payload_company = company_rows[0]

    target_company = None
    if replace or (target not in (None, "", "new")):
        if target in (None, "", "new"):
            raise CompanyBackupError("الاستبدال يحتاج تحديد الشركة الهدف (--target).")
        target_company = _resolve_company(target)
        if not replace:
            raise CompanyBackupError(
                "الشركة الهدف موجودة بالفعل. للاسترجاع الآمن استخدم --target new لإنشاء شركة جديدة، "
                "أو --replace مع رمز التأكيد للاستبدال."
            )
        if confirm != confirmation_code(package.path, target_company.pk):
            raise CompanyBackupError(
                "رمز تأكيد الاستبدال غير صحيح. شغّل الأمر بلا --confirm ليُطبع الرمز الصحيح، ثم أعده به."
            )
        posted = posted_entries_count(target_company)
        if posted and not force_posted:
            raise CompanyBackupError(
                f"الشركة «{target_company.name}» فيها {posted} قيدًا مرحّلًا. الاستبدال سيمحوها نهائيًا — "
                "أضف --force-posted مع رمز التأكيد إن كنت متأكدًا."
            )

    # مخطط النسخة أولًا: جداول/حقول لا يعرفها هذا الإصدار كانت تُهمل بصمت.
    schema_warnings = _assert_schema_matches(package)
    # هوية المراجع العامة أولًا: غيابها في الوجهة رفض قبل أي كتابة،
    # لا ربط بالرقم الموجود صدفةً (بندا ٢٠/٢١).
    global_map = _global_pk_map(package)
    # تحقق مسبق من مراجع الموديلات العامة (عملات، أنواع محتوى...) قبل أي كتابة.
    _preflight_global_refs(package, global_map)

    if dry_run:
        return {
            "warnings": schema_warnings,
            "dry_run": True,
            "company": payload_company.get("name"),
            "tables": len(package.rows),
            "rows": sum(len(rows) for rows in package.rows.values()),
            "files": len(package.file_entries()),
            "files_missing": [
                entry.get("storage_name") or entry.get("zip_path") or "" for entry in package.missing_file_entries()
            ],
            "totals": package.manifest.get("totals"),
        }

    scoped = company_graph.scoped_models()
    package_currency = str((package.manifest.get("company") or {}).get("currency") or "")
    labels = [label for label in package.rows if label in scoped]
    order = insertion_order({label: package.rows[label] for label in labels})

    written_files = []
    safety = None
    captured_counters = None
    try:
        with transaction.atomic():
            if target_company is None:
                company = _create_company(payload_company, actor, package_currency)
            else:
                company = target_company
                if replace:
                    # نسخة أمان قبل المحو: الاستبدال لا رجعة فيه (بند ١١١).
                    safety = _safety_export(company, password=safety_password or "")
                    # عدّادات الترقيم القائمة قبل المحو (بند ٥٧): تُرفع بعد
                    # الاسترجاع للأعلى بينها وبين عدّادات النسخة.
                    captured_counters = _capture_counters(company)
                    _delete_company_data(company)
                    _apply_company_values(company, payload_company, package_currency)
            pk_map = {"__company__": company.pk}
            pending = []
            for label in order:
                if label == COMPANY_LABEL:
                    pk_map[label] = {payload_company.get("id"): company.pk}
                    continue
                model, _path = scoped[label]
                excluded = company_graph.excluded_field_names(model)
                inserted = _insert_rows(
                    label, model, package.rows[label], excluded, pk_map, company, pending, global_map
                )
                pk_map[label] = inserted
            # تمريرة ثانية: مراجع مؤجلة (حلقات بين الموديلات).
            _apply_pending(pending, pk_map)
            # معرّفات عادية بلا FK (بند ٢٢): تُعاد ربطها بالمفاتيح
            # الجديدة، وما لا يُحلّ يُصفَّر ويُعدّ في التقرير.
            plain_report = _restore_plain_refs(package, pk_map)
            m2m_report = _restore_m2m(package, pk_map, global_map)
            files_report = _restore_files(package, pk_map, written_files)
            if m2m_report.get("unresolved"):
                # بند 18: رابط M2M ضائع لا يمر «ناجحًا» — الاسترجاع كله
                # يتراجع بدل شركة بلا مجموعات/أدوار بصمت.
                raise CompanyBackupError(
                    f"تعذّر إعادة ربط {m2m_report['unresolved']} رابط many-to-many "
                    "(هدف خارجي غير موجود بهويته في هذه القاعدة أو صف مفقود) — "
                    "أُلغيت كل الكتابة. أنشئ المجموعات/الصلاحيات الناقصة ثم أعد الاسترجاع."
                )
            report = _verify(
                package,
                company,
                pk_map,
                m2m_report=m2m_report,
                files_report=files_report,
                written_files=written_files,
                plain_report=plain_report,
            )
            counter_warnings = []
            if captured_counters is not None:
                # بعد التحقق عمدًا: رفع العدّاد (وإنشاء صف عدّاد غائب من
                # النسخة) تغيير مقصود لا فقدان صفوف (بند ٥٧).
                counters_kept = _raise_counters_to_captured(company, captured_counters)
                report["counters_kept"] = counters_kept
                if counters_kept:
                    counter_warnings = [
                        "عدّادات ترقيم لم ترجع لقيم النسخة الأقدم — بقيت عند الأعلى "
                        "بين النسخة وما صدر بعدها حتى لا يتكرر رقم مستند: "
                        + "، ".join(
                            f"{item['counter']} (النسخة {item['restored']} ← بقي {item['kept']})"
                            for item in counters_kept
                        )
                    ]
            report["m2m"] = m2m_report
            report["plain_refs"] = plain_report
            report["global_refs"] = {label: len(mapping) for label, mapping in sorted(global_map.items()) if mapping}
            report["warnings"] = (
                schema_warnings
                + counter_warnings
                + ["سجل التدقيق لا يدخل نسخة الشركة: الشركة المسترجعة تبدأ بتاريخ تدقيق فارغ (بند 30)."]
            )
            if safety is not None:
                report["safety_backup"] = safety
            # المستخدمون المسترجعون بكلمة مرور معطّلة عمدًا؛ المالك يحتاج
            # أسماءهم ليضبط لهم كلمات مرور بدل شكاوى «مش قادر أدخل» (بند ١١١).
            disabled = sorted(
                {str(row.get("username") or "") for row in (package.rows.get(USER_LABEL) or []) if row.get("username")}
            )
            report["users_disabled"] = disabled
            # الفاعل قد يكون من مستخدمي الشركة المستبدَلة نفسها: حُذف
            # مع بياناتها وأُعيد إنشاؤه من النسخة برقم جديد. كتابة سجل
            # الاستعادة/التدقيق بالفاعل القديم تترك مرجعًا لمستخدم محذوف
            # ينفجر عند COMMIT (قيد مؤجل) — يُربط بالمستخدم المستعاد.
            audit_actor = actor
            if actor is not None and getattr(actor, "pk", None):
                User = apps.get_model(USER_LABEL)
                mapped_pk = (pk_map.get(USER_LABEL) or {}).get(actor.pk)
                if mapped_pk:
                    audit_actor = User.objects.filter(pk=mapped_pk).first()
                elif not User.objects.filter(pk=actor.pk).exists():
                    audit_actor = None
            if fingerprint:
                from .models import CompanyRestoreRecord

                CompanyRestoreRecord.objects.create(
                    fingerprint=fingerprint,
                    filename=filename[:255],
                    source_company_id=payload_company.get("id"),
                    source_company_name=str(payload_company.get("name") or "")[:255],
                    company=company,
                    replaced=target_company is not None,
                    created_by=audit_actor if getattr(audit_actor, "pk", None) else None,
                )
            log_action(
                user=audit_actor,
                company=company,
                action="استرجاع نسخة شركة",
                resource_type="restore",
                object_id=company.pk,
                label=company.name,
                details={
                    "file": package.path,
                    "created": target_company is None,
                    "replaced": bool(target_company is not None),
                    "rows": report["rows"],
                    "tables": report["tables"],
                    "files": report["files"],
                },
            )
            if audit_actor is not None and audit_actor.pk:
                log_action(
                    user=audit_actor,
                    company=None if target_company is not None else company,
                    action="استرجاع نسخة شركة",
                    resource_type="restore",
                    object_id=company.pk,
                    label=f"{company.name} — المصدر {payload_company.get('name')}",
                    details={"source_company_id": payload_company.get("id")},
                )
            return report
    except BaseException:
        for storage, name in written_files:
            try:
                storage.delete(name)
            except OSError:
                pass
        raise


def _resolve_company(target):
    Company = apps.get_model(COMPANY_LABEL)
    text = str(target).strip()
    if text.isdigit():
        company = Company.objects.filter(pk=int(text)).first()
        if company is not None:
            return company
    company = Company.objects.filter(name__iexact=text).first()
    if company is None:
        raise CompanyBackupError(f"لا توجد شركة بهذا المعرّف أو الاسم: {target}")
    return company


def _apply_company_values(company, payload_row, currency_code=""):
    """تحديث حقول الشركة القائمة من النسخة (بلا الاسم ولا المالك)."""
    values = _company_field_values(payload_row)
    values.pop("name", None)
    code = payload_row.get("__currency_code__") or currency_code
    if code and "currency_id" in values:
        # بالكود دائمًا (بند ٢١) لا بالرقم الموجود صدفةً في الوجهة.
        values["currency_id"] = _currency_by_code(code)
    elif (
        "currency_id" in values
        and not apps.get_model("core.Currency").objects.filter(pk=values["currency_id"]).exists()
    ):
        # الاستبدال كان يُبقي عملة الشركة القديمة بصمت؛ نطابق الكود أو نرفض.
        values["currency_id"] = _currency_by_code(code)
    for key, value in values.items():
        setattr(company, key, value)
    company.save()


def _assert_schema_matches(package):
    """مخطط النسخة يُقارن بمخطط هذا الإصدار في الاتجاهين (بند 24).

    اتجاه النسخة الأحدث: جدول/حقل لا يعرفه هذا الإصدار = رفض صريح
    (كان يُهمل بصمت). اتجاه النسخة الأقدم: جدول/حقل يعرفه هذا الإصدار
    وغائب من النسخة — إن كان الحقل مؤثرًا (مطلوب بلا قيمة افتراضية)
    يُرفض، وإلا تحذير بارز في التقرير بدل قيم افتراضية صامتة. روابط
    M2M لجدول/حقل مجهول رفض لا عدّ unresolved. يعيد قائمة التحذيرات.
    """
    scoped = company_graph.scoped_models()
    problems = []
    warnings = []
    unknown_tables = sorted(label for label in package.rows if label not in scoped)
    if unknown_tables:
        problems.append("جداول لا يعرفها هذا الإصدار: " + ", ".join(unknown_tables[:5]))
    exported_schema = package.manifest.get("schema") or {}
    if not exported_schema:
        warnings.append(
            "النسخة بلا بصمة مخطط (أُخذت بإصدار أقدم): غياب جداول/حقول "
            "جديدة منها لا يمكن كشفه كاملًا — راجع البيانات بعد الاسترجاع."
        )
    for label, (model, _path) in scoped.items():
        if label not in package.rows and label not in exported_schema:
            if exported_schema:
                warnings.append(f"جدول «{label}» يعرفه هذا الإصدار وغائب من النسخة — سيبدأ فارغًا.")
            continue
        known = {field.attname: field for field in model._meta.concrete_fields}
        if label in exported_schema:
            present = set(exported_schema[label])
        else:
            present = set()
            for row in package.rows.get(label) or []:
                present |= set(row)
            if not present:
                continue  # جدول فارغ في نسخة قديمة: لا دليل على حقوله
        extra = present - set(known)
        if extra:
            problems.append(f"حقول لا يعرفها هذا الإصدار في «{label}»: " + ", ".join(sorted(extra)[:5]))
        # بصمة المخطط تحكي عن الحقول المُعلنة وقت النسخ، لا عن صفوفها: صف
        # جاء من إصدار أحدث بمخطط معلن قديم كان يمرّ ويُهمل حقله الجديد
        # بصمت في _decode_row. نفحص مفاتيح الصفوف نفسها أيضًا.
        row_extra = set()
        for row in package.rows.get(label) or []:
            row_extra |= set(row) - set(known)
        if row_extra:
            problems.append(f"صفوف «{label}» تحمل حقولًا لا يعرفها هذا الإصدار: " + ", ".join(sorted(row_extra)[:5]))
        excluded = company_graph.excluded_field_names(model)
        for attname, field in known.items():
            if attname in present or attname == "id" or field.name in excluded:
                continue
            material = (
                not field.null
                and not field.has_default()
                and not getattr(field, "auto_now", False)
                and not getattr(field, "auto_now_add", False)
                and not field.blank
            )
            if material:
                problems.append(f"حقل مطلوب «{label}.{attname}» غائب من النسخة ولا قيمة افتراضية له في هذا الإصدار")
            else:
                warnings.append(f"حقل «{label}.{attname}» غائب من النسخة — سيأخذ قيمته الافتراضية/الفارغة.")
    for key, entry in (getattr(package, "m2m", None) or {}).items():
        try:
            model = apps.get_model(entry["model"])
            field = model._meta.get_field(entry["field"])
        except (LookupError, FieldDoesNotExist, KeyError):
            problems.append(f"رابط M2M لا يعرفه هذا الإصدار: {key}")
            continue
        if field.related_model._meta.label != entry.get("target"):
            problems.append(f"هدف رابط M2M «{key}» تغيّر في هذا الإصدار")
    if problems:
        raise CompanyBackupError(
            "النسخة أُخذت من إصدار مختلف من البرنامج — "
            + "؛ ".join(problems)
            + ". رقِّ البرنامج إلى إصدار النسخة نفسه ثم أعد الاسترجاع؛ لم تُكتب أي بيانات."
        )
    return warnings


def _global_pk_map(package):
    """خريطة {موديل عام: {رقم المصدر: رقم الوجهة}} بهوية الـmanifest.

    هوية غائبة من الوجهة = رفض قبل أي كتابة (بند ٢٠): الربط بالرقم
    الموجود صدفةً يربط الصف بمعنى مختلف (عملة/صلاحية/جدول ضريبي آخر)
    ويمرّ الميزان. نسخة قديمة بلا `global_refs` تعيد خريطة فارغة
    ويبقى فحص الوجود القديم في `_preflight_global_refs`.
    """
    global_refs = package.manifest.get("global_refs") or {}
    out = {}
    missing = []
    for label, identities in global_refs.items():
        if label not in ref_identity.GLOBAL_IDENTITY_FIELDS:
            continue
        mapping = {}
        for old_pk, identity in (identities or {}).items():
            try:
                old_id = int(old_pk)
            except (TypeError, ValueError):
                continue
            new_id = ref_identity.resolve_global_identity(label, identity)
            if new_id is None:
                missing.append(ref_identity.identity_text(label, identity))
            else:
                mapping[old_id] = new_id
        out[label] = mapping
    if missing:
        raise CompanyBackupError(
            "النسخة تشير إلى مراجع عامة غير موجودة بهويتها في هذه القاعدة: "
            + "، ".join(sorted(missing)[:5])
            + ". أضفها أولًا (عملة/موديول/صلاحية/جدول ضريبي) ثم أعد الاسترجاع؛ لم تُكتب أي بيانات."
        )
    return out


def _preflight_global_refs(package, global_map=None):
    """كل مرجع إلى موديل عام يجب أن يُحلّ في الوجهة قبل أي كتابة.

    بهويات الـmanifest: كل رقم مستخدم يجب أن يكون في الخريطة.
    بلا هويات (نسخة قديمة): فحص الوجود بالرقم كما كان.
    """
    scoped = company_graph.scoped_models()
    has_identities = bool(package.manifest.get("global_refs"))
    missing = set()
    for label, rows in package.rows.items():
        if label not in scoped or label == COMPANY_LABEL:
            # صف الشركة لا يُدرج بمفتاحه: عملته تُطابق بكودها في _create_company.
            continue
        model = scoped[label][0]
        for field in model._meta.concrete_fields:
            if not field.is_relation or field.related_model is None:
                continue
            target = field.related_model._meta.label
            if target in scoped or target == COMPANY_LABEL:
                continue
            ids = {row.get(field.attname) for row in rows if row.get(field.attname) is not None}
            if not ids:
                continue
            if has_identities and target in ref_identity.GLOBAL_IDENTITY_FIELDS:
                resolved = set((global_map or {}).get(target) or {})
                missing |= {(target, pk) for pk in ids - resolved}
                continue
            existing = set(field.related_model.objects.filter(pk__in=ids).values_list("pk", flat=True))
            missing |= {(target, pk) for pk in ids - existing}
    # روابط M2M نحو مرجع عام: طرفها الأيمن يُحلّ بالهوية أيضًا.
    for entry in (getattr(package, "m2m", None) or {}).values():
        if not entry.get("global_target"):
            continue
        target = entry.get("target")
        ids = {pair.get("right") for pair in entry.get("pairs") or [] if pair.get("right") is not None}
        if has_identities and target in ref_identity.GLOBAL_IDENTITY_FIELDS:
            resolved = set((global_map or {}).get(target) or {})
            missing |= {(target, pk) for pk in ids - resolved}
    if missing:
        sample = ", ".join(f"{target}#{pk}" for target, pk in sorted(missing)[:5])
        raise CompanyBackupError(
            f"النسخة تشير إلى صفوف عامة غير موجودة في هذه القاعدة ({len(missing)}): {sample}. "
            "الاسترجاع يعمل على نفس التنصيب الذي أُخذت منه النسخة."
        )


def _insert_rows(label, model, rows, excluded, pk_map, company, pending, global_map=None):
    """إدراج صفوف موديل واحد بمفاتيح جديدة. يعيد {القديم: الجديد}.

    `bulk_create` عمدًا: يتجاوز `save()` وإشارات النماذج، فلا يعيد
    منطق الترحيل/الترقيم تشغيل نفسه على بيانات مرحّلة أصلًا.
    """
    mapping = {}
    objects = []
    old_ids = []
    auto_fields = _auto_add_fields(model)
    original_times = []
    for row in rows:
        if auto_fields:
            original_times.append({field.attname: _parse_row_datetime(row.get(field.attname)) for field in auto_fields})
        values = _decode_row(model, row, excluded)
        if label == USER_LABEL:
            values = _sanitize_user(values, company)
        values.pop("id", None)
        unresolved = []
        values = _remap(values, label, pk_map, unresolved, global_map)
        if "company_id" in values:
            values["company_id"] = company.pk
        obj = model(**values)
        objects.append(obj)
        old_ids.append(row.get("id"))
        if unresolved:
            pending.append((obj, unresolved))
    if not objects:
        return mapping
    created = model.objects.bulk_create(objects, batch_size=500)
    for old_id, obj in zip(old_ids, created):
        mapping[old_id] = obj.pk
    if auto_fields and created:
        # bulk_create يمرّ على pre_save فيكتب auto_now_add = وقت الاسترجاع،
        # فيضيع تاريخ إنشاء كل مستند/قيد/عميل أصلي وتصبح الشركة المستعادة
        # كلها بتاريخ لحظة الاسترجاع. يُعاد التاريخ من النسخة بتحديث مباشر
        # (bulk_update لا يمرّ على pre_save)، والقيمة الغائبة تُترك كما هي.
        restored_times = []
        for times, obj in zip(original_times, created):
            values = {name: value for name, value in times.items() if value is not None}
            if not values:
                continue
            for name, value in values.items():
                setattr(obj, name, value)
            restored_times.append(obj)
        if restored_times:
            model.objects.bulk_update(restored_times, [field.attname for field in auto_fields], batch_size=500)
    return mapping


def _sanitize_user(values, company):
    """مستخدم مسترجع: كلمة مرور معطّلة، بلا صلاحيات نظام، اسم فريد.

    الدور يُخفَّض إلى viewer (بند ٤٩): بقاء دور admin كان يعني أن أول
    إعادة ضبط لكلمة المرور تعيد المستخدم مديرًا كاملًا بلا قرار صريح
    من مالك الوجهة — الترقية قراره بعد الاسترجاع، لا أثر النسخة.
    """
    values["password"] = make_password(None)
    values["is_superuser"] = False
    values["is_staff"] = False
    if "role" in values:
        values["role"] = "viewer"
    values["company_id"] = company.pk
    values["username"] = _unique_username(values.get("username") or "user", company.pk)
    for key in ("last_login",):
        if key in values:
            values[key] = None
    return values


def _apply_pending(pending, pk_map):
    """تعبئة المراجع المؤجلة (حلقات) بعد إدراج كل الموديلات.

    التحديث بمفتاح الصف نفسه (`filter(pk=obj.pk)`)، فلا يمس صفًا آخر.
    """
    for obj, refs in pending:
        updates = {}
        for key, target, old_id in refs:
            new_id = (pk_map.get(target) or {}).get(old_id)
            if new_id is None:
                raise CompanyBackupError(
                    f"مرجع مؤجل غير موجود بعد الاسترجاع: {type(obj)._meta.label}.{key} ← {target}#{old_id}"
                )
            updates[key] = new_id
        if updates:
            type(obj).objects.filter(pk=obj.pk).update(**updates)


def _remap_json_ids(value, pk_map, stats):
    """معرّفات داخل شرائح JSON (layer_id/warehouse_id/batch_id) بمفاتيح جديدة.

    غير المحلول يصير None ويُعدّ: شريحة تشير لطبقة غريبة أخطر من
    شريحة بلا طبقة (مسار المخزون القديم يتعامل مع None صراحةً).
    """
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            target = ref_identity.JSON_ID_KEYS.get(key)
            if target and isinstance(item, int) and item:
                new_id = (pk_map.get(target) or {}).get(item)
                if new_id is None:
                    stats["cleared"] += 1
                    out[key] = None
                else:
                    stats["remapped"] += 1
                    out[key] = new_id
            else:
                out[key] = _remap_json_ids(item, pk_map, stats)
        return out
    if isinstance(value, list):
        return [_remap_json_ids(item, pk_map, stats) for item in value]
    return value


def _restore_plain_refs(package, pk_map):
    """إعادة ربط المعرّفات العادية بلا FK (بند ٢٢) بعد إدراج كل الصفوف.

    شيك على فاتورة ٩٠٠، مرفق على مستند، طلب اعتماد، مصدر قيد/حركة،
    ملاحظة مستند، ومعرّفات JSON طبقات التكلفة: كلها كانت تمرّ برقمها
    الأصلي فتشير في الوجهة إلى مستند غريب. هنا تُترجم بالمفتاح
    الجديد عبر سجل `ref_identity`، وما لا يُحلّ (نوع مجهول أو صف
    خارج النسخة) يُصفَّر ويُذكر في التقرير — لا إشارة صامتة لغيره.
    """
    scoped = company_graph.scoped_models()
    global_refs = package.manifest.get("global_refs") or {}
    stats = {"remapped": 0, "cleared": 0}
    cleared_sample = []
    for label, rows in package.rows.items():
        if label not in scoped or label == COMPANY_LABEL:
            continue
        model = scoped[label][0]
        plain_fields = [
            field
            for field in ref_identity.plain_id_fields(model)
            if (label, field.name) not in ref_identity.PLAIN_ID_EXEMPT
        ]
        json_fields = [field for field in model._meta.concrete_fields if field.name in ref_identity.JSON_ID_FIELDS]
        if not plain_fields and not json_fields:
            continue
        row_map = pk_map.get(label) or {}
        updates = {}  # field name -> [instances]
        extra_fields = set()
        for row in rows:
            new_pk = row_map.get(row.get("id"))
            if new_pk is None:
                continue
            values = {}
            for field in plain_fields:
                old = row.get(field.name)
                if old in (None, "", 0, "0"):
                    continue
                if isinstance(old, str) and not old.strip().isdigit():
                    # مرجع نصي خارجي لا مفتاح صف: يبقى كما هو.
                    continue
                old_id = int(old)
                target = ref_identity.plain_id_target(label, field.name, row, package.rows, global_refs)
                new_id = (pk_map.get(target) or {}).get(old_id) if target else None
                if target == COMPANY_LABEL:
                    new_id = pk_map.get("__company__")
                if new_id is None:
                    values[field.name] = ref_identity.cleared_value(field)
                    stats["cleared"] += 1
                    if len(cleared_sample) < 20:
                        cleared_sample.append(
                            {"model": label, "field": field.name, "old_id": old_id, "target": target or "مجهول"}
                        )
                    # طلب اعتماد مفتوح على مستند لا يُحلّ: تصفيره وحده قد
                    # يصطدم بقيد «طلب مفتوح واحد لكل مستند» ويبقى اعتمادًا
                    # معلّقًا على لا شيء — يُلغى ويُعدّ في التقرير.
                    if label == "approvals.FinancialApprovalRequest" and row.get("status") in {"DRAFT", "PENDING"}:
                        values["status"] = "CANCELLED"
                        extra_fields.add("status")
                else:
                    values[field.name] = str(new_id) if field.get_internal_type() == "CharField" else new_id
                    stats["remapped"] += 1
            for field in json_fields:
                raw = row.get(field.name)
                if not raw:
                    continue
                before = dict(stats)
                values[field.name] = _remap_json_ids(raw, pk_map, stats)
                if stats == before:
                    values.pop(field.name, None)
            if values:
                updates.setdefault(tuple(sorted(values)), []).append(model(pk=new_pk, **values))
        for field_names, instances in updates.items():
            model.objects.bulk_update(instances, list(field_names), batch_size=500)
    return {**stats, "cleared_sample": cleared_sample}


def _restore_m2m(package, pk_map, global_map=None):
    """إعادة ربط many-to-many بمفاتيح الصفوف الجديدة.

    جدول الوصل التلقائي لا يدخل في `pk_map` (لا يُدرج كصف مستقل)، فتُربط
    الروابط هنا بعد إدراج الطرفين: مفتاح قديم ← مفتاح جديد لكل جهة.
    رابط طرفه غير موجود (صف لم يُصدَّر) يُعدّ ويُذكر في التقرير، ولا
    يُسقط الاسترجاع.
    """
    created = 0
    unresolved = 0
    for _key, entry in (getattr(package, "m2m", None) or {}).items():
        unresolved += int(entry.get("unidentifiable") or 0)
        try:
            model = apps.get_model(entry["model"])
            field = model._meta.get_field(entry["field"])
        except (LookupError, FieldDoesNotExist):
            unresolved += len(entry["pairs"])
            continue
        through = field.remote_field.through
        source_name = field.m2m_field_name()
        target_name = field.m2m_reverse_field_name()
        left_map = pk_map.get(entry["model"]) or {}
        # هدف عام (مجموعات/صلاحيات مستخدم): يُحلّ بهويته لا برقمه —
        # أولًا خريطة المراجع العامة (دفعة 1)، ثم هوية الصف في الحزمة
        # نفسها (بند 18). بلا هوية = غير محلول ويُفشل الاسترجاع.
        right_map = pk_map.get(entry["target"]) or (global_map or {}).get(entry["target"]) or {}
        identity_cache = {}
        rows = []
        for pair in entry["pairs"]:
            left = left_map.get(pair.get("left"))
            right = right_map.get(pair.get("right"))
            if right is None and pair.get("right_identity"):
                cache_key = json.dumps(pair["right_identity"], sort_keys=True, ensure_ascii=False)
                if cache_key not in identity_cache:
                    target_model = field.related_model
                    identity_cache[cache_key] = (
                        target_model._default_manager.filter(**pair["right_identity"])
                        .values_list("pk", flat=True)
                        .first()
                    )
                right = identity_cache[cache_key]
            if left is None or right is None:
                unresolved += 1
                continue
            # المعرّفات تُكتب في عمود المفتاح (_id) لا في واصف العلاقة.
            rows.append(through(**{f"{source_name}_id": left, f"{target_name}_id": right}))
        if rows:
            through._default_manager.bulk_create(rows, ignore_conflicts=True, batch_size=500)
            created += len(rows)
    return {"rows": created, "unresolved": unresolved}


def _restore_files(package, pk_map, written_files):
    """كتابة ملفات النسخة في التخزين وربطها بالصفوف المسترجعة.

    المسار الجديد يُشتق من الصف المسترجع نفسه (دالة الرفع الخاصة
    بالموديل)، فلا يحمل مسار شركة قديمة. عند أي فشل لاحق تُحذف الملفات
    المكتوبة (written_files) مع تراجع المعاملة.
    """
    skipped = []
    for entry in package.file_entries():
        label = entry.get("model")
        field_name = entry.get("field")
        old_row_id = entry.get("row_id")
        model = apps.get_model(label)
        if label == COMPANY_LABEL:
            new_pk = pk_map["__company__"]
        else:
            new_pk = (pk_map.get(label) or {}).get(old_row_id)
        instance = model.objects.filter(pk=new_pk).first() if new_pk else None
        if instance is None:
            skipped.append(entry.get("storage_name") or entry.get("zip_path") or "")
            continue
        field = model._meta.get_field(field_name)
        data = package.read_file(entry)
        original = entry.get("original_name") or f"file{field_name}"
        name = field.generate_filename(instance, original)
        saved = field.storage.save(name, ContentFile(data))
        written_files.append((field.storage, saved))
        setattr(instance, field.attname, saved)
        instance.save(update_fields=[field.attname])
    return {"written": len(written_files), "skipped": skipped}


def _verify(package, company, pk_map, *, m2m_report=None, files_report=None, written_files=(), plain_report=None):
    """التحقق بعد الاسترجاع: الأعداد لكل جدول وميزان المراجعة."""
    scoped = company_graph.scoped_models()
    expected = {label: int(meta.get("rows", 0)) for label, meta in (package.manifest.get("tables") or {}).items()}
    mismatches = []
    checked = 0
    for label, meta in expected.items():
        if label not in scoped:
            continue
        model, path = scoped[label]
        actual = company_graph.filter_for_company(model, company, path).count()
        checked += 1
        if actual != meta:
            mismatches.append({"table": label, "expected": meta, "actual": actual})
    totals_expected = package.manifest.get("totals") or {}
    totals_actual = trial_balance(company)
    # قيود المسودة تُصدَّر ولا تدخل الميزان؛ مقارنتها تمنع أن يمرّ الاسترجاع
    # «ناجحًا» وقد ضاعت (بند ١٤٣). العدد وحده لا يكفي (بند ٥٥): عكس مبلغ
    # داخل قيد مسودة يغيّر المدين/الدائن بلا تغيير العدد، فيُقارن المبلغ
    # أيضًا متى حمله الـmanifest (النسخ الأقدم بلا المبلغين تُقارن بالعدد).
    for key in ("unposted_entries", "unposted_lines"):
        if key in totals_expected and int(totals_expected.get(key) or 0) != int(totals_actual.get(key) or 0):
            mismatches.append(
                {
                    "table": "قيود غير مرحّلة",
                    "field": key,
                    "expected": totals_expected.get(key),
                    "actual": totals_actual.get(key),
                }
            )
    for key in ("unposted_debit", "unposted_credit"):
        if key not in totals_expected:
            continue
        try:
            expected_amount = Decimal(str(totals_expected.get(key) or "0"))
            actual_amount = Decimal(str(totals_actual.get(key) or "0"))
        except InvalidOperation:
            mismatches.append(
                {
                    "table": "قيود غير مرحّلة",
                    "field": key,
                    "expected": totals_expected.get(key),
                    "actual": totals_actual.get(key),
                }
            )
            continue
        if expected_amount != actual_amount:
            mismatches.append(
                {
                    "table": "قيود غير مرحّلة",
                    "field": key,
                    "expected": str(expected_amount),
                    "actual": str(actual_amount),
                }
            )
    # بند ٤٨: الملفات المكتوبة موجودة فعلًا في التخزين، لا في التقرير فقط.
    for storage, name in written_files:
        try:
            exists = storage.exists(name)
        except OSError:
            exists = False
        if not exists:
            mismatches.append({"table": "ملفات مسترجعة", "expected": name, "actual": "غير موجود في التخزين"})
    if str(totals_expected.get("sha256")) != totals_actual["sha256"]:
        mismatches.append(
            {
                "table": "ميزان المراجعة",
                "expected": totals_expected,
                "actual": totals_actual,
            }
        )
    # بندا ٤٤/٤٨: الفقد المعروف لا يمرّ «ناجحًا» صامتًا. ملف مفقود وقت
    # التصدير أو رابط M2M غير محلول أو ملف تخطّاه الاسترجاع يظهر
    # تحذيرًا صريحًا في التقرير (لا يُسقط الاسترجاع كله: بقية البيانات
    # سليمة والفقد سابق للاسترجاع)، وقسم التحقق يذكر ما تُحقق منه
    # وما لم يُتحقق منه بدل ادعاء شمول.
    missing_entries = package.missing_file_entries() if hasattr(package, "missing_file_entries") else []
    missing_files = [entry.get("storage_name") or entry.get("zip_path") or "" for entry in missing_entries]
    skipped_files = list((files_report or {}).get("skipped") or [])
    m2m_unresolved = int((m2m_report or {}).get("unresolved") or 0)
    warnings = []
    if missing_files:
        warnings.append(
            f"{len(missing_files)} ملفًا كان مفقودًا أصلًا وقت إنشاء النسخة ولم يُسترجع: " + ", ".join(missing_files[:5])
        )
    if skipped_files:
        warnings.append(f"{len(skipped_files)} ملفًا لم يُربط بصف مسترجع: " + ", ".join(skipped_files[:5]))
    if m2m_unresolved:
        warnings.append(f"{m2m_unresolved} رابط many-to-many لم يُحلّ ولم يُسترجع.")
    plain_cleared = int((plain_report or {}).get("cleared") or 0)
    if plain_cleared:
        warnings.append(f"{plain_cleared} معرّف عادي بلا FK لم يُحلّ وصُفِّر بدل أن يشير لمستند غريب.")
    report = {
        "company_id": company.pk,
        "company": company.name,
        "tables": checked,
        "rows": sum(expected.values()),
        "files": len(package.file_entries()),
        "files_missing": missing_files,
        "files_skipped": skipped_files,
        "warnings": warnings,
        "verification": {
            "checked": [
                "أعداد صفوف كل جدول في النسخة",
                "ميزان المراجعة (مرحّل) ببصمته",
                "عدد ومبالغ القيود غير المرحّلة",
                "وجود الملفات المكتوبة في التخزين",
                "روابط many-to-many غير المحلولة (تُبلَّغ تحذيرًا)",
                "الملفات المفقودة وقت التصدير (تُبلَّغ تحذيرًا)",
            ],
            "not_checked": [
                "أرصدة الخزينة التشغيلية والشيكات خارج ما يغطيه الميزان وأعداد الجداول",
                "عدّادات الترقيم مقابل ما صدر بعد تاريخ النسخة",
            ],
        },
        "totals": totals_actual,
        "mismatches": mismatches,
    }
    if mismatches:
        raise CompanyBackupError(
            "الاسترجاع اكتمل لكن التحقق فشل — أُلغيت كل الكتابة. الفروق: "
            + json.dumps(mismatches[:5], ensure_ascii=False)
        )
    return report
