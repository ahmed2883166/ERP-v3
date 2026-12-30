"""خدمات النسخ الاحتياطي والاستعادة والتصفير.

النسخة الاحتياطية:
  pg_dump بالصيغة المخصصة (-Fc) — ملف واحد مضغوط، تُسترجع بـ pg_restore.
  الصيغة -Fc ضغط وتنسيق وليست تشفيرًا؛ لذلك تُشفَّر النسخة كلها
  (AES-256-GCM، انظر crypto.py) بمفتاح مستقل عن مفتاح قاعدة البيانات
  قبل أن تُكتب على أي وجهة (الأساسية أو الثانية أو التنزيل). النص
  الصريح يُكتب فقط في مجلد مؤقت خاص (0700) يُحذف فور انتهاء التشفير.
  بدون مفتاح مضبوط لا تُؤخذ نسخة أصلًا (لا نسخة غير مشفرة أبدًا).
  إعدادات الاتصال تُؤخذ من DATABASE_URL كما يراها التطبيق نفسه (لا يوجد
  localhost مكتوبًا في الكود)، فتعمل في Docker (المضيف `db`) كما تعمل
  في التشغيل المباشر على جهاز المستخدم.

الاستعادة — آلية آمنة (لا مسح بلا رجعة):
  0. الملف المشفر يُفك ويُتحقق من سلامته كله (وسم GCM لكل قطعة + مطابقة
     المفتاح) قبل أي شيء: الملف المعدَّل أو المقطوع أو بمفتاح خطأ يُرفض
     قبل أي مسح. النسخ القديمة غير المشفرة تُقبل افتراضيًا (مع تنبيه)
     إلا إذا ضُبط BACKUP_ALLOW_UNENCRYPTED_RESTORE=false.

  الاستعادة لا تُنفَّذ بطلب واحد: الملف يُرفع ويُتحقق منه ويُحجز في
  مجلد خاص ببصمة SHA-256، ويُصدر رمز لمرة واحدة (10 دقائق)، ثم لا
  يحدث التبديل إلا بتأكيد يشترط: الرمز + كلمة سر مشرف عام (superuser
  لأن الاستعادة تستبدل قاعدة البيانات كلها، كل الشركات) + كتابة اسم
  قاعدة البيانات حرفيًا + تطابق بصمة الملف. سجل التدقيق يُكتب قبل
  التبديل وبعده (انظر request_restore / confirm_restore).
  1. التحقق من الملف (بصمة PGDMP + قراءة فهرس pg_restore -l + بصمة
     جداول ERP-v3) — ملف ليس نسخة من هذا البرنامج يُرفض قبل أي مسح.
  2. الاستعادة في قاعدة بيانات مؤقتة جديدة، والتحقق منها (جداول
     البرنامج موجودة + جدول django_migrations فيه صفوف).
  3. التبديل فقط بعد نجاح التحقق: إنهاء الاتصالات بالقاعدة الحالية،
     إعادة تسمية الحالية إلى `<db>_prev_c<شركة>_<عشوائي>` (نسخة أمان
     محفوظة لا تُحذف)، ثم إعادة تسمية المؤقتة إلى اسم القاعدة. إن
     فشلت إعادة التسمية الثانية، تُعاد الأولى فورًا فتبقى البيانات
     القديمة. أسماء القواعد المؤقتة والرجوع تحمل معرّف الشركة وجزءًا
     عشوائيًا، والاستعادة كلها تحت قفل عام واحد: استعادتان متزامنتان
     لا تتزاحم على اسم واحد.
  4. تُغلق اتصالات Django بالقاعدة قبل التبديل وبعده، حتى لا يكتب
     السجل (أو أي استعلام) في القاعدة القديمة بعد إعادة تسميتها.

التصفير:
  - لا يمسح شيئًا قبل نسخة احتياطية تلقائية جديدة تُؤخذ لحظة الطلب
    (فشل pg_dump يمنع الطلب أصلًا)، وتُعرض للمستخدم (اسم الملف/التاريخ/
    الحجم + رابط تنزيل) قبل أن يؤكد.
  - تأكيد من خطوتين: رمز لمرة واحدة (10 دقائق) + كلمة سر مدير الشركة
    (تُتحقق من كلمة سره الفعلية عبر check_password) + كتابة اسم الشركة
    حرفيًا. نقرة واحدة لا تمسح شيئًا أبدًا.
  - المسح داخل معاملة واحدة ومقيّد بشركة الطالب وحدها: لا تُمسّ
    بيانات أي شركة أخرى، وسجل التدقيق لا يُمحى أبدًا (يُفصل عن الشركة
    المحذوفة ويبقى بدليله). يُحتفظ فقط
    بما يلزم للدخول والبدء من جديد: حسابات المستخدمين (وشركتهم تُصفَّر)،
    العملات، تعريفات الصلاحيات والموديولات، رموز الدخول، الجلسات،
    وسجلات طلبات التصفير نفسها. بعد التصفير يعود المستخدم المسؤول إلى
    معالج الإعداد لإنشاء شركة جديدة بحسابه الحالي.
  - الجلسات النشطة لمستخدمين آخرين في الشركة لا تمنع التصفير (قرار
    موثّق)، لكن عددها يُعرض في الطلب قبل التأكيد.

حارس قاعدة الاختبار: الاستعادة والتصفير يرفضان تمامًا عندما تكون قاعدة
البيانات الحالية قاعدة اختبار (اسمها يبدأ بـ test_) — الحارس في طبقة
العرض، والدوال هنا قابلة للاختبار مباشرة.

حارس الصلاحية: النسخة الكاملة والاستعادة والتصفير وإعداد وجهة النسخة
الثانية وجداول النسخ إجراءات على مستوى الشركة كلها، لا على مستوى فرع.
تُرفض لدور مقيّد بفرع ولو حمل backup:manage (انظر
assert_system_backup_admin)، لأن العملية تتجاوز فرعه بكثير.
"""

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import psycopg
from django.apps import apps
from django.conf import settings
from django.db import connection, models, transaction
from django.utils import timezone

from audit.services import log_action

from . import crypto, package

logger = logging.getLogger(__name__)

BACKUP_MAGIC = b"PGDMP"

# يُقرأ مرة واحدة حتى يمكن اختبار فرع ويندوز على لينكس (patch للثابت).
_IS_WINDOWS = os.name == "nt"
_IS_POSIX = os.name == "posix"
# بصمة مخطط ERP-v3 داخل النسخة — جداول لا توجد إلا في هذا البرنامج.
REQUIRED_TOC_TABLES = ("core_company", "audit_auditlog", "modules_module")
RESET_TOKEN_TTL_MINUTES = 10
# مهلة رابط نسخة الشركة مستقلة عن مهلة رمز التصفير: الرمز للتأكيد
# (دقائق)، والرابط لتنزيل نسخة يستعيد منها المدير بعد المسح (أيام).
# الرابط لا يزال مقيّدًا بصاحب الطلب ومصادقته، ويُغلق فور تأكيد الاستلام.
RESET_COMPANY_BACKUP_TTL_DAYS = 7
AUTO_BACKUP_KEEP = 5
# نسخ الشركة المفردة: احتفاظ بأحدث 10 لكل شركة (يُضبط من الإعدادات).
# احتفاظ نسخ الشركة (بند ٢٦): بلا سقف كانت تتراكم بلا حد على القرص.
COMPANY_BACKUP_KEEP = 10
AUTO_BACKUP_PREFIX = "erp-v3-auto-backup-"
COMPANY_TAG = "c"  # يلي البادئة في اسم الملف: erp-v3-auto-backup-c3-...
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 غيغابايت كحد أقصى لملف الاستعادة


class BackupError(ValueError):
    """خطأ تشغيلي في النسخ/الاستعادة/التصفير — يُعرض للمستخدم كما هو.

    `swapped`: الاستعادة بدّلت القاعدة فعلًا قبل الفشل (كسر جديد ٣).
    فشل بعد التبديل ليس كفشل قبله: الرمز لا يُفرج عنه وإعادة المحاولة
    ممنوعة، وإلا بدّلت المحاولة الثانية من جديد ومحا تقليم prev
    قاعدة الرجوع الأصلية.
    """

    def __init__(self, *args, swapped=False, previous_database="", database=""):
        super().__init__(*args)
        self.swapped = swapped
        self.previous_database = previous_database
        self.database = database


class BackupNotAllowed(PermissionError):
    """عملية إدارية على مستوى الشركة رفضها حارس الصلاحية.

    ليست BackupError عن قصد: الرفض هنا 403 لا 400، فلا يختلط بأخطاء
    التشغيل التي تُعرض كخطأ في الطلب.
    """


# إجراءات ليست فرعية بطبيعتها: نطاقها الشركة كلها (أو قاعدة البيانات كلها).
ACTION_DOWNLOAD = "تنزيل النسخة الاحتياطية"
ACTION_RESTORE = "استعادة نسخة احتياطية"
ACTION_RESET = "تصفير البرنامج"
ACTION_SETTINGS = "تغيير وجهة النسخة الثانية"
ACTION_SCHEDULE = "تعديل جداول النسخ المجدولة"

# نص الرفض الموحد: يذكر سبب الرفض (نطاق العملية) وما ينقص المستخدم.
SYSTEM_ADMIN_REQUIRED = (
    "«{action}» إجراء إداري على مستوى الشركة كلها، لا على مستوى فرع: "
    "النسخة الاحتياطية تشمل قاعدة البيانات كاملة، والاستعادة تستبدلها، "
    "والتصفير يمسح بيانات الشركة كلها. يحتاج صلاحية backup:manage من دور "
    "عام غير مقيّد بفرع (أو صلاحية «كل الفروع»)؛ دورك مقيّد بفرع فلا يكفي "
    "لتنفيذ هذا الإجراء."
)


def system_admin_message(action):
    """نص رفض موحد لعمليات النسخ/الاستعادة/التصفير بنطاق الشركة كلها."""
    return SYSTEM_ADMIN_REQUIRED.format(action=action)


def assert_system_backup_admin(user, company=None, *, action):
    """حارس العمليات الإدارية للنسخ الاحتياطي — طبقة الخدمة.

    الواجهة ترفض هذه العمليات بصلاحية DRF قبل الوصول إلى هنا؛ هذا الحارس
    يغطي أي مسار آخر يستدعي الخدمة مباشرة (كود، أمر إداري، اختبار)، حتى
    لا تبقى العملية متاحة لدور فرعي بمجرد تجاوز طبقة العرض.
    """
    company = company if company is not None else getattr(user, "company", None)
    from permissions.services import permission_is_company_wide

    if not permission_is_company_wide(user, company, "backup", "manage"):
        raise BackupNotAllowed(system_admin_message(action))


class RestoreNotAllowed(BackupError):
    """طلب استعادة رفضه حارس الصلاحية — يُميَّز عن خطأ التشغيل ليُعاد 403.

    الاستعادة تبدّل قاعدة البيانات كلها (كل الشركات)، فليست إجراءً على
    مستوى شركة واحدة: تحتاج مشرفًا عامًا في السيرفر (is_superuser).
    """


# ---------------------------------------------------------------------------
# إعدادات الاتصال وأدوات PostgreSQL
# ---------------------------------------------------------------------------


def db_settings():
    """إعدادات اتصال قاعدة البيانات الحالية (من DATABASE_URL)."""
    cfg = settings.DATABASES["default"]
    return {
        "NAME": cfg.get("NAME") or "",
        "USER": cfg.get("USER") or "",
        "PASSWORD": cfg.get("PASSWORD") or "",
        "HOST": cfg.get("HOST") or "localhost",
        "PORT": str(cfg.get("PORT") or 5432),
    }


def safe_backup_path(filename):
    """مسار ملف نسخة داخل مجلد النسخ — أو رفض (بند ١٤٧).

    اسم الملف يأتي من صف في القاعدة، وكان يُضم للمسار بلا تحقق: اسم فيه
    `../` (أو مسار مطلق) يحذف أو يقرأ ملفًا **خارج** مجلد النسخ. أي اسم
    يشير خارج الجذر يُرفض بخطأ صريح بدل أن يُنفَّذ.
    """
    name = str(filename or "").strip()
    if not name:
        raise BackupError("اسم ملف النسخة فارغ.")
    root = backup_dir().resolve()
    candidate = Path(name)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise BackupError(f"اسم ملف النسخة غير آمن (يشير خارج مجلد النسخ): {name}")
    resolved = (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise BackupError(f"اسم ملف النسخة غير آمن (يشير خارج مجلد النسخ): {name}")
    return resolved


def delete_backup_run(run, *, actor=None):
    """حذف سجل نسخة قديمة وملفها — مع حماية آخر نسخة سليمة.

    النسخ السابقة تُتراكم على القرص (كل نسخة كاملة من قاعدة البيانات)،
    فبلا مسار حذف يمتلئ القرص. الحماية: لا تُحذف نسخة جارية، ولا آخر نسخة
    ناجحة للشركة (تبقى نسخة واحدة سليمة على الأقل)، والملف يُحذف قبل
    السجل — فإن تعذّر حذفه لا يُحذف السجل ويبقى للمستخدم أن يعيد المحاولة.
    """
    from audit.services import log_action

    from .models import BackupRun

    if run.status == BackupRun.STATUS_RUNNING:
        raise ValueError("نسخة جارية الآن — انتظر انتهاءها قبل الحذف.")
    usable = (BackupRun.STATUS_OK, BackupRun.STATUS_PARTIAL)
    newer_ok = (
        BackupRun.objects.filter(company_id=run.company_id, status__in=usable)
        .exclude(pk=run.pk)
        .filter(started_at__gt=run.started_at)
        .exists()
    )
    # PARTIAL أساسيّتها سليمة: حذفها وهي الوحيدة يترك صفر نسخ ويكسر
    # إعادة محاولة الوجهة الثانية التي تعتمد على ملفها.
    if run.status in usable and not newer_ok:
        raise ValueError("لا تُحذف آخر نسخة سليمة — احتفظ بنسخة واحدة على الأقل قبل حذفها.")
    filename = (run.filename or "").strip()
    companions = []
    if filename:
        path = safe_backup_path(filename)
        # المرافقات تُحذف مع الأصل: ملف البصمة ونسخة الوجهة الثانية
        # وبصمتها كانوا يبقون يتامى بلا فهرس — والثانوية نسخة كاملة
        # بلا سجل يدل عليها.
        companions.append(backup_checksum_path(path))
        settings_obj = read_backup_settings(run.company)
        if settings_obj is not None and settings_obj.secondary_dir.strip():
            # الحذف من وجهة مضبوطة أصلًا لا يحتاج جذر الكتابة: اسم
            # الملف وحده داخل المجلد المضبوط، فلا خروج عنه.
            dest_dir = Path(settings_obj.secondary_dir.strip()).resolve()
            secondary = (dest_dir / Path(filename).name).resolve()
            if secondary.parent == dest_dir:
                companions.append(secondary)
                companions.append(backup_checksum_path(secondary))
    details = {"deleted_backup_run_id": run.pk, "filename": filename, "status": run.status}
    company = run.company
    # التدقيق قبل الحذف وداخل المعاملة نفسها: كان السجل يُحذف ثم يُدوَّن،
    # ففشل التدوين يعني حذفًا بلا أثر. فشل حذف ملف بعد التدوين يرجع
    # بالمعاملة كلها (السجل والتدقيق) ويبقى للمستخدم إعادة المحاولة —
    # قد تكون ملفات مرافقة حُذفت فعلًا، لكن الأساسية تُحذف أخيرًا.
    with transaction.atomic():
        log_action(
            user=actor,
            company=company,
            action="delete",
            resource_type="backup_run",
            label=filename,
            details=details,
        )
        for companion in companions:
            try:
                if companion.is_file():
                    companion.unlink()
            except OSError as exc:
                raise ValueError(f"تعذّر حذف ملف مرافق للنسخة «{companion.name}»: {exc.strerror or exc}") from exc
        if filename:
            try:
                if path.is_file():
                    path.unlink()
            except OSError as exc:
                raise ValueError(f"تعذّر حذف ملف النسخة «{filename}»: {exc.strerror or exc}") from exc
        run.delete()
    return True


def is_test_database():
    """True عندما تكون القاعدة الحالية قاعدة اختبار Django."""
    return db_settings()["NAME"].startswith("test_") or "test" in sys.argv


def _pg_env():
    env = dict(os.environ)
    env["PGPASSWORD"] = db_settings()["PASSWORD"]
    # مهلة اتصال قصيرة ومضبوطة من البرنامج لا من بيئة موروثة: قيمة
    # كبيرة في بيئة السيرفر كانت تُلغي المهلة القصيرة، وأدوات PostgreSQL
    # بلا مهلة تنتظر خادمًا غائبًا دقيقة كاملة لكل محاولة.
    try:
        timeout = int(getattr(settings, "BACKUP_PGCONNECT_TIMEOUT", 15) or 15)
    except (TypeError, ValueError):
        timeout = 15
    env["PGCONNECT_TIMEOUT"] = str(max(1, timeout))
    return env


def _run_pg(cmd, *, timeout, what):
    """تشغيل أداة PostgreSQL بلا أي مدخل تفاعلي — وإلا علّقت العملية.

    بلا ``stdin=DEVNULL`` كانت الأداة تسأل كلمة سر تفاعليًا إن غابت من
    الإعدادات، فتُعلَّق العملية حتى المهلة (ساعة للنسخة) ويبقى ملف النسخة
    صفرًا بلا رسالة. الآن تفشل فورًا برسالة صريحة.
    """
    try:
        return subprocess.run(
            cmd,
            env=_pg_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise BackupError(f"انتهت مهلة {what}.")
    except (OSError, subprocess.SubprocessError) as exc:
        # التفصيل الخام (مسارات خادم داخلية) في السجل وحده؛ رسالة المدير
        # ثابتة لا تكشف بنية السيرفر (بند ٣٥).
        logger.warning("تعذّر تشغيل أداة PostgreSQL (%s): %s", what, exc)
        raise BackupError(f"تعذّر تشغيل {what} — راجع سجل السيرفر للتفاصيل التقنية.") from exc


def _pg_failure(stderr, *, what):
    """رسالة فشل واضحة بلا الاعتماد على نص إنجليزي من الأداة.

    الأداة لا تعطينا رمز خطأ مميزًا في مخرجها، ومطابقة نصّها الإنجليزي
    («no password supplied») تتوقف عن العمل مع أي إصدار أو لغة أخرى.
    آخر سطر خام منها قد يحمل مسار خادم داخليًا، فلا يصل إلى رسالة
    المدير (بند ٣٥): يُسجَّل في سجل السيرفر، والرسالة عربية ثابتة تذكر
    الاحتمالين: بيانات اتصال أو خادم غير متاح.
    """
    detail = [line.strip() for line in (stderr or "").strip().splitlines() if line.strip()]
    # التفصيل الخام في السجل وحده: آخر سطر من الأداة قد يحمل مسارات
    # خادم داخلية أو اسم مستخدم القاعدة، ولا يحتاجه المدير ليعرف الخطوة
    # التالية.
    logger.warning("%s — تفصيل أداة PostgreSQL: %s", what, detail[-1] if detail else "بلا تفصيل")
    return (
        f"{what} — راجع بيانات اتصال القاعدة (كلمة سر المستخدم في DATABASE_URL) "
        "وأن خادم PostgreSQL يعمل ومتاح. التفصيل التقني في سجل الخادم."
    )


def _pg_tool(name):
    path = shutil.which(name)
    if not path:
        raise BackupError(f"أداة {name} غير متوفرة في هذه البيئة — ثبّت حزمة postgresql-client-19 (انظر Dockerfile).")
    return path


# نص واحد لكل مكان يعرض نوع النسخة: النسخة الكاملة للتنصيب تحمل كل الشركات،
# واسم ملفها يحمل الشركة التي طلبتها لا محتواها. الخلط بينها وبين «نسخة شركة»
# يوهم بالعزل — والتصدير المشفّر بكلمة سر هو نسخة الشركة وحدها.
FULL_INSTALL_BACKUP_LABEL = "نسخة كاملة للتنصيب (للمالك)"
COMPANY_BACKUP_LABEL = "نسخة شركة (تصدير مشفّر)"

BACKUP_MIN_FREE_BYTES = 256 * 1024 * 1024  # 256 م.ب حد أدنى للقرص قبل النسخة
BACKUP_RETENTION_DAYS = 30
BACKUP_CHECKSUM_SUFFIX = ".sha256"
PG_VERSION_TIMEOUT = 30


def pg_tool_version(tool):
    """إصدار أداة PostgreSQL — يعيد (النص الكامل، الرقم الرئيسي)."""
    exe = _pg_tool(tool)
    try:
        result = _run_pg([exe, "--version"], timeout=PG_VERSION_TIMEOUT, what=f"قراءة إصدار {tool}")
    except BackupError as exc:
        raise BackupError(f"تعذّر قراءة إصدار {tool}: {exc}")
    text = f"{result.stdout or ''} {result.stderr or ''}".strip()
    match = re.search(r"(\d+)(?:\.\d+)?", text)
    if result.returncode != 0 or not match:
        # إخراج غير مفهوم لا يمنع النسخة: الفحص حارس ضد تعارض صريح،
        # لا شرط تشغيل. التعارض نفسه (رقم أصغر) يبقى رفضًا.
        logger.warning("تعذّر قراءة إصدار %s من إخراجه: %s", tool, text or "بلا إخراج")
        return text, None
    return text, int(match.group(1))


def server_version():
    """إصدار خادم PostgreSQL المتصل به — (النص، الرقم الرئيسي)."""
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        raw = cursor.fetchone()[0]
    match = re.search(r"(\d+)", str(raw))
    if not match:
        raise BackupError(f"تعذّر قراءة إصدار خادم PostgreSQL: {raw}")
    return str(raw), int(match.group(1))


def assert_pg_versions_compatible(tool):
    """أداة أقدم من الخادم تفشل بمنتصف العملية — تُرفض قبل البدء.

    pg_dump الأقدم من الخادم يرفض النسخ، وpg_restore الأقدم يرفض ملفات
    أحدث؛ الرسالة تذكر الإصدارين صراحةً بدل خطأ غامض من الأداة.
    """
    client_text, client_major = pg_tool_version(tool)
    server_text, server_major = server_version()
    if client_major is None or server_major is None:
        return client_text, server_text
    if client_major < server_major:
        raise BackupError(
            f"إصدار {tool} ({client_text}) أقدم من إصدار خادم PostgreSQL ({server_text}) — "
            f"حدّث أدوات PostgreSQL إلى {server_major} أو أحدث ثم أعد المحاولة."
        )
    return client_text, server_text


def assert_disk_space(target_path, required_bytes=None):
    """مساحة كافية قبل الكتابة: قرص ممتلئ يقطع pg_dump في منتصفه."""
    directory = Path(target_path).parent
    directory.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(directory).free
    needed = required_bytes
    if needed is None:
        needed = int(getattr(settings, "BACKUP_MIN_FREE_BYTES", BACKUP_MIN_FREE_BYTES) or 0)
    if free < needed:
        raise BackupError(
            f"المساحة الحرة على قرص النسخ {free // (1024 * 1024)} م.ب أقل من المطلوب "
            f"{needed // (1024 * 1024)} م.ب — فرّغ مساحة ثم أعد المحاولة."
        )
    return free


def _verify_after_create():
    """هل نتحقق من النسخة بعد إنشائها؟

    الإعداد BACKUP_VERIFY_AFTER_CREATE يحكم صراحةً حين يُضبط. بلا ضبط:
    يعمل في التشغيل الحقيقي (النسخة لا تُسلَّم قبل أن تُقرأ)، ويُتخطى في
    الاختبارات التي تُقلّد pg_dump بملف وهمي — اختبارات التحقق نفسها
    تُشغّله صراحةً بـoverride_settings.
    """
    configured = getattr(settings, "BACKUP_VERIFY_AFTER_CREATE", None)
    if configured is not None:
        return bool(configured)
    return not getattr(settings, "TESTING", False)


def _harden_private_path(path, mode):
    """صلاحية مالك فقط على POSIX، وACL مقيَّد على ويندوز (بند حزمة ٥٢).

    على POSIX: chmod كما هو.

    على ويندوز chmod لا يضبط ACL (يقلب بت القراءة فقط)، وكان الفرع السابق
    يتوقف هنا بلا أي بديل، فورقة النسخة وبصمتها وملف مفتاح الحقول داخل
    مجلد النسخ ترث ACL المجلد الأب: على جهاز فيه أكثر من مستخدم ويندوز
    (أو مجلد برنامج مشترك) يستطيع مستخدم آخر قراءة النسخ المشفرة وبصمتها
    ومفتاح الحقول. هنا يُضبط ACL صريح بـicacls: المالك الحالي وSYSTEM
    وAdministrators فقط، مع توريث (OI)(CI) على المجلدات حتى ترثه النسخ
    التي تُكتب بعده.

    فشل الضبط لا يُفشل النسخة نفسها (نسخة بصلاحية أوسع أرحم من لا نسخة)
    لكنه يُسجَّل تحذيرًا ظاهرًا.
    """
    if _IS_POSIX:
        try:
            os.chmod(path, mode)
        except OSError:
            logger.warning("تعذّر تضييق صلاحيات مسار النسخ: %s", path, exc_info=True)
        return
    if not _IS_WINDOWS:
        return
    try:
        icacls = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "icacls.exe"
        if not icacls.exists():
            return
        target = Path(path)
        # كل الأطراف بالـSID لا بالاسم: SYSTEM، ومجموعة Administrators
        # (*S-1-5-32-544)، والمالك (*S-1-3-4 «OWNER RIGHTS») — تعمل على أي
        # لغة ويندوز وبلا الحاجة لمعرفة اسم الحساب.
        grants = ["SYSTEM:(F)", "*S-1-5-32-544:(F)", "*S-1-3-4:(F)"]
        if target.is_dir():
            grants = [grant.replace(":(F)", ":(OI)(CI)F") for grant in grants]
        # المنح قبل قطع الوراثة: لو فشل المنح بعد إزالة الوراثة يبقى الملف
        # بلا وصول ويحتاج أخذ ملكية. بهذا الترتيب يبقى وصول المالك قائمًا
        # في كل الأحوال، وفشل قطع الوراثة يترك ACL أوسع (وهو المقبول).
        args = [str(icacls), str(target), "/grant:r", *grants, "/inheritance:r"]
        result = subprocess.run(args, capture_output=True, text=True, timeout=30, check=False)
        if result.returncode != 0:
            logger.warning(
                "تعذّر تقييد صلاحيات مسار النسخ على ويندوز: %s (%s)",
                target,
                ((result.stderr or result.stdout) or "").strip()[:200],
            )
    except Exception:
        logger.warning("تعذّر تقييد صلاحيات مسار النسخ على ويندوز: %s", path, exc_info=True)


def backup_checksum_path(path):
    return Path(str(path) + BACKUP_CHECKSUM_SUFFIX)


def write_backup_checksum(path, package_info=None):
    """بصمة SHA-256 مسجّلة بجوار النسخة (ملف .sha256) — تُقرأ عند الفحص.

    السطر الأول البصمة وحدها (كما كان). السطر الثاني — عند وجوده — ملخص
    حزمة النسخة (ما شملته وما غاب)، فتستطيع شاشة النسخ أن تقول للعميل
    إن حزمة بعينها ناقصة بلا فك تشفيرها ولا قراءة بايت من محتواها.
    """
    digest = _sha256_file(path)
    lines = [digest]
    if package_info:
        lines.append(json.dumps(package_info, ensure_ascii=False, sort_keys=True))
    sidecar = backup_checksum_path(path)
    sidecar.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # البصمة وملخص الحزمة بجوار النسخة: لا حاجة لقراءتهما من أي مستخدم
    # آخر على الجهاز (بند حزمة ٥٢).
    _harden_private_path(sidecar, 0o600)
    return digest


def read_backup_checksum(path):
    """البصمة المسجّلة للنسخة، أو None لنسخة قديمة بلا بصمة."""
    sidecar = backup_checksum_path(path)
    try:
        for line in sidecar.read_text(encoding="utf-8").splitlines():
            if line.strip():
                return line.strip()
        return None
    except OSError:
        return None


def read_backup_package_info(path):
    """ملخص حزمة النسخة المسجّل بجوارها، أو None لنسخة بلا سجل حزمة."""
    sidecar = backup_checksum_path(path)
    try:
        lines = sidecar.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines[1:]:
        text = line.strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("format") == package.FORMAT:
            return data
    return None


def assert_backup_checksum(path):
    """مطابقة البصمة المسجّلة للملف الحالي — نسخة تغيّرت بعد كتابتها تُرفض."""
    expected = read_backup_checksum(path)
    if not expected:
        return None
    actual = _sha256_file(path)
    if actual != expected:
        raise BackupError("بصمة النسخة لا تطابق البصمة المسجّلة — الملف تغيّر بعد إنشائه.")
    return actual


def pg_tools_available():
    return {
        "pg_dump": shutil.which("pg_dump") is not None,
        "pg_restore": shutil.which("pg_restore") is not None,
    }


def database_size_bytes():
    """حجم قاعدة البيانات الحالية بالبايت (أو None عند التعذر)."""
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT pg_database_size(current_database())")
            return cur.fetchone()[0]
    except Exception:
        return None


# ---------------------------------------------------------------------------
# النسخ الاحتياطي (pg_dump)
# ---------------------------------------------------------------------------


# علامات حزمة العميل في جذر مجلد البرنامج — نفس علامات أدوات الحزم
# والتحديث (build/package، tools/owner-toolkit/py/erp_upgrade.py).
CLIENT_INSTALL_MARKERS = ("VERSION.txt", "client.json", "system/client.json")


def client_install_root():
    """جذر حزمة العميل — المجلد الذي يُنسخ/يُستبدل عند تحديث البرنامج.

    None في شجرة تطوير: قاعدة «النسخ خارج مجلد البرنامج» تحمي تثبيت
    العميل، حيث يُستبدل مجلد البرنامج كله عند التحديث أو يُعاد تثبيته
    بعد تلف ويندوز — لا مجلد تطوير مؤقت. العلامة هي ما تستخدمه أدوات
    الحزم والتحديث نفسها لتعرف أن المجلد حزمة عميل.
    """
    try:
        base = Path(settings.BASE_DIR).resolve()
    except OSError:
        return None
    if base.name.lower() != "backend":
        return None
    root = base.parent
    for marker in CLIENT_INSTALL_MARKERS:
        if (root / marker).is_file():
            return root
    return None


def _path_inside(path, root):
    """هل المسار داخل الجذر (أو هو نفسه)؟"""
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except OSError:
        return False


def other_drive_letters(exclude=None):
    """حروف أقراص أخرى على ويندوز (بلا درايف البرنامج) — فارغة على غيره.

    `os.listdrives` موجود في ويندوز فقط (Python 3.12+)، فنقرأه بـgetattr
    حتى يعمل نفس المسار على لينكس (تطوير/CI) بلا أقراص.
    """
    lister = getattr(os, "listdrives", None)
    if lister is None:
        return []
    excluded = str(exclude or "").strip().upper().rstrip(":\\/")
    try:
        drives = lister()
    except OSError:
        return []
    letters = []
    for drive in drives:
        letter = _windows_drive(str(drive))
        if letter and letter != excluded:
            letters.append(letter)
    return letters


def safe_default_backup_dir(root):
    """مجلد نسخ افتراضي خارج مجلد البرنامج — ثابت بين كل التشغيلات.

    ويندوز: %ProgramData%\\Admrail\\Backups — مجلد يكتب فيه المستخدم
    العادي (بخلاف جذر C:) ولا يتحرك مع تحديث البرنامج. غيره: مجلد شقيق
    لمجلد البرنامج. لا نختار «درايف آخر» تلقائيًا: قرص قابل للفصل يغيب
    في التشغيل التالي فتصير كل نسخة في مكان جديد؛ التنبيه يقول للمالك
    إن درايف آخر أفضل.
    """
    program_data = str(os.environ.get("ProgramData", "") or "").strip()
    if _IS_WINDOWS and program_data:
        return Path(program_data) / "Admrail" / "Backups"
    root = Path(root)
    return root.parent / f"{root.name}-Backups"


def backup_dir_target():
    """(مجلد النسخ الفعلي، ملاحظة الإعداد).

    مجلد النسخ داخل مجلد البرنامج مرفوض بقاعدة أحمد («إجباري»): مجلد
    البرنامج يُستبدل عند التحديث أو يُعاد تثبيته بعد تلف ويندوز، فالنسخ
    داخله تضيع معه — وهي بالضبط الحالة اللي الباك أب موجود عشانها. في
    حزمة عميل تُقرأ القيمة المرفوضة كأنها غير مضبوطة ويُستخدم الافتراضي
    الآمن خارج البرنامج، والملاحظة تقول للمالك أين صارت النسخ وكيف يظبط
    BACKUP_DIR بنفسه. لا رفض هنا: رفض النسخ كله أسوأ من نسخة في مكان
    أفضل، والقاعدة نفسها محفوظة (لا شيء يُكتب داخل مجلد البرنامج).
    """
    configured = str(getattr(settings, "BACKUP_DIR", "") or "").strip()
    base = Path(configured) if configured else (settings.BASE_DIR / "backups")
    notice = {"configured": str(base), "effective": str(base), "moved": False, "message": ""}
    root = client_install_root()
    if root is None or not _path_inside(base, root):
        return base, notice
    effective = safe_default_backup_dir(root)
    others = other_drive_letters(exclude=_windows_drive(str(root)))
    drive_hint = (
        f" وفيه درايف تاني على الجهاز ({'، '.join(sorted(others))}:) — الأفضل تحط مجلد النسخ عليه." if others else ""
    )
    notice.update(
        {
            "effective": str(effective),
            "moved": True,
            "message": (
                f"مجلد النسخ «{base}» جوه مجلد البرنامج، ومجلد البرنامج بيتبدل عند التحديث "
                f"أو يتشال عند إعادة التثبيت — فالنسخ كانت هتضيع معاه. النسخ بتتحفظ دلوقتي "
                f"في «{effective}». ظبط BACKUP_DIR في .env على مجلد خارج مجلد البرنامج "
                f"(والأفضل على درايف تاني) عشان كل الأدوات تستخدمه من غير تحويل — "
                f"والنسخ القديمة اللي في «{base}» انقلها بيدك.{drive_hint}"
            ),
        }
    )
    return effective, notice


def backup_dir_notice():
    """ملاحظة إعداد مجلد النسخ كما هي — بلا إنشاء مجلد ولا كتابة."""
    return backup_dir_target()[1]


_BACKUP_DIR_NOTICE_LOGGED = False


def _log_backup_dir_notice(notice):
    """سطر واحد في اللوج لكل عملية: التحويل حدث، والملاحظة الكاملة في الشاشة."""
    global _BACKUP_DIR_NOTICE_LOGGED
    if _BACKUP_DIR_NOTICE_LOGGED:
        return
    _BACKUP_DIR_NOTICE_LOGGED = True
    logger.warning(
        "مجلد النسخ «%s» جوه مجلد البرنامج — النسخ بتتحفظ في «%s»",
        notice["configured"],
        notice["effective"],
    )


def backup_dir():
    """مجلد النسخ التلقائية — BACKUP_DIR، أو بديل آمن خارج مجلد البرنامج.

    المجلد يحمل نسخًا كاملة مشفرة ونسخ شركات: على POSIX يُضيَّق لمالكه
    فقط (0700) عند كل وصول، فلا يقرأ مستخدم آخر على نفس الجهاز أسماء
    النسخ وأحجامها ولا يزرع رابطًا رمزيًا بينها (بند حزمة ٥٢). الوجهة
    الثانية مجلد يختاره المدير على درايف آخر ولا تُمسّ صلاحياته هنا.

    المجلد الفعلي هو ما يعيده ``backup_dir_target``: قيمة داخل مجلد
    البرنامج في حزمة عميل لا تُستخدم (انظر الشرح هناك)، وكل المسارات
    (النسخ والاستعادة والتجربة والتقليم والقائمة) تقرأ من هنا فلا تختلف.
    """
    base, notice = backup_dir_target()
    if notice["moved"]:
        _log_backup_dir_notice(notice)
    base.mkdir(parents=True, exist_ok=True)
    _harden_private_path(base, 0o700)
    return base


# ---------------------------------------------------------------------------
# مؤشر تقدم النسخة/التصدير — ملف صغير يقرأه شاشة النسخ
# ---------------------------------------------------------------------------

PROGRESS_FILENAME = ".backup-progress.json"
# بعد هذه المدة بلا تحديث يُعدّ المؤشر مهجورًا (عملية ماتت أو انقطع الطلب)
# فلا تظل الشاشة تقول «جاري النسخ» للأبد.
PROGRESS_STALE_SECONDS = 600
PROGRESS_PHASES = {
    "starting": "تهيئة النسخة",
    "dump": "جاري أخذ نسخة قاعدة البيانات",
    "media": "جاري تجميع المرفقات",
    "package": "جاري بناء الحزمة",
    "encrypt": "جاري التشفير",
    "export": "جاري تصدير بيانات الشركة",
    "secondary": "جاري النسخ إلى الوجهة الثانية",
    "done": "اكتملت النسخة",
    "failed": "فشلت النسخة",
}


def progress_path():
    """ملف المؤشر خارج مجلد النسخ: قائمة النسخ تُعرض للمستخدم، وملف حالة
    داخلي بينها يبدو نسخة تالفة. اسمه يحمل اسم القاعدة حتى لا يتشارك
    تنصيبان على نفس الجهاز مؤشرًا واحدًا."""
    try:
        database = str(db_settings().get("NAME") or "erp")
    except Exception:
        database = "erp"
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", database)
    return Path(tempfile.gettempdir()) / f"erp-v3-backup-progress-{safe}.json"


def write_backup_progress(phase, **extra):
    """يسجّل طور العملية الحالية — كتابة ذرية صغيرة، لا تُفشل العملية.

    الشاشة كانت تقف ساكتة حتى تنتهي النسخة أو تنتهي مهلة الخادم، فيظن
    المستخدم أنها فشلت فيبدأ نسخة ثانية فوق الأولى. المؤشر ملف صغير
    (لا صف قاعدة) لأن النسخة نفسها قد تعمل قبل أي كتابة في القاعدة.
    """
    if not extra.get("started_at"):
        # الطور الجديد يكمل نفس العملية: وقت البداية يُحفظ من الطور السابق
        # حتى يقيس elapsed زمن النسخة كلها لا زمن آخر طور.
        extra["started_at"] = read_backup_progress().get("started_at") or time.time()
    payload = {
        "phase": phase,
        "label": PROGRESS_PHASES.get(phase, phase),
        "started_at": extra.pop("started_at", None) or time.time(),
        "updated_at": time.time(),
        **extra,
    }
    try:
        path = progress_path()
        # اسم مؤقت عشوائي بـmkstemp (0600) بدل «<الاسم>.tmp» الثابت في مجلد
        # النظام المؤقت: الاسم الثابت في مجلد يشاركه كل مستخدمي الجهاز كان
        # يقبل أن يزرع أحدهم رابطًا رمزيًا عنده فيُكتب فوق ملف آخر بصلاحية
        # حساب البرنامج.
        descriptor, temp_name = tempfile.mkstemp(prefix=".erp-v3-progress-", dir=str(path.parent))
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False))
            os.replace(temp_name, path)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
    except OSError:
        logger.warning("تعذّر كتابة مؤشر تقدم النسخة", exc_info=True)
    return payload


def read_backup_progress():
    """حالة العملية كما تراها الشاشة: جارية؟ في أي طور؟ ومنذ متى؟"""
    try:
        payload = json.loads(progress_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"running": False, "phase": "", "label": "", "elapsed_seconds": 0}
    updated = float(payload.get("updated_at") or 0)
    age = max(0.0, time.time() - updated)
    running = payload.get("phase") not in ("done", "failed") and age < PROGRESS_STALE_SECONDS
    started = float(payload.get("started_at") or updated or time.time())
    return {
        "running": running,
        "phase": payload.get("phase", ""),
        "label": payload.get("label", ""),
        "started_at": payload.get("started_at"),
        "updated_at": updated or None,
        "elapsed_seconds": int(max(0.0, time.time() - started)),
        "stale": age >= PROGRESS_STALE_SECONDS,
        "filename": payload.get("filename", ""),
        "kind": payload.get("kind", ""),
        "detail": payload.get("detail", ""),
    }


# ---------------------------------------------------------------------------
# محتويات الحزمة: المرفقات والمفاتيح والترخيص
# ---------------------------------------------------------------------------


def media_root_path():
    """مجلد المرفقات (MEDIA_ROOT) أو None إن لم يُضبط."""
    value = getattr(settings, "MEDIA_ROOT", "") or ""
    return Path(value) if str(value).strip() else None


def license_file_path():
    """ملف الترخيص (ERP_LICENSE_FILE) أو None إن لم يُضبط."""
    value = (getattr(settings, "LICENSE_FILE", "") or "").strip()
    return Path(value) if value else None


def package_keys():
    """المفاتيح التي يحتاجها من يستعيد على جهاز آخر — مفتاح تشفير الحقول.

    بدونه تُستعاد القاعدة وتبقى أرقام الموظفين القومية وحساباتهم البنكية
    غير قابلة للفك (Fernet). مفتاح تشفير النسخة **لا** يُضمَّن: الحزمة
    مشفّرة به، ووضعه داخلها يجعلها تُفتح بلا سر — البيان يقول ذلك صراحة
    وشاشة النسخ تنبّه العميل إلى حفظه خارج السيرفر.
    """
    source = str(getattr(settings, "FIELD_ENCRYPTION_KEY_SOURCE", "") or "")
    if source in ("derived", "testing"):
        # مفتاح مشتق من SECRET_KEY أو مفتاح اختبارات: ليس مفتاح بيانات حقيقي.
        return {}
    text = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "").strip()
    if not text:
        path = (getattr(settings, "FIELD_ENCRYPTION_KEY_FILE", "") or "").strip()
        if path:
            try:
                text = Path(path).read_text(encoding="utf-8").strip()
            except OSError:
                text = ""
    return {"field_encryption.key": text} if text else {}


def package_snapshot(*, include_paths=False):
    """ما ستحتويه النسخة القادمة، وما سيبقى خارجها — تعرضه شاشة النسخ.

    هذا حساب من حالة السيرفر الآن (لا قراءة ملف نسخة): هل المرفقات موجودة،
    هل مفتاح الحقول مضبوط، هل الترخيص موجود. أي جزء ناقص يظهر في
    ``missing`` بنص عربي صريح، و``warning`` يجمعها في تحذير واحد.
    """
    media_files, media_notes = package.scan_media(media_root_path())
    files, size = package.media_totals(media_files)
    keys = package_keys()
    license_path = license_file_path()
    license_ok = bool(license_path and license_path.is_file())

    missing = list(media_notes)
    if not keys:
        missing.append(
            "المفاتيح: مفتاح تشفير الحقول (FIELD_ENCRYPTION_KEY) غير مضبوط على هذا السيرفر — "
            "الحقول المشفّرة (الرقم القومي/الحساب البنكي) لن تُقرأ بعد استعادة على جهاز آخر."
        )
    if not license_ok:
        missing.append("الترخيص: لا يوجد ملف ترخيص على هذا السيرفر (ERP_LICENSE_FILE) — لن يُضمَّن ترخيص في الحزمة.")

    snapshot = {
        "format": package.FORMAT,
        "includes": {"database": True, "media": True, "keys": bool(keys), "license": license_ok},
        "media": {"files": files, "bytes": size},
        "complete": not missing,
        "missing": missing,
        "warning": package.warning_text({"missing": missing}) if missing else None,
        "backup_key_included": False,
        "backup_key_note": (
            "مفتاح تشفير النسخة (BACKUP_ENCRYPTION_KEY) لا يُضمَّن داخل الحزمة عمدًا — "
            "احفظ نسخة منه خارج السيرفر؛ بدونه لا تُفتح أي نسخة."
        ),
    }
    if include_paths:
        snapshot["media_root"] = str(media_root_path() or "")
        snapshot["license_file"] = str(license_path or "")
    return snapshot


def _windows_drive(path_str):
    """حرف درايف ويندوز من مسار مثل D:\\Backups — أو None."""
    text = str(path_str or "").strip()
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        return text[0].upper()
    return None


def program_drive():
    """حرف درايف البرنامج على ويندوز، أو None خارج ويندوز.

    من BASE_DIR وحده: `backup_dir()` بيعمل المجلد، ودالة فحص مش المفروض
    تكتب على القرص.
    """
    return _windows_drive(str(settings.BASE_DIR)) or _windows_drive(str(getattr(settings, "BACKUP_DIR", "") or ""))


def secondary_drive_problem(path_str):
    """رسالة رفض إن كانت الوجهة الثانية على درايف البرنامج وفيه درايف تاني.

    قاعدة أحمد (١٣ ديسمبر): النسخة على درايف تاني **إجباري** لما الجهاز
    فيه أكتر من درايف، وتحذير بس لما الجهاز كله درايف واحد. التحذير وحده
    كان بيسمح بالوجهتين على نفس القرص، فالنسختين تضيعان مع بعض.
    """
    drive = _windows_drive(path_str)
    primary_drive = program_drive()
    if not drive or not primary_drive or drive != primary_drive:
        return None
    others = other_drive_letters(exclude=primary_drive)
    if not others:
        return None
    return (
        f"مجلد النسخة الثانية «{path_str}» على درايف البرنامج ({drive}:) وفيه درايف تاني على "
        f"الجهاز ({'، '.join(sorted(others))}:) — اختار مجلدًا على درايف مختلف، "
        "وإلا النسختان على نفس القرص وتضيعان مع بعض."
    )


def secondary_drive_warning(path_str):
    """تنبيه إن كانت الوجهة الثانية على نفس درايف البرنامج أو C:."""
    drive = _windows_drive(path_str)
    if not drive:
        return None
    primary_drive = program_drive()
    if drive == "C" or (primary_drive and drive == primary_drive):
        return (
            f"تنبيه: الوجهة على الدرايف {drive}: وهو نفس درايف البرنامج/النظام — "
            "الأفضل درايف آخر (مثل D:) حتى لا تضيع النسختان معًا."
        )
    return None


def secondary_root():
    """جذر مجلدات النسخة الثانية المسموح بها (BACKUP_SECONDARY_ROOT)."""
    return str(getattr(settings, "BACKUP_SECONDARY_ROOT", "") or "").strip()


def validate_secondary_dir(path_str):
    """التحقق أن المجلد داخل الجذر المسموح، وقابل للإنشاء والكتابة.

    المسار مقيّد بـ BACKUP_SECONDARY_ROOT: أي مسار خارجه يُرفض قبل إنشاء
    أي مجلد، فلا يستطيع مدير ضبط الوجهة الثانية على مسار نظام حساس.
    يعيد (Path, warning) أو يرفع BackupError برسالة عربية واضحة.
    """
    text = (path_str or "").strip()
    if not text:
        raise BackupError("أدخل مسار مجلد النسخة الثانية، مثل D:\\ERP-v3-Backups.")
    root = secondary_root()
    if not root:
        raise BackupError(
            "لم يُضبط جذر مجلدات النسخة الثانية (BACKUP_SECONDARY_ROOT) على السيرفر — "
            "اضبطه أولًا (مثل D:\\ERP-v3-Backups) ثم ضع مجلد النسخة داخله."
        )
    try:
        root_path = Path(root).resolve()
        resolved = Path(text).resolve()
    except OSError as exc:
        raise BackupError(f"تعذّر تحليل مسار النسخة الثانية «{text}». ({exc.strerror or exc})")
    if not resolved.is_relative_to(root_path):
        raise BackupError(f"مجلد النسخة الثانية «{text}» خارج الجذر المسموح «{root}» — اختر مجلدًا داخله.")
    problem = secondary_drive_problem(text)
    if problem:
        raise BackupError(problem)
    path = Path(text)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".erp-v3-write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as exc:
        raise BackupError(
            f"تعذّر استخدام مجلد النسخة الثانية «{text}» — تأكد أن الدرايف موجود "
            f"وأن المسار قابل للكتابة. ({exc.strerror or exc})"
        )
    return path, secondary_drive_warning(text)


def get_backup_settings(company):
    from .models import BackupSettings

    if company is None:
        return None
    settings_obj, _ = BackupSettings.objects.get_or_create(company=company)
    return settings_obj


def read_backup_settings(company):
    """إعدادات النسخة الثانية كما هي — بلا إنشاء.

    GET لا يكتب: ``get_backup_settings`` يعمل get_or_create، فطلب حالة
    بصلاحية عرض كان ينشئ صف إعدادات لشركة لا إعدادات لها (16/12 بند 4/8).
    """
    from .models import BackupSettings

    if company is None:
        return None
    return BackupSettings.objects.filter(company=company).first()


def pending_reset_backups():
    """أسماء النسخ التي يعتمد عليها طلب تصفير معلّق — لا يمسّها التقليم.

    طلب التصفير يأخذ نسخته ثم ينتظر تأكيدًا؛ حذف تلك النسخة قبل التأكيد
    يترك المسح بلا مرجع يُستعاد منه. الطلبات المنتهية أو المستخدمة لا
    تحمي شيئًا.
    """
    from .models import ResetRequest

    return set(
        ResetRequest.objects.filter(used_at__isnull=True, expires_at__gt=timezone.now())
        .exclude(backup_filename="")
        .values_list("backup_filename", flat=True)
    )


def _prune_dir(directory, prefix, keep, company=None, keep_days=None):
    """حذف النسخ القديمة والاحتفاظ بآخر `keep` نسخة — ولا تقل عن نسخة واحدة.

    keep=0 (أو أي قيمة أقل من 1) كان يمحو كل النسخ المجدولة: سياسة الاحتفاظ
    لا تفرّغ المجلد أبدًا، فآخر نسخة تبقى دائمًا (النسخة هي شبكة الأمان
    الأخيرة، وحذفها يجعل التقليم نفسه سببَ فقدان البيانات).

    company: يقتصر التقليم على ملفات تلك الشركة الموسومة (c<id>). الملفات
    بلا وسم لا تُحذف ولا تُحسب في نافذة الاحتفاظ: الوسم الغائب يعني «لا
    نعرف لمن»، وقد تكون نسخة شركة أخرى من إصدار سابق — تقليمُ شركةٍ يمحو
    احتياطيَّ شركةٍ أخرى هو أسوأ ما يمكن أن يفعله التقليم.
    """
    files = sorted(
        Path(directory).glob(f"{prefix}*.dump"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    company_id = company if isinstance(company, int) else getattr(company, "pk", None)
    if company_id is not None:
        files = [path for path in files if backup_file_company_id(path.name) == company_id]
    # نسخة يعتمد عليها طلب تصفير معلّق لا يمسّها التقليم: حذفها يجعل
    # المسح بلا نسخة يستعيد منها أحد. الحماية داخل التقليم نفسه لأن
    # التقليم قد يعمل بين الطلب والتأكيد.
    protected = pending_reset_backups()
    keep = max(1, int(keep or 0))
    # keep_days محفوظ في التوقيع لتوافق المستدعين، لكنه لم يعد يحذف
    # داخل نافذة العدد (بند ٣٤ أدناه).
    _ = keep_days
    removed = 0
    for old in files[keep:]:
        if old.name in protected:
            continue
        try:
            old.unlink()
            removed += 1
            try:
                backup_checksum_path(old).unlink()
            except OSError:
                pass
        except OSError:
            logger.warning("تعذّر حذف نسخة قديمة: %s", old)
    # بند ٣٤: العمر لا يمحو نافذة العدد. أحدث `keep` نسخة محفوظة مهما
    # قدمت — جدول أسبوعي keep=7 ونسخة عمرها ٣٥ يومًا ضمن خمس فقط كانت
    # تُحذف بالعمر، وتوقف ٣١ يومًا ثم نجاح كان يمحو التاريخ إلا
    # الجديدة رغم أن العدد لم يبلغ السقف. العمر يخص ما زاد عن العدد
    # فقط، وما زاد عن العدد حُذف بالعدد أصلًا في الحلقة أعلاه (عدا
    # المحمي بطلب تصفير معلّق، ولا يمسّه العمر أيضًا).
    return removed


def _company_tag(prefix, company):
    """بادئة ملف النسخة ومعها معرّف الشركة: erp-v3-...-c<id>-<وقت>-<رمز>.

    اسم الملف يحمل الشركة التي تخصها النسخة، فيُعرف مالك الملف من اسمه
    حتى لو ضاع سجل التشغيل، ولا يُخدم ملف شركة لحساب شركة أخرى.
    """
    company_id = company if isinstance(company, int) else getattr(company, "pk", None)
    return f"{prefix}{COMPANY_TAG}{company_id}-" if company_id else prefix


def backup_file_company_id(filename):
    """معرّف الشركة من اسم ملف النسخة، أو None لملف قديم بلا معرّف."""
    import re

    match = re.search(r"-c(\d+)-\d{8}_\d{6}", filename or "")
    return int(match.group(1)) if match else None


def verify_backup_file_owner(user, filename):
    """يتحقق أن ملف نسخة محفوظة يخص شركة الطالب، وإلا رفض صريح.

    ثلاث طبقات: مشرف عام يمر (هو مالك السيرفر)، ثم معرّف الشركة في اسم
    الملف، ثم سجل يثبت الملكية (BackupRun للنسخ المجدولة أو ResetRequest
    للنسخ التلقائية). ملف بلا سجل ولا معرّف لا يُخدم لأحد غير المشرف
    العام: لا نسخة كاملة بلا دليل ملكية.

    يعيد معرّف الشركة المالك (أو None للمشرف العام).
    """
    if getattr(user, "is_superuser", False):
        return None
    company_id = getattr(user, "company_id", None)
    if company_id is None:
        raise BackupError("لا توجد شركة نشطة لهذا المستخدم — لا يمكن تحديد مالك النسخة.")
    tagged = backup_file_company_id(filename)
    if tagged is not None and tagged != company_id:
        raise BackupError("ملف النسخة يخص شركة أخرى — لا يمكن تنزيله من حسابك.")
    from .models import BackupRun, ResetRequest

    owner = BackupRun.objects.filter(filename=filename).values_list("company_id", flat=True).first()
    if owner is None:
        owner = ResetRequest.objects.filter(backup_filename=filename).values_list("company_id", flat=True).first()
    if owner is None:
        raise BackupError("لا يوجد سجل يثبت أن هذه النسخة تخص شركتك — تنزيلها مرفوض.")
    if owner != company_id:
        raise BackupError("ملف النسخة يخص شركة أخرى — لا يمكن تنزيله من حسابك.")
    return owner


def _copy_verified(source, dest):
    """نسخ ذرّي مع مطابقة SHA-256 — يعيد البصمة أو يرفع BackupError.

    الملف المؤقت في مجلد الوجهة نفسه (استبدال ذري على نفس نظام الملفات)،
    ويُحذف في كل مسار فشل، فلا يبقى في الوجهة الثانية ملف نصف مكتوب
    ولا ملف مؤقت يتكرر مع كل محاولة.
    """
    source = Path(source)
    dest = Path(dest)
    expected = _sha256_file(source)
    tmp = dest.with_name(f".{dest.name}.part-{secrets.token_hex(6)}")
    try:
        with open(source, "rb") as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out, length=1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        shutil.copystat(source, tmp)
        actual = _sha256_file(tmp)
        if actual != expected:
            raise BackupError("نسخة الوجهة الثانية لا تطابق بصمة الأصل — أُلغيت.")
        os.replace(tmp, dest)
        return actual
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            logger.warning("تعذّر حذف ملف نسخة مؤقت في الوجهة الثانية: %s", tmp)


def copy_to_secondary(company, primary_path, *, prefix, keep):
    """نسخ نسخة جديدة إلى الوجهة الثانية إن ضُبطت.

    لا يرفع استثناءً ولا يحذف الأساسية أبدًا؛ يعيد نتيجة صريحة
    {configured, ok, path, error, warning} وتُسجَّل في إعدادات الشركة.
    """
    result = {"configured": False, "ok": False, "path": "", "error": "", "warning": None, "sha256": ""}
    settings_obj = get_backup_settings(company)
    if settings_obj is None or not settings_obj.secondary_dir.strip():
        return result
    result["configured"] = True
    result["warning"] = secondary_drive_warning(settings_obj.secondary_dir)
    try:
        if not crypto.is_encrypted_file(primary_path):
            # لا يصل ملف غير مشفر إلى أي وجهة أبدًا.
            raise BackupError("رُفض نسخ ملف غير مشفر إلى الوجهة الثانية.")
        dest_dir, _ = validate_secondary_dir(settings_obj.secondary_dir)
        dest = dest_dir / Path(primary_path).name
        # نسخ ذرّي ببصمة: ملف نصف مكتوب في الوجهة الثانية (انقطاع كهرباء،
        # قرص شبكة يسقط) يبدو نسخة سليمة ويُكتشف وقت الكارثة فقط. يُكتب
        # إلى ملف مؤقت في المجلد نفسه، تُطابق بصمته، ثم يُستبدل ذريًا.
        digest = _copy_verified(primary_path, dest)
        result["sha256"] = digest
        # البصمة (.sha256) تسافر مع الملف: الاستعادة من الوجهة الثانية كانت
        # تفقد التحقق من البصمة لأن الملف الجانبي لم يكن يُنسخ، فنسخة ثانية
        # تبدو سليمة ولا يمكن إثبات أنها لم تتغيّر بعد نسخها.
        sidecar = backup_checksum_path(primary_path)
        if sidecar.is_file():
            try:
                _copy_verified(sidecar, backup_checksum_path(dest))
            except Exception as exc:  # noqa: BLE001 — الأساسية سليمة والملف نُسخ
                result["checksum_error"] = str(exc)
                logger.warning("تعذّر نسخ بصمة النسخة إلى الوجهة الثانية: %s", exc)
        # نفس بادئة الملفات الفعلية (بلا وسم شركة): الوسم يُطابق داخل
        # _prune_dir بحسب معرّف الشركة في اسم الملف — وبادئة موسومة كانت
        # لا تطابق ملفًا بلا وسم فلا يُقلَّم شيء في الوجهة الثانية أبدًا.
        _prune_dir(dest_dir, prefix, keep, company=company)
        result.update(ok=True, path=str(dest))
    except Exception as exc:  # فشل الثانية يُسجَّل ولا يكسر الأساسية
        result["error"] = str(exc)
        logger.warning("فشل نسخ النسخة الاحتياطية إلى الوجهة الثانية: %s", exc)
    settings_obj.last_secondary_status = "OK" if result["ok"] else "FAILED"
    settings_obj.last_secondary_error = result["error"]
    settings_obj.last_secondary_at = timezone.now()
    settings_obj.save(
        update_fields=["last_secondary_status", "last_secondary_error", "last_secondary_at", "updated_at"]
    )
    return result


def run_pg_dump(output_path):
    """تنفيذ pg_dump -Fc في output_path. يرفع BackupError عند الفشل."""
    assert_pg_versions_compatible("pg_dump")
    s = db_settings()
    cmd = [
        _pg_tool("pg_dump"),
        # -w: لا سؤال كلمة سر أبدًا. غيابها فشل فوري برسالة، لا تعليق.
        "-w",
        "-Fc",
        "--no-owner",
        "--no-privileges",
        "-h",
        s["HOST"],
        "-p",
        s["PORT"],
        "-U",
        s["USER"],
        "-d",
        s["NAME"],
        "-f",
        str(output_path),
    ]
    result = _run_pg(cmd, timeout=3600, what="إنشاء النسخة الاحتياطية")
    if result.returncode != 0:
        raise BackupError(_pg_failure(result.stderr, what="فشل إنشاء النسخة الاحتياطية"))
    return Path(output_path)


def _rescan_media_after_dump(first_files, first_notes):
    """إعادة جرد المرفقات بعد pg_dump وملاحظة ما تغيّر بين المسحتين.

    النسخة تشمل القاعدة والمرفقات معًا، فمسح المرفقات قبل الـdump يجعل
    ملفًا كُتب أثناءه داخل القاعدة وخارج الحزمة (أو العكس): نسخة تبدو
    سليمة وتفشل عند الاستعادة. المسح الثاني بعد الـdump يقلّص الفجوة
    إلى أضيق نافذة، ويُسجّل الفرق صريحًا في البيان (أُضيف/اختفى).
    """
    second_files, second_notes = package.scan_media(media_root_path())
    first = {name for name, _size in first_files}
    second = {name for name, _size in second_files}
    added = sorted(second - first)
    removed = sorted(first - second)
    notes = list(second_notes)
    if added:
        notes.append(f"المرفقات: {len(added)} ملفًا أُضيف أثناء أخذ النسخة وضُمّ إلى الحزمة (بعد إعادة المسح).")
    if removed:
        notes.append(f"المرفقات: {len(removed)} ملفًا اختفى أثناء أخذ النسخة — القاعدة قد تشير إلى ملف غائب من الحزمة.")
    return second_files, notes


def app_version():
    """إصدار البرنامج كما يسجّله بيان الحزمة (فارغًا إن لم يكن معروفًا)."""
    for name in ("APP_VERSION", "VERSION"):
        value = str(getattr(settings, name, "") or "").strip()
        if value:
            return value
    return ""


def write_encrypted_backup(output_path):
    """حزمة نسخة كاملة مشفرة في output_path — المسار الوحيد لإنشاء نسخة.

    القفل العام (مشترك): لا تُقرأ القاعدة لنسخة بينما تُبدّل استعادة أو
    يجري تصفير — وإلا خرجت نسخة من قاعدة في منتصف إعادة تسميتها.
    """
    write_backup_progress("starting", started_at=time.time(), kind="full")
    with maintenance_lock(shared=True):
        try:
            result = _write_encrypted_backup_locked(output_path)
        except BaseException as exc:
            write_backup_progress("failed", kind="full", detail=str(exc)[:200])
            raise
    write_backup_progress("done", kind="full", filename=Path(output_path).name)
    return result


def _write_encrypted_backup_locked(output_path):
    """بناء الحزمة نفسها — تُستدعى تحت قفل الصيانة المشترك فقط.

    1. تحميل المفتاح أولًا (غيابه يفشل قبل أي pg_dump).
    2. جرد المرفقات وحساب المساحة: الحزمة تحمل القاعدة + المرفقات، ثم
       الـtar ثم الملف المشفر — أي ضعف الحجم تقريبًا.
    3. pg_dump إلى ملف صريح مؤقت داخل مجلد خاص (0700) بجوار الوجهة.
    4. بناء الحزمة: قاعدة البيانات + المرفقات + المفاتيح + الترخيص + بيان
       يذكر ما شملته وما غاب.
    5. تشفير الحزمة كلها إلى الوجهة بكتابة ذرية (لا يظهر الملف إلا كاملًا).
    6. حذف المجلد المؤقت في كل الحالات.
    الوجهة الثانية والتنزيل يأخذان الملف المشفر فقط.
    """
    try:
        key, keys = crypto.load_keys()
    except crypto.BackupCryptoError as exc:
        raise BackupError(str(exc))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # جرد واحد للمرفقات: يُستخدم في تقدير المساحة وفي بناء الحزمة نفسها،
    # فلا يُقرأ المجلد مرتين ولا يختلف ما حُسب عمّا ضُمّ.
    media_files, media_notes = package.scan_media(media_root_path())
    _media_count, media_bytes = package.media_totals(media_files)
    # مساحة كافية قبل أي كتابة — pg_dump المقطوع بسبب قرص ممتلئ يترك
    # ملفًا ناقصًا وفشلًا متأخرًا بدل رسالة واضحة. الحاجة: نسخة صريحة من
    # القاعدة + tar بقدر القاعدة والمرفقات + الملف المشفر بمثلهما.
    floor = int(getattr(settings, "BACKUP_MIN_FREE_BYTES", BACKUP_MIN_FREE_BYTES) or 0)
    needed = max(floor, (media_bytes + (database_size_bytes() or 0)) * 2)
    assert_disk_space(output_path, required_bytes=needed)
    work = Path(tempfile.mkdtemp(prefix=".erp-v3-plain-", dir=output_path.parent))
    heartbeat = _heartbeat_dir(work)
    heartbeat.__enter__()
    try:
        # اسم عشوائي فريد بالمللي ثانية داخل مجلد 0700: لا اسم متوقع
        # يمكن تخمينه أو تعارضه مع عملية أخرى.
        plain = work / f"plain-{time.time_ns()}-{secrets.token_hex(8)}.dump"
        fd = os.open(plain, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        write_backup_progress("dump", kind="full")
        run_pg_dump(plain)
        write_backup_progress("media", kind="full")
        # جرد المرفقات قبل الـdump كان يترك فجوة: ملف يُكتب أثناء الـdump
        # يظهر في القاعدة ولا يظهر في الحزمة (أو العكس) فتُستعاد قاعدة
        # تشير إلى ملف غائب. إعادة المسح بعد انتهاء الـdump تجعل الجرد
        # أقرب ما يمكن إلى لحظة بناء الحزمة، وتُسجّل ما تغيّر بين المسحتين
        # في ملاحظات البيان بدل أن يضيع.
        media_files, media_notes = _rescan_media_after_dump(media_files, media_notes)
        fresh_count, fresh_bytes = package.media_totals(media_files)
        if fresh_bytes > media_bytes:
            assert_disk_space(
                output_path,
                required_bytes=max(floor, (fresh_bytes + (database_size_bytes() or 0)) * 2),
            )
        media_bytes = fresh_bytes
        # تحقق قبل التشفير (والملف الصريح بين أيدينا): رأس pg_dump + فهرس
        # pg_restore -l + بصمة جداول البرنامج. نسخة لا تُقرأ ليست نسخة،
        # والفشل هنا فشل صريح لا نجاح.
        if _verify_after_create():
            ok, reason = validate_backup(plain, allow_plaintext=True)
            if not ok:
                raise BackupError(f"النسخة لم تجتز التحقق بعد إنشائها: {reason}")
        bundle_path = work / f"package-{time.time_ns()}-{secrets.token_hex(8)}.tar"
        write_backup_progress("package", kind="full")
        try:
            manifest = package.build_package(
                bundle_path,
                db_dump=plain,
                media_root=media_root_path(),
                media_files=media_files,
                media_notes=media_notes,
                license_file=license_file_path(),
                keys=package_keys(),
                database=db_settings()["NAME"],
                app_version=app_version(),
            )
        except package.PackageError as exc:
            raise BackupError(str(exc))
        write_backup_progress("encrypt", kind="full")
        try:
            crypto.encrypt_file(bundle_path, output_path, key)
        except (crypto.BackupCryptoError, OSError) as exc:
            raise BackupError(f"فشل تشفير النسخة الاحتياطية: {exc}")
    finally:
        heartbeat.__exit__(None, None, None)
        # الحذف مضمون حتى لو فشل pg_dump أو التشفير أو انقطع التيار في المنتصف.
        shutil.rmtree(work, ignore_errors=True)
    # تحقق الملف المشفر كما كُتب على القرص (وسم GCM لكل قطعة ومطابقة
    # المفتاح) ثم بصمة SHA-256 مسجّلة بجواره.
    if _verify_after_create():
        try:
            crypto.verify_encrypted_file(output_path, keys)
        except (crypto.BackupCryptoError, OSError) as exc:
            try:
                output_path.unlink()
            except OSError:
                pass
            raise BackupError(f"الملف المشفر لم يجتز التحقق بعد كتابته: {exc}")
    # ملخص الحزمة بجوار النسخة: شاشة النسخ تعرف من السطر الثاني في ملف
    # البصمة أن حزمة بعينها ناقصة — بلا فك تشفير ولا قراءة محتوى.
    write_backup_checksum(output_path, package.summary(manifest))
    # على ويندوز الورقة ورقتها البصمة ترثان ACL المجلد؛ يُثبَّت عليهما
    # صراحةً حتى لا يعتمد الأمر على صلاحية المجلد لحظة الإنشاء وحدها.
    _harden_private_path(output_path, 0o600)
    _harden_private_path(backup_checksum_path(output_path), 0o600)
    return output_path


def backup_filename_now(prefix="erp-v3-backup-", company=None):
    """اسم ملف نسخة فريد، ويحمل شركته إن مُرِّرت.

    ميكروثانية + رمز عشوائي: عمليتان تبدآن في الثانية نفسها لا تتشاركان
    اسم الملف أبدًا فلا تكتب إحداهما فوق نسخة الأخرى. ومع `company`
    يدخل معرّف الشركة في الاسم (c<id>) فيُعرف مالك الملف من اسمه.
    """
    ts = timezone.now().strftime("%Y%m%d_%H%M%S_%f")
    return f"{_company_tag(prefix, company)}{ts}-{secrets.token_hex(4)}.dump"


def remote_upload(company, primary_path, *, prefix, keep):
    """رفع النسخة إلى الوجهة الخارجية — غلاف لا يرفع استثناءً أبدًا.

    موضوع في دالة مستقلة حتى تستخدمه النسخة التلقائية والمجدولة وإعادة
    محاولة الوجهة الثانية بالمنطق نفسه، وحتى لا يتسرّب أي استثناء إلى
    مسار أخذ النسخة المحلية.
    """
    try:
        from . import remote as remote_module

        return remote_module.upload_backup(company, primary_path, prefix=prefix, keep=keep)
    except Exception as exc:  # noqa: BLE001 — الوجهة الخارجية لا تكسر النسخة المحلية
        logger.warning("تعذّر رفع النسخة إلى الوجهة الخارجية: %s", exc)
        return {"configured": False, "ok": False, "error": str(exc), "uploaded": [], "verified": False}


def create_auto_backup(company=None):
    """نسخة احتياطية تلقائية محفوظة على القرص (لطلبات التصفير).

    تعيد بياناتها (اسم الملف/الحجم/التاريخ/رابط التنزيل). النسخ القديمة
    تُحذف تلقائيًا ويُحتفظ بآخر AUTO_BACKUP_KEEP نسخ فقط.
    """
    filename = backup_filename_now(prefix=AUTO_BACKUP_PREFIX, company=company)
    path = safe_backup_path(filename)
    write_encrypted_backup(path)
    size = path.stat().st_size
    secondary = copy_to_secondary(company, path, prefix=AUTO_BACKUP_PREFIX, keep=AUTO_BACKUP_KEEP)
    # الوجهة الخارجية (Drive/S3/WebDAV/SFTP): لا تُرفع إلا نسخة مشفرة،
    # وفشلها لا يفشل النسخة المحلية — يُسجّل ويظهر تنبيهًا مستقلًا.
    remote = remote_upload(company, path, prefix=AUTO_BACKUP_PREFIX, keep=AUTO_BACKUP_KEEP)
    prune_auto_backups(company=company)
    return {
        "filename": filename,
        "size": size,
        "created_at": timezone.now().isoformat(),
        # مسار نسبي لجذر الـAPI: الواجهة تضيف /api بنفسها (apiDownload)،
        # فـ«/api/backup/...» هنا صار «/api/api/backup/...» و404 صامت.
        "download_url": f"/backup/auto/{filename}/",
        "secondary": secondary,
        "remote": remote,
        # ما شملته الحزمة فعلًا وما غاب منها — يُعرض للمستخدم قبل التصفير.
        "package": read_backup_package_info(path),
    }


SCHEDULED_BACKUP_PREFIX = "erp-v3-scheduled-backup-"


def prune_scheduled_backups(keep=7, company=None):
    """حذف النسخ المجدولة القديمة والاحتفاظ بآخر `keep` نسخة.

    مع `company` يقتصر الحذف على ملفات تلك الشركة وحدها: جدول شركة لا
    يمحو احتياطي شركة أخرى مهما كان الاحتفاظ صغيرًا.
    """
    _prune_dir(backup_dir(), SCHEDULED_BACKUP_PREFIX, keep, company=company)
    # نسخ الأداة اليدوية لا تُحذف — تُذكر في التقرير والتحذير فقط.
    report_manual_backups()


# نسخ أداة المالك اليدوية: `erp-v3-<قاعدة>-<yyyyMMdd-HHmmss>.dump`
# (Admrail-Backup.ps1). نمط الاسم مختلف عن نسخ البرنامج (فاصلات سفلية
# ورمز عشوائي)، فتقليم نسخ البرنامج ما كان يراها أبدًا.
MANUAL_BACKUP_PATTERN = re.compile(r"^erp-v3-.+-\d{8}-\d{6}\.dump$")
MANUAL_BACKUP_KEEP = 1  # عتبة التقرير فقط — لا حذف لنسخ الأداة اليدوية


def is_manual_backup_filename(filename):
    """True لاسم نسخة أداة المالك اليدوية (لا نسخة برنامج)."""
    return bool(MANUAL_BACKUP_PATTERN.match(filename or ""))


def report_manual_backups(directory=None, keep=MANUAL_BACKUP_KEEP, keep_days=None):
    """تقرير بنسخ أداة المالك اليدوية القديمة — **بلا حذف أي ملف**.

    تحذير بدل حذف — قرار تشغيلي من مساعد المالك، متسق مع اتجاه المالك في
    عدم الحذف التلقائي: نسخة عملها هو بيده من الأداة تُذكر بالاسم والحجم
    والعمر ويحذفها هو من تاب قاعدة البيانات بضغطة. نفس المنطق في قواعد
    الرجوع القديمة: التقليم
    التلقائي للنسخ المجدولة يبقى (القرص لازم يتنضف)، أما النسخة اليدوية
    فلا. كان `prune_manual_backups` يحذف ما زاد عن الأحدث إذا تجاوز
    `BACKUP_RETENTION_DAYS`، فنسخة أخذها المالك قبل تحديث أو قبل تصفير
    كانت تختفي في أول نسخة مجدولة تالية.

    يعيد [{name, size_bytes, age_days}] لما زاد عن `keep` وتجاوز
    `keep_days` — للعرض في شاشة النسخ والتنبيه، لا للحذف.
    """
    base = Path(directory) if directory else backup_dir()
    if not base.exists():
        return []
    files = sorted(
        (path for path in base.glob("erp-v3-*.dump") if is_manual_backup_filename(path.name)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    keep = max(1, int(keep or 0))
    days = keep_days if keep_days is not None else getattr(settings, "BACKUP_RETENTION_DAYS", BACKUP_RETENTION_DAYS)
    now = time.time()
    stale = []
    for old in files[keep:]:
        try:
            info = old.stat()
        except OSError:
            continue
        age_days = (now - info.st_mtime) / 86400
        if days and int(days) > 0 and age_days < int(days):
            continue
        stale.append({"name": old.name, "size_bytes": info.st_size, "age_days": round(age_days, 1)})
    if stale:
        logger.warning(
            "نسخ أداة المالك القديمة لم تُحذف (تحذير — لا حذف تلقائي) بالاسم والحجم والعمر: %s",
            "، ".join(f"{item['name']} ({item['age_days']} يومًا، {item['size_bytes']} بايت)" for item in stale[:10]),
        )
    return stale


def prune_manual_backups(directory=None, keep=MANUAL_BACKUP_KEEP, keep_days=None):
    """اسم قديم محفوظ للتوافق — صار تقريرًا بلا حذف (report_manual_backups)."""
    return report_manual_backups(directory, keep=keep, keep_days=keep_days)


SCHEDULED_BACKUP_MAX_ATTEMPTS = 3
SCHEDULED_BACKUP_RETRY_DELAY_SECONDS = 60
SCHEDULED_BACKUP_RETRY_AFTER_MINUTES = 60
# إعادة محاولة النسخة الثانية وحدها: النسخة الأساسية نجحت، فلا داعي
# لإعادة pg_dump كل ساعة. بعد هذا الحد يتوقف التكرار ويظهر تنبيه ظاهر
# للمالك بدل محاولة أبدية صامتة.
BACKUP_ORPHAN_HOURS = 6
# النص الصريح أخطر من سجل معلّق: مهلة أقصر، والعملية الحية تحمي
# مجلدها بقلب نابض يلمس mtime كل دقيقة فلا يكنسه الكنس منتصف عمله.
PLAIN_ORPHAN_HOURS = 1
BACKUP_SECONDARY_MAX_ATTEMPTS = 3
BACKUP_SECONDARY_RETRY_AFTER_MINUTES = 60


def _last_restore_trial():
    """آخر تجربة استعادة مسجّلة في التدقيق، أو None إن لم تُجرَ قط."""
    try:
        from audit.models import AuditLog

        row = (
            AuditLog.objects.filter(action="restore", resource_type="restore", details__stage__startswith="trial-")
            .order_by("-created_at", "-id")
            .first()
        )
    except Exception:
        logger.warning("تعذّرت قراءة آخر تجربة استعادة من سجل التدقيق", exc_info=True)
        return None
    if row is None:
        return None
    details = row.details or {}
    return {
        "at": row.created_at.isoformat(),
        "ok": details.get("stage") == "trial-completed",
        "file": str(details.get("file") or ""),
    }


RESTORE_TRIAL_MAX_AGE_DAYS = 30


def restore_trial_state(now=None, *, last=None):
    """حالة تجربة الاستعادة الدورية: هل النسخ بتفتح فعلًا؟

    التجربة هي الدليل الوحيد إن النسخة بتستعاد. غيابها أو فشلها أو قدمها
    مشكلة تُقال بالاسم — لا فراغ في الشاشة ولا صمت. `last` يُمرَّر في
    الاختبارات (نفس شكل `_last_restore_trial`).
    """
    last = _last_restore_trial() if last is None else last
    now = now or timezone.now()
    if not last:
        return {
            "last_at": None,
            "last_ok": None,
            "file": "",
            "age_days": None,
            "due": True,
            "message": (
                "ما اتعملتش ولا تجربة استعادة — النسخ بتنجح من غير ما نتأكد إنها بتفتح. "
                "شغّل restore_trial (أو مهمة «ERP-v3 Restore Trial» في المجدول)."
            ),
        }
    age_days = None
    try:
        at = datetime.datetime.fromisoformat(str(last.get("at") or ""))
        if at.tzinfo is None:
            at = at.replace(tzinfo=datetime.timezone.utc)
        age_days = max(0, int((now - at).total_seconds() // 86400))
    except (TypeError, ValueError):
        age_days = None
    file_name = str(last.get("file") or "")
    if not last.get("ok"):
        return {
            "last_at": last.get("at"),
            "last_ok": False,
            "file": file_name,
            "age_days": age_days,
            "due": True,
            "message": (
                f"آخر تجربة استعادة فشلت ({file_name or '—'}) — النسخة اللي عليها الدور مش مضمونة. "
                "راجع سجل التدقيق وتأكد إن مفتاح النسخ موجود."
            ),
        }
    if age_days is None or age_days >= RESTORE_TRIAL_MAX_AGE_DAYS:
        age_text = f"من {age_days} يوم" if age_days is not None else "من مدة"
        return {
            "last_at": last.get("at"),
            "last_ok": True,
            "file": file_name,
            "age_days": age_days,
            "due": True,
            "message": (
                f"آخر تجربة استعادة ناجحة {age_text} ({file_name or '—'}) — "
                f"التجربة المفروض تتكرر كل {RESTORE_TRIAL_MAX_AGE_DAYS} يوم على الأكثر."
            ),
        }
    return {
        "last_at": last.get("at"),
        "last_ok": True,
        "file": file_name,
        "age_days": age_days,
        "due": False,
        "message": "",
    }


def backup_dir_alert():
    """تنبيه إن كان مجلد النسخ جوه مجلد البرنامج واتنقل تلقائيًا — أو None."""
    notice = backup_dir_notice()
    if not notice["moved"]:
        return None
    return {
        "kind": "backup_dir_inside_program",
        "severity": "warning",
        "title": "مجلد النسخ كان جوه مجلد البرنامج — اتنقل تلقائيًا",
        "detail": notice["message"],
        "link": "/backup",
        "amount": None,
    }


def _has_successful_backup_runs():
    """هل فيه نسخة ناجحة مسجّلة أصلًا؟ (بلا نسخ مفيش حاجة نتأكد منها)."""
    from .models import BackupRun

    try:
        return BackupRun.objects.filter(status__in=(BackupRun.STATUS_OK, BackupRun.STATUS_PARTIAL)).exists()
    except Exception:  # noqa: BLE001 — التنبيه لا يكسر قراءة اللوحة
        logger.warning("تعذّر فحص سجل النسخ الناجحة لتجربة الاستعادة", exc_info=True)
        return False


def restore_trial_alert(now=None, *, last=None):
    """تنبيه إن كانت تجربة الاستعادة مستحقة (فشلت/قدمت/ما اتعملتش مع نسخ شغالة).

    «ما اتعملتش ولا مرة» تتنبّه بعد ما تبقى فيه نسخ ناجحة مسجّلة: تثبيت
    جديد لسه ما خدش نسخة أصلًا مش مشكلة، لكن نسخ بتنجح شهور بلا تجربة
    استعادة هي بالظبط اللي بنحمّي منه.
    """
    state = restore_trial_state(now, last=last)
    if not state["due"]:
        return None
    if state["last_ok"] is None and not _has_successful_backup_runs():
        return None
    return {
        "kind": "backup_restore_trial_missing",
        "severity": "danger" if state["last_ok"] is False else "warning",
        "title": "تجربة استعادة النسخة محتاجة تشغيل",
        "detail": state["message"],
        "link": "/backup",
        "amount": None,
    }


def latest_backup_file():
    """أحدث ملف نسخة كاملة في مجلد النسخ (بلا روابط رمزية)، أو None."""
    candidates = [path for path in backup_dir().glob("erp-v3-*.dump") if path.is_file() and not path.is_symlink()]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def run_restore_trial(path=None, *, actor=None):
    """تجربة استعادة دورية في قاعدة مؤقتة (بند ٥٦) — بلا لمس قاعدة العمل.

    أحدث نسخة (أو ملف محدد) تُفك وتُستعاد كاملة في قاعدة تجربة مؤقتة،
    يُتحقق من مخططها وعدد شركاتها وترحيلاتها، ثم تُحذف قاعدة التجربة
    في كل مسار. النتيجة تُسجَّل في سجل التدقيق (نجاحًا وفشلًا) وتظهر في
    حالة المجدول، فلا تبقى «النسخ تنجح» هي الدليل الوحيد حتى يوم
    الكارثة. المرفقات لا تُستعاد في التجربة (قاعدة فقط) — اكتمال
    الحزمة يفحصه بيانها وبصمتها قبل البدء.
    """
    source = Path(path) if path else latest_backup_file()
    if source is None or not source.is_file():
        raise BackupError("لا توجد نسخة احتياطية لتجربة استعادتها — خذ نسخة أولًا ثم أعد التجربة.")
    trial_db = _restore_db_name(db_settings()["NAME"], "trial")
    started = time.monotonic()
    try:
        with maintenance_lock(shared=True):
            assert_backup_checksum(source)
            restore_to_database(source, trial_db)
            counts = _trial_database_counts(trial_db)
    except Exception as exc:
        _drop_database_quiet(trial_db)
        logger.error("فشلت تجربة استعادة النسخة %s: %s", source.name, exc)
        try:
            log_action(
                user=actor if getattr(actor, "pk", None) else None,
                company=None,
                action="restore",
                resource_type="restore",
                label=source.name,
                details={"stage": "trial-failed", "file": source.name, "error": str(exc)[:300]},
            )
        except Exception:
            logger.warning("تعذّر تسجيل فشل تجربة الاستعادة في التدقيق", exc_info=True)
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"فشلت تجربة استعادة النسخة «{source.name}»: {exc}") from exc
    _drop_database_quiet(trial_db)
    result = {
        "ok": True,
        "file": source.name,
        "trial_database": trial_db,
        "companies": counts["companies"],
        "migrations": counts["migrations"],
        "duration_seconds": round(time.monotonic() - started, 1),
        "at": timezone.now().isoformat(),
    }
    logger.info(
        "نجحت تجربة استعادة النسخة %s في %s ثانية (شركات %s، ترحيلات %s)",
        source.name,
        result["duration_seconds"],
        counts["companies"],
        counts["migrations"],
    )
    log_action(
        user=actor if getattr(actor, "pk", None) else None,
        company=None,
        action="restore",
        resource_type="restore",
        label=source.name,
        details={"stage": "trial-completed", **result},
    )
    return result


def _trial_database_counts(dbname):
    """عدد الشركات والترحيلات داخل قاعدة التجربة المستعادة."""
    s = db_settings()
    with psycopg.connect(
        dbname=dbname,
        user=s["USER"],
        password=s["PASSWORD"],
        host=s["HOST"],
        port=int(s["PORT"]),
        autocommit=True,
    ) as conn:
        companies = conn.execute("SELECT count(*) FROM core_company").fetchone()[0]
        migrations = conn.execute("SELECT count(*) FROM django_migrations").fetchone()[0]
    return {"companies": int(companies), "migrations": int(migrations)}


def scheduler_status(company, now=None):
    """حالة إعداد المجدول الخارجي كما يراها المدير (آخر/التالي/فشل/تأخر)."""
    from .models import BackupRun, BackupSchedule

    now = now or timezone.now()
    schedules = list(BackupSchedule.objects.filter(company=company).order_by("id")) if company else []
    active = [s for s in schedules if s.is_active]
    last_run = (
        BackupRun.objects.filter(company=company)
        .exclude(status=BackupRun.STATUS_SKIPPED)
        .order_by("-started_at")
        .first()
        if company
        else None
    )
    last_success = (
        BackupRun.objects.filter(company=company, status__in=(BackupRun.STATUS_OK, BackupRun.STATUS_PARTIAL))
        .order_by("-started_at")
        .first()
        if company
        else None
    )
    next_due = min((s.next_due_at(now) for s in active if s.next_due_at(now)), default=None)
    overdue = [s for s in active if s.is_overdue(now)]
    failed = [s for s in active if s.consecutive_failures > 0]
    # PARTIAL ليست إعدادًا سليمًا: الأساسية موجودة لكن الوجهة الثانية
    # ميتة، وإخفاؤها وراء setup_ok كان يطمئن المدير كذبًا.
    secondary_failed = bool(last_run and last_run.status == BackupRun.STATUS_PARTIAL)
    # آخر تجربة استعادة دورية (بند ٥٦): نسخ تنجح شهورًا لا تثبت أن
    # الاستعادة تعمل؛ التجربة تُسجَّل في التدقيق وتظهر هنا بتاريخها
    # ونتيجتها، وغيابها أصلًا معلومة يراها المدير لا فراغ صامت. «مستحقة»
    # تعني ما اتعملتش/فشلت/قدمت عن ٣٠ يوم — مش صمت.
    trial = restore_trial_state(now)
    # مجلد النسخ الفعلي: القيمة المضبوطة داخل مجلد البرنامج لا تُستخدم
    # (قاعدة أحمد «إجباري») — الشاشة لازم تقول المجلد اللي النسخ بتتكتب
    # فيه فعلًا، ومعه سبب التحويل لو حصل.
    dir_notice = backup_dir_notice()
    return {
        "configured": bool(active),
        "active_schedules": len(active),
        "setup_ok": bool(active) and not overdue and not failed and not secondary_failed,
        "secondary_failed": secondary_failed,
        # نسخ عملها المالك بيده من الأداة ولم تُحذف (قراره): بالاسم
        # والحجم والعمر — الحذف من تاب قاعدة البيانات بضغطته.
        "manual_backups_not_pruned": report_manual_backups() if company else [],
        "last_restore_trial_at": trial["last_at"],
        "last_restore_trial_ok": trial["last_ok"],
        "last_restore_trial_file": trial["file"],
        "restore_trial_due": trial["due"],
        "restore_trial_age_days": trial["age_days"],
        "restore_trial_message": trial["message"],
        "backup_dir": dir_notice["effective"],
        "backup_dir_configured": dir_notice["configured"],
        "backup_dir_moved": dir_notice["moved"],
        "backup_dir_message": dir_notice["message"],
        "overdue": bool(overdue),
        "failed_schedules": len(failed),
        "last_run_at": last_run.started_at.isoformat() if last_run else None,
        "last_status": last_run.status if last_run else "",
        "last_error": last_run.error if last_run else "",
        "last_success_at": last_success.finished_at.isoformat() if last_success and last_success.finished_at else None,
        "next_due_at": next_due.isoformat() if next_due else None,
        # عميل الحزمة المترجمة بلا Python: تلميح manage.py كان يرسله
        # لأمر لا وجود له على جهازه.
        "command": (
            "erp-backend.exe run_scheduled_backups"
            if getattr(sys, "frozen", False)
            else "python manage.py run_scheduled_backups"
        ),
        "setup_hint": (
            "فعّل مجدول النسخ على جهاز الخادم بسكربت install-backup-scheduler.ps1 "
            "(يسجّل مهمة كل ساعة) — وجود الجدول وحده لا يشغّل النسخ. "
            "في شجرة تطوير بلا حزمة: python manage.py run_scheduled_backups كل ساعة من cron."
        ),
    }


def _scheduled_backup_lock_key(schedule):
    return f"erp-v3-scheduled-backup-{schedule.pk}"


def run_scheduled_backup(schedule, *, shared_source=None):
    """تشغيل جدول نسخ واحد — عملية واحدة فقط للجدول نفسه في الوقت نفسه.

    قفل استشاري على مستوى جلسة PostgreSQL (pg_try_advisory_lock) بمفتاح
    الجدول: لو شُغّل الأمر مرتين بالتزامن (cron + Task Scheduler أو
    تشغيل يدوي أثناء المجدول) تنفّذ واحدة فقط النسخ، والثانية تُسجَّل
    SKIPPED فورًا بلا pg_dump وبلا مساس بحالة الجدول وبلا اعتبارها
    فشلًا. القفل يتحرر صراحة في النهاية، وتلقائيًا إن ماتت العملية
    أو انقطع اتصالها — فلا يبقى الجدول مقفلًا للأبد.
    """
    from .models import BackupRun

    key = _scheduled_backup_lock_key(schedule)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", [key])
        acquired = cursor.fetchone()[0]
    if not acquired:
        logger.warning("تخطي نسخة مجدولة مكررة للجدول %s — تشغيل آخر جارٍ", schedule.pk)
        return BackupRun.objects.create(
            company=schedule.company,
            schedule=schedule,
            status=BackupRun.STATUS_SKIPPED,
            attempts=0,
            error="تشغيل آخر للجدول نفسه جارٍ الآن — تم تخطي هذا التشغيل المكرر.",
            finished_at=timezone.now(),
        )
    try:
        last = BackupRun.objects.filter(schedule=schedule).order_by("-pk").first()
        if (
            last is not None
            and last.status == BackupRun.STATUS_PARTIAL
            and last.secondary_retry_at is not None
            and not last.secondary_retry_exhausted
            and timezone.now() >= last.secondary_retry_at
        ):
            # الاستحقاق هنا للنسخة الثانية وحدها: الأساسية موجودة وسليمة.
            return retry_secondary_copy(schedule, last)
        return _run_scheduled_backup_locked(schedule, shared_source=shared_source)
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(hashtext(%s))", [key])
        except Exception:
            # انقطاع الاتصال يحرر قفل الجلسة تلقائيًا في PostgreSQL.
            logger.warning("تعذّر تحرير قفل النسخة المجدولة للجدول %s صراحة", schedule.pk, exc_info=True)


def run_scheduled_backups_batch(schedules):
    """تشغيل جداول مستحقة في دفعة واحدة بنسخة مشتركة (بند 12).

    أول نسخة أساسية ناجحة في الدفعة تخدم بقية الجداول (نسخ موثّق بدل
    pg_dump جديد لكل شركة). إعادة محاولة نسخة ثانية لا تُحتسب مصدرًا
    (ملفها قديم)، وفشل الأول يجعل التالي يأخذ نسخته بنفسه.
    """
    from .models import BackupRun

    batch_start = timezone.now()
    shared_source = None
    runs = []
    for schedule in schedules:
        run = run_scheduled_backup(schedule, shared_source=shared_source)
        runs.append(run)
        if (
            shared_source is None
            and run.status in (BackupRun.STATUS_OK, BackupRun.STATUS_PARTIAL)
            and run.filename
            and run.started_at is not None
            and run.started_at >= batch_start
        ):
            candidate = safe_backup_path(run.filename)
            if candidate.is_file():
                shared_source = candidate
    return runs


def _run_scheduled_backup_locked(schedule, *, shared_source=None):
    """تشغيل جدول نسخ واحد مع إعادة محاولة عند الفشل وتسجيله في BackupRun.

    pg_dump يُعاد حتى SCHEDULED_BACKUP_MAX_ATTEMPTS مرة بفاصل قصير؛
    وإن فشلت كلها يُضبط next_retry_at بعد ساعة فيعيد الأمر المحاولة
    في نفس اليوم (لا انتظار لليوم التالي). لا يرفع الاستثناء حتى
    يكمل الأمر بقية الجداول، لكن الفشل يظهر في حالة الجدول والتنبيهات.
    """
    from .models import BackupRun

    run = BackupRun.objects.create(
        company=schedule.company,
        schedule=schedule,
        status=BackupRun.STATUS_RUNNING,
    )
    filename = backup_filename_now(prefix=SCHEDULED_BACKUP_PREFIX, company=schedule.company)
    path = safe_backup_path(filename)
    delay = getattr(settings, "BACKUP_RETRY_DELAY_SECONDS", SCHEDULED_BACKUP_RETRY_DELAY_SECONDS)
    last_error = None
    for attempt in range(1, SCHEDULED_BACKUP_MAX_ATTEMPTS + 1):
        run.attempts = attempt
        try:
            if shared_source is not None and Path(shared_source).is_file():
                # بند 12: نسخة واحدة مشتركة لجداول الدفعة نفسها — القاعدة
                # واحدة، فخمسة جداول في الساعة لا تعني خمسة pg_dump.
                # كل جدول يحتفظ بملفه الموسوم وبصمته ونسخته الثانية
                # وتقليمه؛ المشترك هو محتوى النسخة فقط (نسخ موثّق بالبصمة).
                _copy_verified(shared_source, path)
                sidecar = backup_checksum_path(shared_source)
                if sidecar.is_file():
                    _copy_verified(sidecar, backup_checksum_path(path))
            else:
                write_encrypted_backup(path)
            last_error = None
            break
        except BackupError as exc:
            last_error = exc
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
            if attempt < SCHEDULED_BACKUP_MAX_ATTEMPTS and delay:
                time.sleep(delay)
    if last_error is None:
        run.filename = filename
        run.size_bytes = path.stat().st_size
        run.status = BackupRun.STATUS_OK
        secondary = copy_to_secondary(schedule.company, path, prefix=SCHEDULED_BACKUP_PREFIX, keep=schedule.keep_n)
        if secondary["configured"]:
            run.secondary_status = "OK" if secondary["ok"] else "FAILED"
            run.secondary_error = secondary["error"]
            if not secondary["ok"]:
                # نسخة ثانية مفقودة = نسخة واحدة فقط على نفس الجهاز، فلا
                # تُعرض نجاحًا كاملًا. لكنها ليست فشل النسخة نفسها: الأساسية
                # سليمة، فالحالة «جزئية» وإعادة المحاولة تقع على النسخ
                # الخارجي وحده بلا pg_dump جديد.
                run.status = BackupRun.STATUS_PARTIAL
                run.error = f"النسخة الأساسية نجحت، لكن النسخة الثانية فشلت: {secondary['error']}"
                run.secondary_attempts = 1
                run.secondary_retry_at = timezone.now() + timedelta(minutes=BACKUP_SECONDARY_RETRY_AFTER_MINUTES)
        remote = remote_upload(schedule.company, path, prefix=SCHEDULED_BACKUP_PREFIX, keep=schedule.keep_n)
        if remote["configured"]:
            run.remote_status = "OK" if remote["ok"] else "FAILED"
            run.remote_error = remote["error"]
            # فشل الوجهة الخارجية لا يغيّر حالة النسخة المحلية: المحلية
            # سليمة ومؤكدة، والتنبيه `backup_remote_failed` يظهر مستقلًا.
            if not remote["ok"] and run.status == BackupRun.STATUS_OK:
                run.error = f"النسخة المحلية نجحت، لكن الرفع الخارجي فشل: {remote['error']}"
    else:
        run.status = BackupRun.STATUS_FAILED
        run.error = str(last_error)
    run.finished_at = timezone.now()
    run.save(
        update_fields=[
            "filename",
            "size_bytes",
            "status",
            "error",
            "attempts",
            "secondary_status",
            "secondary_error",
            "remote_status",
            "remote_error",
            "finished_at",
        ]
    )
    schedule.last_run_at = run.finished_at
    schedule.last_status = run.status
    schedule.last_error = run.error
    if run.status == BackupRun.STATUS_OK:
        schedule.last_success_at = run.finished_at
        schedule.consecutive_failures = 0
        schedule.next_retry_at = None
    elif run.status == BackupRun.STATUS_PARTIAL:
        # الأساسية نجحت: ليست فشلًا متتاليًا، لكن الثانية تُعاد وحدها
        # حتى تنجح أو تنفد المحاولات فيظهر تنبيه ظاهر.
        schedule.last_success_at = run.finished_at
        schedule.consecutive_failures = 0
        schedule.next_retry_at = run.secondary_retry_at
    else:
        schedule.consecutive_failures = (schedule.consecutive_failures or 0) + 1
        schedule.next_retry_at = run.finished_at + timedelta(minutes=SCHEDULED_BACKUP_RETRY_AFTER_MINUTES)
        logger.error(
            "فشلت النسخة المجدولة لشركة %s بعد %s محاولات: %s — إعادة بعد ساعة",
            schedule.company_id,
            run.attempts,
            run.error,
        )
    schedule.save(
        update_fields=[
            "last_run_at",
            "last_success_at",
            "last_status",
            "last_error",
            "consecutive_failures",
            "next_retry_at",
        ]
    )
    if run.status in (BackupRun.STATUS_OK, BackupRun.STATUS_PARTIAL):
        # التقليم عند نجاح الأساسية ولو فشلت الثانية: النسخة الأساسية
        # موجودة، وترك التقليم معلّقًا كان يملأ القرص بلا سبب.
        prune_scheduled_backups(keep=schedule.keep_n, company=schedule.company)
    return run


def sweep_backup_orphans(now=None):
    """كنس بقايا العمليات المقطوعة (كهرباء، قتل العملية، إعادة تشغيل).

    ثلاثة أنواع من اليتامى: تشغيل نسخة بقي RUNNING للأبد فلا أحد يعرف
    أنه فشل، ومجلد نص صريح مؤقت بقي على القرص بعد انقطاع (نسخة غير
    مشفرة على القرص — أخطر ما يمكن أن يتركه انقطاع)، ومجلدات استعادة
    محجوزة انتهت مهلتها. يُستدعى مع كل تشغيل للمجدول، فلا تحتاج يد.
    """
    from .models import BackupRun

    now = now or timezone.now()
    cutoff = now - timedelta(hours=BACKUP_ORPHAN_HOURS)
    stale = BackupRun.objects.filter(status=BackupRun.STATUS_RUNNING, started_at__lt=cutoff)
    marked = stale.update(
        status=BackupRun.STATUS_FAILED,
        error="انقطعت العملية قبل اكتمالها (توقف السيرفر أو انقطاع الكهرباء) — لم تُكتمل النسخة.",
        finished_at=now,
    )
    plain_dirs = 0
    plain_cutoff = (now - timedelta(hours=PLAIN_ORPHAN_HOURS)).timestamp()
    try:
        candidates = list(Path(backup_dir()).glob(".erp-v3-plain-*"))
    except OSError:
        candidates = []
    # مجلد فك تشفير الاستعادة في مجلد النظام لم يكن يُكنس أصلًا: قتل
    # أثناء الاستعادة يترك حزمة كاملة صريحة في temp للأبد.
    candidates += list(Path(tempfile.gettempdir()).glob("erp-v3-restore-plain-*"))
    # ملف فك التشفير المؤقت (.restore-*) في مجلد النظام: نص صريح لحزمة
    # كاملة يبقى بعد انقطاع. العملية الحية تلمس مجلدها بقلب نابض،
    # فالمهلة القصيرة لا تمس عملًا جاريًا.
    for leftover in Path(tempfile.gettempdir()).glob(".restore-*"):
        try:
            if leftover.is_file() and leftover.stat().st_mtime < plain_cutoff:
                leftover.unlink()
                plain_dirs += 1
        except OSError:
            logger.warning("تعذّر حذف ملف فك تشفير يتيم: %s", leftover)
    for work in candidates:
        try:
            if work.is_dir() and work.stat().st_mtime < plain_cutoff:
                shutil.rmtree(work, ignore_errors=True)
                plain_dirs += 1
        except OSError:
            logger.warning("تعذّر حذف مجلد نص صريح يتيم: %s", work)
    prune_stale_restore_staging(now=now.timestamp())
    # قواعد استعادة مؤقتة يتيمة: قتل أثناء الاستعادة كان يترك قاعدة
    # بحجم القاعدة كاملة للأبد. المساعد يكنس قواعد هذه القاعدة بعينها
    # بلا اتصال حي، والمسح الثاني يلتقط أسماء _restore_sys_/_restore_cN_
    # بأي أساس (قواعد من تنصيب/اسم سابق) — بشرط غياب اتصال حي أيضًا،
    # وقاعدة الرجوع (_prev_) لا تُمس هنا أبدًا.
    temp_databases = sweep_orphan_restore_databases(now=now)
    temp_dbs = temp_databases
    try:
        current = db_settings()["NAME"]
        with _maintenance_conn() as conn:
            rows = conn.execute(
                "SELECT d.datname, count(a.pid) FROM pg_database d "
                "LEFT JOIN pg_stat_activity a ON a.datname = d.datname "
                "GROUP BY d.datname"
            ).fetchall()
        for name, connections in rows:
            if connections:
                continue
            match = re.search(r"_restore_(?:sys|c\d+)_(\d{8}_\d{6})_[0-9a-f]+$", str(name))
            if not match or name == current:
                continue
            try:
                created = timezone.datetime.strptime(match.group(1), "%Y%m%d_%H%M%S").replace(
                    tzinfo=timezone.get_current_timezone()
                )
            except ValueError:
                continue
            if created < cutoff:
                _drop_database_quiet(name)
                temp_dbs += 1
    except Exception:
        logger.warning("تعذّر كنس قواعد الاستعادة المؤقتة اليتيمة", exc_info=True)
    if marked or plain_dirs or temp_dbs:
        logger.warning(
            "كُنس يتامى النسخ: %s تشغيل معلّق، %s مجلد نص صريح، %s قاعدة مؤقتة",
            marked,
            plain_dirs,
            temp_dbs,
        )
    return {"runs": marked, "plain_dirs": plain_dirs, "temp_dbs": temp_dbs, "temp_databases": temp_dbs}


def retry_secondary_copy(schedule, run=None):
    """إعادة محاولة النسخة الثانية وحدها — بلا pg_dump جديد.

    النسخة الأساسية أُخذت ونجحت، والمفقود هو النسخة الخارجية التي تنقذ
    الشركة لو مات الجهاز. إعادة التشغيل كلها كل ساعة كانت تعيد الـdump
    بلا داعٍ؛ هنا يُنسخ الملف الموجود مرة أخرى، وبعد نفاد المحاولات
    يتوقف التكرار ويظهر تنبيه ظاهر للمالك.
    """
    from .models import BackupRun

    if run is None:
        run = BackupRun.objects.filter(schedule=schedule, status=BackupRun.STATUS_PARTIAL).order_by("-pk").first()
    if run is None or not run.filename:
        return None
    path = safe_backup_path(run.filename)
    if not path.is_file():
        run.secondary_retry_exhausted = True
        run.secondary_retry_at = None
        run.error = (
            f"النسخة الأساسية «{run.filename}» لم تعد موجودة — لا يمكن إعادة نسخها إلى الوجهة الثانية. "
            "خذ نسخة جديدة من صفحة النسخ."
        )
        run.save(update_fields=["secondary_retry_exhausted", "secondary_retry_at", "error"])
        schedule.last_error = run.error
        schedule.next_retry_at = None
        schedule.save(update_fields=["last_error", "next_retry_at"])
        logger.error("تعذّرت إعادة محاولة النسخة الثانية لشركة %s: الملف مفقود", schedule.company_id)
        return run
    run.secondary_attempts = (run.secondary_attempts or 0) + 1
    secondary = copy_to_secondary(schedule.company, path, prefix=SCHEDULED_BACKUP_PREFIX, keep=schedule.keep_n)
    remote = remote_upload(schedule.company, path, prefix=SCHEDULED_BACKUP_PREFIX, keep=schedule.keep_n)
    if remote["configured"]:
        run.remote_status = "OK" if remote["ok"] else "FAILED"
        run.remote_error = remote["error"]
    if secondary["ok"]:
        run.status = BackupRun.STATUS_OK
        run.secondary_status = "OK"
        run.secondary_error = ""
        run.secondary_retry_at = None
        run.error = ""
        schedule.last_status = BackupRun.STATUS_OK
        schedule.last_success_at = timezone.now()
        schedule.last_error = ""
        schedule.next_retry_at = None
        schedule.consecutive_failures = 0
        prune_scheduled_backups(keep=schedule.keep_n, company=schedule.company)
        logger.info("نجحت إعادة محاولة النسخة الثانية لشركة %s", schedule.company_id)
    else:
        run.secondary_status = "FAILED"
        run.secondary_error = secondary["error"]
        run.error = f"النسخة الأساسية نجحت، لكن النسخة الثانية فشلت: {secondary['error']}"
        exhausted = run.secondary_attempts >= BACKUP_SECONDARY_MAX_ATTEMPTS
        run.secondary_retry_exhausted = exhausted
        run.secondary_retry_at = (
            None if exhausted else timezone.now() + timedelta(minutes=BACKUP_SECONDARY_RETRY_AFTER_MINUTES)
        )
        schedule.last_status = BackupRun.STATUS_PARTIAL
        schedule.last_error = run.error
        schedule.next_retry_at = run.secondary_retry_at
        if exhausted:
            schedule.last_error = (
                f"{run.error} — توقفت إعادة المحاولة بعد {run.secondary_attempts} محاولات: "
                "راجع الوجهة الثانية (القرص/المسار) ثم خذ نسخة جديدة."
            )
            logger.error("نفدت محاولات النسخة الثانية لشركة %s — تنبيه للمالك", schedule.company_id)
    run.save(
        update_fields=[
            "status",
            "error",
            "secondary_status",
            "secondary_error",
            "secondary_attempts",
            "secondary_retry_at",
            "secondary_retry_exhausted",
            "remote_status",
            "remote_error",
        ]
    )
    schedule.save(
        update_fields=["last_status", "last_success_at", "last_error", "next_retry_at", "consecutive_failures"]
    )
    return run


def prune_auto_backups(keep=AUTO_BACKUP_KEEP, company=None):
    _prune_dir(backup_dir(), AUTO_BACKUP_PREFIX, keep, company=company)
    # نسخ الأداة اليدوية لا تُحذف (تحذير فقط — لا حذف تلقائي): كل نسخة تلقائية أو
    # مجدولة تنجح هي فرصة لتقرير ما تجاوز نافذة الاحتفاظ بالاسم والحجم
    # والعمر — والحذف من تاب قاعدة البيانات بضغطة المالك.
    report_manual_backups()


def list_auto_backups(company=None, include_untagged=False):
    """قائمة النسخ التلقائية المحفوظة (الأحدث أولًا).

    مع `company` تُعرض ملفات تلك الشركة وحدها. الملفات القديمة التي لا
    تحمل معرّف شركة (قبل SM-04) نسخة كاملة من قاعدة كل الشركات: لا تُعرض
    لأي شركة، بل لمدير النظام وحده (include_untagged).
    """
    import datetime

    company_id = company if isinstance(company, int) else getattr(company, "pk", None)
    out = []
    for path in sorted(
        # رابط رمزي مزروع في مجلد النسخ لا يُعرض: حجمه وتاريخه وملخص
        # حزمته تُقرأ من هدفه خارج المجلد (بند حزمة ٥٢). التنزيل نفسه
        # كان يرفضه أصلًا عبر safe_backup_path.
        (p for p in backup_dir().glob(f"{AUTO_BACKUP_PREFIX}*.dump") if not p.is_symlink()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        owner = backup_file_company_id(path.name)
        if owner is None and not include_untagged:
            continue
        if company_id is not None and owner is not None and owner != company_id:
            continue
        out.append(
            {
                "filename": path.name,
                "company_id": owner,
                "size": path.stat().st_size,
                "created_at": datetime.datetime.fromtimestamp(
                    path.stat().st_mtime,
                    tz=datetime.timezone.utc,
                ).isoformat(),
                "download_url": f"/backup/auto/{path.name}/",
                # اكتمال هذه الحزمة (مرفقات/مفاتيح/ترخيص) أو ما غاب منها.
                "package": read_backup_package_info(path),
            }
        )
    return out


# ---------------------------------------------------------------------------
# التحقق من ملف نسخة
# ---------------------------------------------------------------------------


class BackupBundle:
    """حزمة نسخة مستخرجة: القاعدة والمرفقات والمفاتيح والترخيص وما غاب."""

    def __init__(self, directory, manifest):
        self.directory = Path(directory)
        self.manifest = manifest or {}

    @property
    def db_dump(self):
        return self.directory / package.DB_MEMBER

    @property
    def media_dir(self):
        return self.directory / package.MEDIA_DIR

    @property
    def keys_dir(self):
        return self.directory / package.KEYS_DIR

    @property
    def license_dir(self):
        return self.directory / package.LICENSE_DIR

    @property
    def missing(self):
        """ما غاب وقت إنشاء الحزمة (نص عربي جاهز للعرض) — لا يمنع الاستعادة."""
        return [str(item) for item in (self.manifest.get("missing") or []) if str(item).strip()]

    def summary(self):
        return package.summary(self.manifest)


class BackupPayload(tuple):
    """نتيجة فتح نسخة: (مسار قاعدة البيانات, كان_مشفّرًا) + الحزمة إن وُجدت.

    tuple من عنصرين عن قصد: كل استدعاء قديم ``(plain, encrypted)`` يعمل
    كما هو، ومن يريد المرفقات يقرأ السمة ``bundle``.
    """

    def __new__(cls, db_dump, was_encrypted, bundle=None):
        self = super().__new__(cls, (db_dump, was_encrypted))
        self.bundle = bundle
        return self

    @property
    def db_dump(self):
        return self[0]

    @property
    def was_encrypted(self):
        return self[1]


def _looks_like_dump(path):
    """هل أول بايتات الملف بصمة pg_dump المخصصة؟ (صيغة ما قبل الحزم)"""
    try:
        with open(path, "rb") as handle:
            return handle.read(len(BACKUP_MAGIC)) == BACKUP_MAGIC
    except OSError:
        return False


@contextmanager
def _heartbeat_dir(path):
    """يلمس mtime مجلد عمل مؤقت كل دقيقة ما دامت العملية حية.

    كنس اليتامى يمشي على mtime: مجلد نص صريح لعملية طويلة (>مهلة
    الكنس) كان قابلًا للحذف من مجدول ساعي منتصف عمله، ومجلد مهجور
    فعلًا يتوقف قلبه فيُكنس بعد المهلة القصيرة.
    """
    stop = threading.Event()

    def beat():
        while not stop.wait(60):
            try:
                os.utime(path)
            except OSError:
                pass

    thread = threading.Thread(target=beat, daemon=True, name="backup-heartbeat")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)


@contextmanager
def plain_backup(path, *, include_media=True):
    """يفتح نسخة جاهزة للاستعادة: (مسار قاعدة البيانات, كان_مشفّرًا) + الحزمة.

    الملف المشفر يُفك إلى مجلد مؤقت خاص (0700) بعد التحقق من سلامته كله
    ومطابقة المفتاح — أي خلل يرفع BackupError قبل أن يُستخدم أي بايت —
    ويُحذف المجلد عند الخروج.

    النص المفكوك إما pg_dump مباشرة (نسخة قديمة) أو حزمة كاملة (tar فيه
    بيان + قاعدة + مرفقات + مفاتيح + ترخيص). الحزمة تُفحص وتُستخرج قبل
    أي استعادة: حزمة مقطوعة أو عضو مفقود تُرفض هنا، لا بعد مسح القاعدة.
    ``include_media=False`` للتحقق السريع وحده (بلا كتابة مرفقات).

    الملف القديم غير المشفر يمر كما هو إن سمحت الإعدادات
    (BACKUP_ALLOW_UNENCRYPTED_RESTORE).
    """
    p = Path(path)
    if crypto.is_encrypted_file(p):
        work = Path(tempfile.mkdtemp(prefix="erp-v3-restore-plain-"))
        heartbeat = _heartbeat_dir(work)
        heartbeat.__enter__()
        try:
            payload = work / "payload.bin"
            # مساحة كافية للفك قبل أي كتابة: الحزمة تُفك كاملة في مجلد
            # مؤقت، وقرص ممتلئ في منتصف الفك كان يترك ملفًا مقطوعًا ورسالة
            # غامضة. النص المفكوك لا يقل عن حجم الملف المشفر.
            try:
                needed = p.stat().st_size + 16 * 1024 * 1024
            except OSError as exc:
                raise BackupError(f"تعذّرت قراءة ملف النسخة: {exc}")
            free = shutil.disk_usage(work).free
            if free < needed:
                raise BackupError(
                    f"مساحة غير كافية لفك النسخة: تحتاج {needed // (1024 * 1024)} م.ب حرة في {work}، "
                    f"والمتاح {free // (1024 * 1024)} م.ب."
                )
            try:
                crypto.decrypt_file(p, payload)
            except crypto.BackupCryptoError as exc:
                raise BackupError(str(exc))
            if _looks_like_dump(payload):
                # صيغة ما قبل الحزم: النص المفكوك هو pg_dump نفسه.
                yield BackupPayload(payload, True, None)
            else:
                try:
                    manifest, problems = package.inspect(payload, verify_media=False)
                except package.PackageError as exc:
                    raise BackupError(str(exc))
                if problems:
                    raise BackupError("حزمة النسخة غير مكتملة أو تالفة — رُفضت قبل أي استعادة: " + " | ".join(problems))
                bundle_dir = work / "package"
                # مساحة كافية لفك الحزمة قبل الكتابة: قرص ممتلئ في منتصف
                # الاستخراج كان سيترك نصف حزمة ورسالة غامضة بدل سبب واضح.
                needed = package.payload_bytes(manifest) + 16 * 1024 * 1024
                free = shutil.disk_usage(work).free
                if free < needed:
                    raise BackupError(
                        f"مساحة غير كافية لفك حزمة النسخة: تحتاج {needed // (1024 * 1024)} م.ب "
                        f"حرة في {work}، والمتاح {free // (1024 * 1024)} م.ب."
                    )
                try:
                    package.extract(payload, bundle_dir, include_media=include_media)
                except package.PackageError as exc:
                    raise BackupError(str(exc))
                yield BackupPayload(bundle_dir / package.DB_MEMBER, True, BackupBundle(bundle_dir, manifest))
        finally:
            heartbeat.__exit__(None, None, None)
            shutil.rmtree(work, ignore_errors=True)
        return
    if not getattr(settings, "BACKUP_ALLOW_UNENCRYPTED_RESTORE", False):
        try:
            with open(p, "rb") as f:
                looks_like_dump = f.read(len(BACKUP_MAGIC)) == BACKUP_MAGIC
        except OSError:
            looks_like_dump = False
        if looks_like_dump:
            raise BackupError(
                "هذه نسخة قديمة غير مشفرة، والسياسة الحالية ترفض استعادتها. "
                "لو دي نسخة قديمة عندك، فعّل BACKUP_ALLOW_UNENCRYPTED_RESTORE على السيرفر "
                "ثم أعد المحاولة — أو استخدم نسخة مشفرة أحدث."
            )
    yield BackupPayload(p, False, None)


def validate_backup(path, *, allow_plaintext=False):
    """التحقق أن الملف نسخة pg_dump مخصصة من قاعدة هذا البرنامج.

    الملف المشفر يُفك ويُتحقق من سلامته أولًا ثم يُفحص نصه الصريح.
    ``allow_plaintext`` للنص المفكوك من نسخة مشفرة: السياسة تخص الملف
    المسلَّم للمستخدم، لا الناتج الداخلي لفك التشفير.
    تعيد (True, "") أو (False، سبب الرفض بالعربية).
    """
    p = Path(path)
    if p.exists() and crypto.is_encrypted_file(p):
        try:
            # بلا مرفقات: التحقق يحتاج قاعدة البيانات وحدها، لا استخراج
            # غيغابايتات من المرفقات في كل مرة يُفحص فيها ملف.
            with plain_backup(p, include_media=False) as (plain, _):
                return validate_backup(plain, allow_plaintext=True)
        except BackupError as exc:
            return False, str(exc)
    if not p.exists():
        return False, "ملف النسخة غير موجود."
    # التحقق والاستعادة كانا يختلفان: validate_backup يقبل نسخة غير مشفرة
    # ثم ترفضها الاستعادة في plain_backup بعد استهلاك رمز الاستعادة وحذف
    # الملف المحجوز. نرفضها هنا بنفس سبب الرفض وبلا استهلاك شيء.
    if not allow_plaintext and not getattr(settings, "BACKUP_ALLOW_UNENCRYPTED_RESTORE", False):
        try:
            with open(p, "rb") as f:
                looks_like_dump = f.read(len(BACKUP_MAGIC)) == BACKUP_MAGIC
        except OSError:
            looks_like_dump = False
        if looks_like_dump:
            return False, (
                "هذه نسخة قديمة غير مشفرة، والسياسة الحالية ترفض استعادتها. "
                "لو دي نسخة قديمة عندك، فعّل BACKUP_ALLOW_UNENCRYPTED_RESTORE على السيرفر "
                "ثم أعد المحاولة — أو استخدم نسخة مشفرة أحدث."
            )
    if p.stat().st_size == 0:
        return False, "ملف النسخة فارغ."
    try:
        with open(p, "rb") as f:
            if f.read(len(BACKUP_MAGIC)) != BACKUP_MAGIC:
                return False, (
                    "الملف ليس نسخة احتياطية بصيغة pg_dump المخصصة — "
                    "تأكد أن الملف منزَّل من «النسخ الاحتياطي» في هذا البرنامج."
                )
    except OSError:
        return False, "تعذّرت قراءة ملف النسخة."
    try:
        result = _run_pg([_pg_tool("pg_restore"), "-w", "-l", str(p)], timeout=300, what="قراءة محتويات النسخة")
    except BackupError as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, "تعذّرت قراءة محتويات النسخة — الملف تالف أو غير مكتمل."
    toc = result.stdout or ""
    missing = [table for table in REQUIRED_TOC_TABLES if f"TABLE DATA public {table} " not in toc]
    if missing:
        return False, (
            f"الملف نسخة pg_dump صحيحة لكنها ليست من قاعدة بيانات هذا البرنامج (جداول مفقودة: {', '.join(missing)})."
        )
    return True, ""


# ---------------------------------------------------------------------------
# الاستعادة — قاعدة مؤقتة + تحقق + تبديل
# ---------------------------------------------------------------------------


def _maintenance_conn(dbname="postgres"):
    """اتصال psycopg بقاعدة صيانة (ليس قاعدة البرنامج)."""
    s = db_settings()
    return psycopg.connect(
        dbname=dbname,
        user=s["USER"],
        password=s["PASSWORD"],
        host=s["HOST"],
        port=int(s["PORT"]),
        autocommit=True,
    )


# ---------------------------------------------------------------------------
# قفل الاستعادة العام وأسماء القواعد الفريدة
# ---------------------------------------------------------------------------


def _lock_key(base):
    """مفتاح القفل مربوط بقاعدة البرنامج لا بالسيرفر كله.

    الأقفال الاستشارية تُؤخذ على قاعدة «الصيانة» (postgres) المشتركة بين كل
    قواعد السيرفر، فنسختان على قاعدتين مختلفتين كانتا تتمانعان بلا سبب —
    وكذلك عاملان متوازيان في الاختبارات، لكل منهما قاعدة اختبار، كان أحدهما
    يسقط عشوائيًا برسالة «عملية صيانة أخرى جارية». إضافة اسم قاعدة البرنامج
    تُبقي القفل واحدًا لكل قاعدة (وهو المقصود) وتفصل القواعد المختلفة.
    """
    return f"{base}:{db_settings().get('NAME', '')}"


# مفتاح واحد ثابت لكل عمليات الاستعادة: استعادتان لا تتزامنان أبدًا،
# حتى لو جاءتا من جلستين مختلفتين أو من عملية أخرى على نفس السيرفر.
RESTORE_SYSTEM_LOCK_KEY = "erp-v3-restore-system-wide"
RESTORE_BUSY_MESSAGE = (
    "استعادة أخرى جارية الآن على قاعدة البيانات هذه — انتظر انتهاءها ثم أعد المحاولة. "
    "لم يُمسّ شيء في قاعدة البيانات الحالية."
)
# قفل صيانة عام ثانٍ: نسخة كاملة (مشتركة) لا تتزامن مع استعادة أو تصفير
# (حصرية). مفتاح مستقل عن مفتاح الاستعادة كي تبقى رسالة «استعادة أخرى
# جارية» دقيقة لاستعادتين متزامنتين، ويظهر للنسخ/التصفير سببها الصحيح.
MAINTENANCE_LOCK_KEY = "erp-v3-maintenance-system-wide"


def maintenance_lock_key():
    """مفتاح قفل الصيانة لهذه القاعدة — يستخدمه وسيط بوابة الكتابة أيضًا.

    المفتاح مربوط باسم قاعدة البرنامج (`_lock_key`)، فأي مستخدم للقفل لازم
    يبني المفتاح بنفس الطريقة، وإلا أخذ قفلًا آخر لا يتعارض مع قفل الصيانة.
    """
    return _lock_key(MAINTENANCE_LOCK_KEY)


MAINTENANCE_BUSY_MESSAGE = (
    "عملية صيانة أخرى جارية الآن (نسخة كاملة أو استعادة أو تصفير) — انتظر انتهاءها ثم أعد المحاولة. لم يُمسّ شيء."
)
# حد PostgreSQL لطول اسم القاعدة (63 بايت).
DB_NAME_MAX_BYTES = 63
# عدد قواعد الرجوع المحفوظة بعد نجاح الاستعادة (بند ٥٦): قاعدتان لا
# واحدة — استعادتان متتاليتان كانتا تمحوان قاعدة رجوع الأولى، فلو ظهر
# عطب النسخة الأولى بعد الثانية ضاع الرجوع لما قبلها. الثمن قرص قاعدة
# إضافية واحدة على السيرفر، وهو مقصود ومعلن في دليل النسخ.
PREV_DATABASE_KEEP = 2


@contextmanager
def _restore_only_lock():
    """قفل الاستعادة الأصلي: استعادتان متزامنتان لا تتصادمان أبدًا."""
    conn = _maintenance_conn()
    try:
        acquired = conn.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s))", (_lock_key(RESTORE_SYSTEM_LOCK_KEY),)
        ).fetchone()[0]
        if not acquired:
            logger.warning("رُفضت استعادة ثانية — استعادة أخرى جارية الآن")
            raise BackupError(RESTORE_BUSY_MESSAGE)
        try:
            yield
        finally:
            try:
                conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (_lock_key(RESTORE_SYSTEM_LOCK_KEY),))
            except Exception:
                # إغلاق الاتصال يحرر قفل الجلسة تلقائيًا في PostgreSQL.
                logger.warning("تعذّر تحرير قفل الاستعادة صراحة", exc_info=True)
    finally:
        # الإغلاق الصريح لا يعتمد على جامع القمامة: اتصال يبقى حيًّا
        # يحتفظ بقفل جلسته ويقفل كل عملية صيانة تالية بلا سبب.
        conn.close()


@contextmanager
def maintenance_lock(*, shared=False):
    """قفل صيانة عام: نسخة كاملة لا تتزامن مع استعادة أو تصفير.

    النسخ تأخذ القفل مشتركًا (نسختان متزامنتان لا تتمانعان)، والاستعادة
    والتصفير يأخذانه حصريًا: لا تُكتب نسخة ولا يُمسح شيء بينما تُبدّل
    القاعدة، ولا يُبدّل شيء بينما تُقرأ القاعدة لنسخة. كان القفل للاستعادة
    وحدها، فكتابة أو نسخ أو تصفير تتزامن مع التبديل وتقرأ قاعدة في منتصف
    إعادة تسميتها.
    """
    acquire_sql = (
        "SELECT pg_try_advisory_lock_shared(hashtext(%s))" if shared else "SELECT pg_try_advisory_lock(hashtext(%s))"
    )
    release_sql = (
        "SELECT pg_advisory_unlock_shared(hashtext(%s))" if shared else "SELECT pg_advisory_unlock(hashtext(%s))"
    )
    conn = _maintenance_conn()
    try:
        acquired = conn.execute(acquire_sql, (_lock_key(MAINTENANCE_LOCK_KEY),)).fetchone()[0]
        if not acquired:
            logger.warning("رُفضت عملية صيانة (%s) — عملية أخرى جارية", "مشتركة" if shared else "حصرية")
            raise BackupError(MAINTENANCE_BUSY_MESSAGE)
        try:
            yield
        finally:
            try:
                conn.execute(release_sql, (_lock_key(MAINTENANCE_LOCK_KEY),))
            except Exception:
                logger.warning("تعذّر تحرير قفل الصيانة صراحة", exc_info=True)
    finally:
        conn.close()


@contextmanager
def restore_system_lock():
    """قفل عام يمنع استعادتين متزامنتين على مستوى القاعدة كلها.

    قفل استشاري (pg_try_advisory_lock) على اتصال صيانة مستقل، لا على
    اتصال Django: مسار التبديل يغلق اتصال Django عمدًا قبل إعادة
    التسمية، وقفل الجلسة يُحرَّر مع إغلاق جلسته — فلو حُمل القفل على
    اتصال Django لانفكّ في أخطر لحظة (بين بناء القاعدة المؤقتة
    والتبديل). الاتصال المستقل يبقى مفتوحًا طوال العملية، ويُحرَّر القفل
    صراحة في النهاية، أو تلقائيًا لو ماتت العملية أو انقطع اتصالها — فلا
    يبقى الاستعادة مقفولة للأبد.

    وفوقه قفل الصيانة العام (حصري): لا نسخة ولا تصفير بينما تُبدّل القاعدة.
    """
    with _restore_only_lock():
        with maintenance_lock():
            yield


def _restore_db_name(target, kind, *, company_id=None):
    """اسم فريد لقاعدة الاستعادة أو الرجوع: معرّف الشركة + جزء عشوائي.

    الاسم كان يُبنى من التوقيت بدقة الثانية (target_restore_TIMESTAMP)،
    فطلبان في الثانية نفسها يبنيان الاسم نفسه: يتصادمان على قاعدة
    الاستعادة المؤقتة أو على اسم قاعدة الرجوع، وقد يمحو أحدهما قاعدة
    الآخر. الجزء العشوائي (64 بت) يجعل التصادم غير واقعي، ومعرّف الشركة
    يبيّن مصدر الاستعادة في قائمة قواعد السيرفر.
    """
    tag = f"c{company_id}" if company_id is not None else "sys"
    stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
    suffix = f"{kind}_{tag}_{stamp}_{secrets.token_hex(4)}"
    base = target[: max(1, DB_NAME_MAX_BYTES - len(suffix) - 1)]
    return f"{base}_{suffix}"


_RESTORE_DB_NAME_RE = re.compile(
    r"^(?P<base>.+)_(?P<kind>restore|prev)_(?P<tag>c\d+|sys)_(?P<stamp>\d{8}_\d{6})_[0-9a-f]{8}$"
)


def _restore_db_stamp(name):
    """طابع إنشاء قاعدة مؤقتة/رجوع من اسمها، أو "" لاسم قديم بلا طابع."""
    match = _RESTORE_DB_NAME_RE.match(str(name or ""))
    return match.group("stamp") if match else ""


def _is_own_restore_db(name, target, kind):
    """هل الاسم قاعدة مؤقتة/رجوع لهذه القاعدة بعينها؟

    الأساس قد يُقتطع عند حد ٦٣ بايت فيصير بادئة من اسم القاعدة لا
    الاسم كله، فالمطابقة بالبادئة الكاملة `target_prev_` كانت تفقد
    قواعد رجوع القواعد طويلة الاسم أصلًا (بند ٣٣).
    """
    match = _RESTORE_DB_NAME_RE.match(str(name or ""))
    if match:
        base = match.group("base")
        # أساس مقتطع يعني الاسم الكلي عند حد ٦٣ بايت بالضبط (التسمية
        # تقصّ الأساس ليملأ الحد): اسم أقصر بأساس هو بادئة من اسمنا
        # قاعدةُ تنصيب آخر اسمه تلك البادئة، لا قاعدتنا — حذفها خطأ.
        truncated = len(str(name).encode()) >= DB_NAME_MAX_BYTES and len(base) >= 29
        return match.group("kind") == kind and target.startswith(base) and (base == target or truncated)
    return str(name or "").startswith(f"{target}_{kind}_")


def _previous_databases(target):
    """أسماء قواعد الرجوع المتبقية للقاعدة `target` (مرتبة من الأقدم للأحدث).

    الترتيب بالطابع الزمني المدمج في الاسم لا معجميًا: الاسم المقتطع
    عند ٦٣ بايت أو اختلاف وسم الشركة كان يخرج بالأحدث عن آخر القائمة
    فيحذف التقليم شبكة الأمان الأخيرة ويُبقي الأقدم (بند ٣٣).
    """
    with _maintenance_conn() as conn:
        rows = conn.execute("SELECT datname FROM pg_database").fetchall()
    names = [str(row[0]) for row in rows if _is_own_restore_db(str(row[0]), target, "prev")]
    return sorted(names, key=lambda name: (_restore_db_stamp(name), name))


def list_previous_databases():
    """قواعد الرجوع الحالية بأحجامها — لإدارتها من الشاشة لا يدويًا."""
    target = db_settings()["NAME"]
    names = _previous_databases(target)
    if not names:
        return []
    with _maintenance_conn() as conn:
        rows = conn.execute(
            "SELECT datname, pg_database_size(datname) FROM pg_database WHERE datname = ANY(%s)",
            (names,),
        ).fetchall()
    sizes = {str(row[0]): int(row[1] or 0) for row in rows}
    out = []
    for name in names:
        stamp = _restore_db_stamp(name)
        created_at = None
        if stamp:
            try:
                created_at = (
                    timezone.datetime.strptime(stamp, "%Y%m%d_%H%M%S")
                    .replace(tzinfo=timezone.get_current_timezone())
                    .isoformat()
                )
            except ValueError:
                created_at = None
        out.append({"name": name, "size_bytes": sizes.get(name, 0), "created_at": created_at})
    return out


def delete_previous_database(name):
    """حذف قاعدة رجوع بعينها — الاسم يجب أن يكون من قائمة هذه القاعدة."""
    target = db_settings()["NAME"]
    if name not in _previous_databases(target):
        raise BackupError("قاعدة الرجوع المطلوبة غير موجودة أو لا تخص قاعدة البيانات الحالية.")
    _drop_database_quiet(name)
    if name in _previous_databases(target):
        raise BackupError("تعذّر حذف قاعدة الرجوع — راجع سجل السيرفر.")
    return name


def sweep_orphan_restore_databases(now=None):
    """كنس قواعد الاستعادة المؤقتة اليتيمة (بند ٣٢).

    قتل العملية أثناء الاستعادة كان يترك قاعدة مؤقتة بحجم القاعدة
    كلها إلى الأبد: الكنس كان للملفات والتشغيلات فقط. تُحذف المؤقتة
    الأقدم من نافذة الأمان (طابعها في اسمها) وبشرط ألا اتصال حيًّا
    عليها — استعادة جارية فعلًا لا تُمسّ مهما طالت.
    """
    from datetime import datetime

    now = now or timezone.now()
    cutoff = now - timedelta(hours=BACKUP_ORPHAN_HOURS)
    target = db_settings()["NAME"]
    try:
        with _maintenance_conn() as conn:
            rows = conn.execute(
                "SELECT d.datname, count(a.pid) FROM pg_database d "
                "LEFT JOIN pg_stat_activity a ON a.datname = d.datname "
                "GROUP BY d.datname"
            ).fetchall()
    except Exception:
        logger.warning("تعذّر فحص قواعد الاستعادة المؤقتة اليتيمة", exc_info=True)
        return 0
    dropped = 0
    for name, connections in rows:
        name = str(name)
        if connections or not _is_own_restore_db(name, target, "restore"):
            continue
        stamp = _restore_db_stamp(name)
        if not stamp:
            continue
        try:
            created = datetime.strptime(stamp, "%Y%m%d_%H%M%S").replace(tzinfo=timezone.get_current_timezone())
        except ValueError:
            continue
        if created >= cutoff:
            continue
        _drop_database_quiet(name)
        dropped += 1
    if dropped:
        logger.warning("كُنس %s قاعدة استعادة مؤقتة يتيمة", dropped)
    return dropped


def _prune_previous_databases(target, keep=PREV_DATABASE_KEEP, *, protect=None):
    """تنظيف قواعد الرجوع: يُحتفظ بأحدث `keep` قاعدة وحدها.

    كل استعادة كانت تسيب قاعدة `*_prev_*` جديدة إلى الأبد، فتتراكم على
    قرص السيرفر بلا حد. يُحذف الأقدم ويُحتفظ بالأحدث (شبكة الأمان الأخيرة)
    وقاعدة `protect` (قاعدة الرجوع التي أنشأتها الاستعادة الحالية) لا تُمسّ.
    """
    keep = max(1, int(keep or 0))
    existing = _previous_databases(target)
    survivors = set(existing[-keep:])
    if protect:
        survivors.add(protect)
    dropped = []
    for name in existing:
        if name in survivors:
            continue
        _drop_database_quiet(name)
        dropped.append(name)
    if dropped:
        logger.info("حُذفت %s قاعدة رجوع قديمة", len(dropped))
    return dropped


def report_previous_databases(target, *, protect=None):
    """أسماء قواعد الرجوع القديمة بلا حذف أي منها.

    يحل محل الحذف التلقائي في مسار الاستعادة داخل البرنامج: القاعدة
    الأخيرة تُترك دائمًا (شبكة الأمان)، والأقدم تُذكر بأسمائها ليقرر
    المالك. لا يرفع استثناءً على فشل القراءة.
    """
    try:
        existing = _previous_databases(target)
    except Exception:  # noqa: BLE001 — تقرير لا عملية
        logger.warning("تعذّرت قراءة قواعد الرجوع القديمة", exc_info=True)
        return []
    # ما يُذكر — وما يمكن أن يحذفه المالك بعدها — هو قواعد الرجوع التابعة
    # لهذه القاعدة وحدها. **أي قاعدة خارج بادئة الهدف لا تُذكر ولا تُحذف
    # مهما كان السبب**: قاعدة تنصيب آخر على نفس السيرفر ليست شبكة أمان
    # لنا، وحذفها بالخطأ لا رجعة فيه.
    # الفلترة بـ`_is_own_restore_db` لا ببادئة نصية `target_`: اسم القاعدة
    # يُقتطع عند ٦٣ بايت (‏`_restore_db_name`)، فقاعدة رجوع لقاعدة طويلة
    # الاسم أساسها بادئة من اسم الهدف لا الاسم كله — وبادئة نصية كانت
    # تُسقطها من التقرير بصمت (نفس السبب الموثّق في `_is_own_restore_db`).
    # الحماية من `protect` فوقها: قاعدة الرجوع التي أنشأتها الاستعادة
    # الحالية لا تُذكر أيضًا.
    return [name for name in existing if name != protect and _is_own_restore_db(name, target, "prev")]


def _terminate_backends(conn, dbname):
    conn.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
        (dbname,),
    )


def _drop_database_quiet(name):
    try:
        with _maintenance_conn() as conn:
            _terminate_backends(conn, name)
            conn.execute('DROP DATABASE IF EXISTS "%s"' % name.replace('"', '""'))
    except Exception:
        logger.warning("تعذّر حذف قاعدة مؤقتة: %s", name, exc_info=True)


def _create_database(name):
    with _maintenance_conn() as conn:
        conn.execute('CREATE DATABASE "%s"' % name.replace('"', '""'))


def verify_database(dbname):
    """التحقق أن قاعدة تحتوي مخطط ERP-v3 وبيانات ترحيلات."""
    s = db_settings()
    with psycopg.connect(
        dbname=dbname,
        user=s["USER"],
        password=s["PASSWORD"],
        host=s["HOST"],
        port=int(s["PORT"]),
        autocommit=True,
    ) as conn:
        found = conn.execute(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name IN "
            "('core_company', 'audit_auditlog', 'modules_module')"
        ).fetchone()[0]
        if found != len(REQUIRED_TOC_TABLES):
            raise BackupError("قاعدة الاستعادة المؤقتة لا تحتوي جداول البرنامج.")
        applied = conn.execute("SELECT count(*) FROM django_migrations").fetchone()[0]
        if applied == 0:
            raise BackupError("قاعدة الاستعادة المؤقتة بلا ترحيلات مطبَّقة.")


def restore_to_database(path, target_db):
    """استعادة ملف نسخة (بعد التحقق منه) في قاعدة جديدة فارغة.

    تُستخدم للتبديل وللاختبارات. عند أي فشل تُحذف القاعدة المؤقتة.
    """
    with plain_backup(path, include_media=False) as (plain, was_encrypted):
        _restore_plain_to_database(plain, target_db, allow_plaintext=was_encrypted)


def applied_migrations(db_name):
    """أسماء الترحيلات المطبَّقة داخل قاعدة بعينها: {(app, name)}."""
    s = db_settings()
    with psycopg.connect(
        dbname=db_name,
        user=s["USER"],
        password=s["PASSWORD"],
        host=s["HOST"],
        port=int(s["PORT"]),
        autocommit=True,
    ) as conn:
        exists = conn.execute("SELECT to_regclass('public.django_migrations') IS NOT NULL").fetchone()[0]
        if not exists:
            return set()
        rows = conn.execute("SELECT app, name FROM django_migrations").fetchall()
    return {(row[0], row[1]) for row in rows}


def migration_gap(db_name):
    """(مفقودة, مجهولة) بين ترحيلات النسخة المستعادة وما يعرفه هذا الإصدار.

    مفقودة: ترحيلات في الكود غير مطبَّقة في القاعدة (نسخة أقدم).
    مجهولة: ترحيلات في القاعدة لا يعرفها الكود (نسخة من إصدار أحدث).
    """
    from django.db.migrations.loader import MigrationLoader

    known = set(MigrationLoader(None, ignore_no_migrations=True).disk_migrations.keys())
    applied = applied_migrations(db_name)
    return sorted(known - applied), sorted(applied - known)


def migrate_database(db_name):
    """تشغيل الترحيلات على قاعدة محددة (القاعدة المؤقتة للاستعادة)."""
    from django.core.management import call_command
    from django.db import connections

    alias = "restore_target"
    config = dict(connections.databases["default"])
    config["NAME"] = db_name
    config["ATOMIC_REQUESTS"] = False
    connections.databases[alias] = config
    try:
        call_command("migrate", database=alias, interactive=False, verbosity=0)
    except Exception as exc:
        raise BackupError(f"تعذّر إكمال ترحيلات النسخة المستعادة: {exc}") from exc
    finally:
        try:
            connections[alias].close()
        finally:
            connections.databases.pop(alias, None)


def ensure_schema_current(db_name):
    """مخطط القاعدة المستعادة يطابق الكود: ترحيلات ناقصة تُكمَل، وأحدث تُرفض.

    استعادة نسخة أقدم كانت تبدّل القاعدة كما هي، فيقوم البرنامج على مخطط
    قديم بلا أعمدة/جداول أضافتها الترحيلات اللاحقة. الإكمال يحدث في
    القاعدة المؤقتة قبل التبديل، فأي فشل لا يمسّ قاعدة العمل.
    """
    missing, unknown = migration_gap(db_name)
    if unknown:
        names = ", ".join(f"{app}.{name}" for app, name in unknown[:5])
        raise BackupError(
            "النسخة المستعادة من إصدار أحدث من هذا البرنامج — فيها ترحيلات لا يعرفها "
            f"الكود الحالي ({names}). حدّث البرنامج أولًا ثم أعد الاستعادة."
        )
    if missing:
        migrate_database(db_name)


def _restore_plain_to_database(path, target_db, *, allow_plaintext=False):
    assert_pg_versions_compatible("pg_restore")
    ok, reason = validate_backup(path, allow_plaintext=allow_plaintext)
    if not ok:
        raise BackupError(reason)
    _drop_database_quiet(target_db)
    _create_database(target_db)
    try:
        s = db_settings()
        result = _run_pg(
            [
                _pg_tool("pg_restore"),
                "-w",
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "--single-transaction",
                "-h",
                s["HOST"],
                "-p",
                s["PORT"],
                "-U",
                s["USER"],
                "-d",
                target_db,
                str(path),
            ],
            timeout=3600,
            what="الاستعادة في القاعدة المؤقتة",
        )
        if result.returncode != 0:
            raise BackupError(_pg_failure(result.stderr, what="فشلت الاستعادة في القاعدة المؤقتة"))
        verify_database(target_db)
        # نسخة قديمة تحمل مخطط إصدار سابق: تُكمل ترحيلاتها في القاعدة
        # المؤقتة قبل التبديل، ونسخة من إصدار أحدث تُرفض صراحة. كان
        # التبديل يتم بلا هذه الخطوة فيقوم البرنامج على جداول ناقصة.
        ensure_schema_current(target_db)
    except Exception:
        _drop_database_quiet(target_db)
        raise


def perform_restore(path, *, actor):
    """استعادة كاملة: تحقق → قاعدة مؤقتة → تحقق → تبديل مع نسخة أمان.

    تعيد {"database", "previous_database", "restored_from"}. القاعدة
    القديمة تبقى باسم *_prev_* ولا تُحذف تلقائيًا — يحذفها المدير يدويًا
    بعد التأكد من سلامة الاستعادة. تضيف أيضًا "encrypted" و
    "legacy_unencrypted" (نسخة قديمة قُبلت بلا تشفير) لتنبيه المستخدم.

    actor: من طلب الاستعادة. إلزامي عن قصد: الاستعادة تبدّل قاعدة البيانات
    كلها (كل الشركات) فلا تُترك لدور مقيّد بفرع.

    الملف المشفر يُفك ويُتحقق من سلامته ومطابقته للمفتاح أولًا؛ أي
    رفض يحدث قبل تحرير اتصال Django وقبل أي قاعدة مؤقتة أو تبديل.

    العملية كلها تحت قفل عام واحد (restore_system_lock): استعادة ثانية
    تصل أثناءها تُرفض برسالة صريحة ولا تلمس شيئًا.
    """
    assert_system_backup_admin(actor, getattr(actor, "company", None), action=ACTION_RESTORE)
    company_id = getattr(actor, "company_id", None)
    # نسخة أخذها البرنامج ومعها بصمتها المسجّلة: تُطابق قبل أي فك أو
    # استعادة. ملف تغيّر بعد كتابته (تلف جزئي أو تعديل) يُرفض هنا بدل
    # أن يمر فحص الفهرس ويُكتشف وقت الكارثة. النسخ المرفوعة من خارج
    # السيرفر بلا بصمة مرافقة، فتبقى على فحص المحتوى.
    result = None
    payload = None
    was_encrypted = False
    try:
        with restore_system_lock():
            # داخل القفل: استعادتان متزامنتان لا تفحصان ملفًا واحدًا ثم
            # تبدّلان على أساسه.
            assert_backup_checksum(path)
            with plain_backup(path) as payload:
                plain, was_encrypted = payload
                # allow_plaintext: الملف المفكوك هنا نص صريح داخلي، والسياسة
                # تخص الملف المسلَّم للمستخدم لا ناتج فك التشفير. بلا هذا
                # العلم كانت الاستعادة من داخل البرنامج ترفض نسختها المشفرة
                # نفسها على أنها «نسخة قديمة غير مشفرة» — فلا تعمل أبدًا
                # بالإعداد الافتراضي.
                result = _perform_restore_plain(
                    plain,
                    Path(path).name,
                    company_id=company_id,
                    allow_plaintext=was_encrypted,
                    bundle=getattr(payload, "bundle", None),
                )
    except Exception as exc:
        if result is not None and not getattr(exc, "swapped", False):
            # كسر جديد ٣: التبديل تم، والفشل في خروج سياق فك التشفير/
            # القفل بعده. بلا الوسم كان confirm_restore يُفرج عن الرمز
            # كأن شيئًا لم يحدث، فتُعاد الاستعادة وتمحو قاعدة الرجوع.
            raise BackupError(
                f"قاعدة البيانات استُعيدت وبُدّلت فعلًا، ثم فشلت خطوة لاحقة: {exc}. "
                "لا تعيد الاستعادة بالرمز نفسه؛ راجع التحذير وقاعدة الرجوع.",
                swapped=True,
                previous_database=result.get("previous_database", ""),
                database=result.get("database", ""),
            ) from exc
        raise
    result["encrypted"] = was_encrypted
    result["legacy_unencrypted"] = not was_encrypted
    bundle = getattr(payload, "bundle", None)
    # فحص مفتاح الحقول يحدث بعد التبديل: فشله لا يُفشل استعادة تمت
    # (كسر جديد ٣) — يُبلَّغ تحذيرًا في النتيجة.
    try:
        result["field_key"] = check_package_field_key(bundle) if bundle is not None else None
    except Exception as exc:  # noqa: BLE001 — الاستعادة تمت بالفعل
        logger.warning("تعذّر فحص مفتاح حقول الحزمة بعد الاستعادة", exc_info=True)
        result["field_key"] = None
        result.setdefault("warnings", []).append(
            f"تعذّر فحص مفتاح حقول الحزمة بعد الاستعادة: {exc} — تحقق منه يدويًا قبل الاعتماد على الحقول المشفرة."
        )
    return result


def restore_bundle_media(bundle, *, target=None):
    """نسخ مرفقات الحزمة إلى MEDIA_ROOT — بعد نجاح تبديل القاعدة وحده.

    لا يحذف شيئًا من المرفقات الموجودة، وما ليس في الحزمة يبقى كما هو.
    لكنه لا يكتب فوق مرفق قائم إلا بعد أن يثبت أن ملف الحزمة سليم:
    التحقق من الطول والبصمة **قبل** النسخ، ثم نسخ إلى ملف مؤقت وتبديل
    ذري (os.replace). النسخ أولًا ثم المقارنة كان يترك المرفق الصحيح
    مدوسًا بملف تالف لو كان في الحزمة خلل.

    ملف مذكور في البيان وغائب من الحزمة يُسجَّل صريحًا: المشي على
    الموجود وحده كان يجعل حزمة ناقصة «تُستعيد بنجاح».
    """
    source = Path(bundle.media_dir)
    if not source.is_dir():
        return {
            "files": 0,
            "bytes": 0,
            "errors": [],
            "mismatches": [],
            "verified": 0,
            "orphan_files": 0,
            "orphan_bytes": 0,
            "orphan_sample": [],
            "target": "",
        }
    root = Path(target) if target is not None else media_root_path()
    if root is None:
        raise BackupError(
            "لا يوجد مجلد مرفقات مضبوط على هذا السيرفر (MEDIA_ROOT) — قاعدة البيانات استُعيدت، والمرفقات لم تُستعد."
        )
    expected = _expected_media(bundle)
    files = 0
    total = 0
    verified = 0
    skipped = 0
    errors = []
    mismatches = []
    seen = set()
    # لقطة المرفقات التي ستُستبدل: الاستعادة كانت تكتب فوق المرفق القائم
    # بلا رجعة، فملف خاطئ في الحزمة يمحو الأصل السليم نهائيًا. الأصل
    # يُنسخ إلى مجلد لقطة صريح قبل الاستبدال (لا يُنقل: نقل الأصل ثم
    # فشل نسخ البديل كان يترك الوجهة بلا ملف أصلًا — كسر جديد)، ويعود
    # بنسخ الملف من هناك. الاسم فريد حتى لا تتصادم استعادتان في ثانية.
    snapshot_dir = root / f".pre-restore-{timezone.now().strftime('%Y%m%d_%H%M%S')}-{secrets.token_hex(4)}"
    snapshot_files = 0
    ignored_snapshots = 0
    for dirpath, dirnames, filenames in os.walk(source):
        # حزمة قديمة حملت لقطات ما قبل استعادة سابقة داخلها: ليست
        # مرفقات حية، فلا تُستعاد فوق الحية ولا تُحسب ناقصة.
        kept = []
        for dirname in dirnames:
            if dirname.startswith(package.PRE_RESTORE_PREFIX):
                ignored_snapshots += 1
            else:
                kept.append(dirname)
        dirnames[:] = sorted(kept)
        rel_dir = Path(dirpath).relative_to(source)
        dest_dir = root / rel_dir
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            errors.append(f"تعذّر إنشاء مجلد المرفقات «{dest_dir}»: {exc}")
            continue
        for name in sorted(filenames):
            src = Path(dirpath) / name
            rel = (rel_dir / name).as_posix()
            seen.add(rel)
            want = expected.get(rel)
            if want is None:
                # ملف في الحزمة وليس في بيانها: لا يُعترف به ولا يُنسخ.
                mismatches.append({"file": rel, "reason": "غير مذكور في بيان الحزمة"})
                continue
            size, digest = want
            # التحقق من ملف الحزمة قبل لمس المرفق الحقيقي.
            try:
                source_size = src.stat().st_size
                source_digest = _sha256_file(src) if digest else ""
            except OSError as exc:
                errors.append(f"تعذّرت قراءة «{rel}» من الحزمة: {exc}")
                continue
            if size is not None and source_size != int(size):
                mismatches.append({"file": rel, "reason": f"حجم ملف الحزمة {source_size} ≠ {size}"})
                continue
            if digest and source_digest != digest:
                mismatches.append({"file": rel, "reason": "بصمة ملف الحزمة لا تطابق البيان"})
                continue
            # ملف مطابق موجود بالفعل: لا يُنسخ ولا يُلمس (إعادة التشغيل
            # بعد انقطاع تكمل من حيث توقفت بدل أن تعيد كل شيء).
            dest = dest_dir / name
            if dest.is_file():
                try:
                    if (size is None or dest.stat().st_size == int(size)) and (
                        not digest or _sha256_file(dest) == digest
                    ):
                        skipped += 1
                        files += 1
                        total += dest.stat().st_size
                        verified += 1
                        continue
                except OSError:
                    pass
            # كتابة ذرية: ملف مؤقت ثم استبدال، فلا يبقى مرفق نصف مكتوب.
            tmp = dest_dir / f".{name}.restore-tmp"
            try:
                if dest.is_file():
                    snap_dest = snapshot_dir / rel
                    snap_dest.parent.mkdir(parents=True, exist_ok=True)
                    # نسخ لا نقل: فشل نسخ البديل بعدها يترك الأصل في
                    # مكانه، واللقطة نسخة إضافية لا المكان الوحيد.
                    shutil.copy2(dest, snap_dest)
                    snapshot_files += 1
                shutil.copy2(src, tmp)
                os.replace(tmp, dest)
            except OSError as exc:
                errors.append(f"تعذّر استعادة «{rel}»: {exc}")
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            try:
                written_size = dest.stat().st_size
                written_digest = _sha256_file(dest) if digest else ""
            except OSError as exc:
                mismatches.append({"file": rel, "reason": f"تعذّرت قراءة الملف بعد كتابته: {exc}"})
                continue
            if size is not None and written_size != int(size):
                mismatches.append({"file": rel, "reason": f"الحجم بعد الكتابة {written_size} ≠ {size}"})
                continue
            if digest and written_digest != digest:
                mismatches.append({"file": rel, "reason": "بصمة المحتوى بعد الكتابة لا تطابق البيان"})
                continue
            files += 1
            total += written_size
            verified += 1
    # ما وعد به البيان ولم يصل: حزمة ناقصة تُقال صراحةً. لقطات ما قبل
    # استعادة داخل حزمة قديمة مستثناة: لم تعد مرفقات حية أصلًا.
    for rel in sorted(set(expected) - seen):
        if any(part.startswith(package.PRE_RESTORE_PREFIX) for part in Path(rel).parts):
            continue
        mismatches.append({"file": rel, "reason": "مذكور في البيان وغير موجود في الحزمة"})
    # تقليم اللقطات: كانت تتراكم داخل MEDIA_ROOT بلا حد، وكل نسخة
    # تالية تحملها فتتضخم. يُحتفظ بأحدث لقطتين (الحالية والسابقة)
    # ويُحذف الأقدم، وفشل الحذف يُقال ولا يُسقط استعادة تمت.
    snapshot_pruned, prune_errors = prune_pre_restore_snapshots(root)
    errors.extend(prune_errors)
    # يتامى: ملفات قائمة في MEDIA_ROOT ليست في بيان الحزمة. لا تُحذف
    # تلقائيًا (قد تكون مرفقات أحدث من النسخة)، لكن تُعدّ وتُسمّى في
    # النتيجة بدل أن تبقى صامتة فيُظن أن المرفقات تطابق القاعدة.
    orphan_files = 0
    orphan_bytes = 0
    orphan_sample = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(package.PRE_RESTORE_PREFIX)]
        for name in filenames:
            rel = (Path(dirpath).relative_to(root) / name).as_posix()
            if rel in expected:
                continue
            orphan_files += 1
            try:
                orphan_bytes += (Path(dirpath) / name).stat().st_size
            except OSError:
                pass
            if len(orphan_sample) < 5:
                orphan_sample.append(rel)
    return {
        "orphan_files": orphan_files,
        "orphan_bytes": orphan_bytes,
        "orphan_sample": orphan_sample,
        "files": files,
        "bytes": total,
        "skipped": skipped,
        "snapshot_dir": str(snapshot_dir) if snapshot_files else "",
        "snapshot_files": snapshot_files,
        "snapshot_pruned": snapshot_pruned,
        "ignored_snapshots": ignored_snapshots,
        "errors": errors,
        "mismatches": mismatches,
        "verified": verified,
        "target": str(root),
    }


# عدد لقطات مرفقات ما قبل الاستعادة المحتفظ بها في MEDIA_ROOT.
PRE_RESTORE_SNAPSHOT_KEEP = 2


def prune_pre_restore_snapshots(root, keep=PRE_RESTORE_SNAPSHOT_KEEP):
    """يحذف لقطات `.pre-restore-*` الأقدم من أحدث `keep` لقطة.

    يعيد (عدد المحذوف, [أخطاء]). اللقطة الأحدث لا تُمسّ أبدًا ولو
    كان `keep` صفرًا من مستدعٍ خاطئ: هي رجوع الاستعادة الأخيرة.
    """
    root = Path(root)
    if not root.is_dir():
        return 0, []
    snapshots = sorted(
        (item for item in root.iterdir() if item.is_dir() and item.name.startswith(package.PRE_RESTORE_PREFIX)),
        key=lambda item: item.name,
        reverse=True,
    )
    pruned = 0
    errors = []
    for old in snapshots[max(keep, 1) :]:
        try:
            shutil.rmtree(old)
            pruned += 1
        except OSError as exc:
            errors.append(f"تعذّر تقليم لقطة مرفقات قديمة «{old.name}»: {exc}")
    return pruned, errors


def _expected_media(bundle):
    """خريطة مرفقات الحزمة من بيانها: {مسار نسبي: (الحجم, البصمة)}."""
    expected = {}
    parts = (getattr(bundle, "manifest", None) or {}).get("parts") or {}
    for item in (parts.get("media") or {}).get("items") or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        rel = str(item[0])
        size = item[1]
        digest = str(item[2]) if len(item) > 2 and item[2] else ""
        expected[rel] = (size, digest)
    return expected


def check_package_field_key(bundle):
    """يقارن مفتاح تشفير الحقول في الحزمة بمفتاح السيرفر الحالي.

    الحزمة تحمل مفتاح تشفير الحقول (لازم لفك أرقام الموظفين وحساباتهم
    بعد الاستعادة على جهاز آخر). لا يُكتب فوق مفتاح السيرفر — كتابته
    فوق مفتاح قائم تجعل الحقول القديمة غير قابلة للفك. لكن إن اختلف
    المفتاحان فالحقول المشفّرة في النسخة لن تُقرأ بالمفتاح الحالي،
    وعلى المشرف أن يعرف ذلك قبل أن يفتح الشاشة ويجدها فارغة.
    """
    keys_dir = Path(getattr(bundle, "keys_dir", "") or "")
    key_file = keys_dir / "field_encryption.key"
    if not key_file.is_file():
        return {"present": False, "match": None, "message": ""}
    try:
        packaged = key_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        return {"present": True, "match": None, "message": f"تعذّرت قراءة مفتاح الحزمة: {exc}"}
    current = (package_keys().get("field_encryption.key") or "").strip()
    if not current:
        message = (
            "لا يوجد مفتاح تشفير حقول مضبوط على هذا السيرفر — الحقول المشفّرة في النسخة "
            "لن تُقرأ حتى تضبط مفتاح الحزمة (محفوظ في مجلد المفاتيح المستخرج)."
        )
        return {"present": True, "match": False, "message": message, "keys_dir": str(keys_dir)}
    match = packaged == current
    message = (
        ""
        if match
        else "مفتاح تشفير الحقول في الحزمة يختلف عن مفتاح السيرفر الحالي — "
        "الحقول المشفّرة تحتاج مفتاح الحزمة (محفوظ في مجلد المفاتيح المستخرج)."
    )
    return {"present": True, "match": match, "message": message, "keys_dir": str(keys_dir)}


def restored_package_root():
    """مجلد حفظ مفاتيح الحزم المستعادة — خارج مجلدات النسخ.

    كان `stage_bundle_extras` يكتب مفتاح الحقول (وملف الترخيص) داخل
    `backup_dir()` نفسه، وهو المكان الذي تنسخه الأداة إلى الوجهة الثانية
    ويُنسخ يدويًا إلى فلاشة/سحابة. النتيجة أن مفتاح فك الحقول المشفّرة
    (الرقم القومي والحساب البنكي) يسافر مع النسخ المشفّرة نفسها — وهو
    بالضبط ما يمنعه `crypto.assert_key_outside_backups` على المفتاح
    المضبوط. الاختيار الأول مجلد المفاتيح بجوار البرنامج، والاحتياط مجلد
    مؤقت خاص (0700) خارج أي مجلد نسخ.
    """
    base = Path(getattr(settings, "BASE_DIR", ".") or ".")
    candidates = [
        base / crypto.KEY_DIR_NAME / "restored-packages",
        Path(tempfile.gettempdir()) / "erp-v3-restored-packages",
    ]
    for candidate in candidates:
        try:
            crypto.assert_key_outside_backups(candidate)
        except crypto.BackupCryptoError:
            continue
        return candidate
    # لا مسار خارج مجلدات النسخ (BACKUP_DIR يغطي كل المرشحين): لا نعيد
    # كتابة المفتاح داخل مجلد النسخ صامتًا — يفشل الاستيراد برسالة صريحة.
    raise BackupError(
        "تعذّر إيجاد مجلد لحفظ مفاتيح الحزمة المستعادة خارج مجلدات النسخ — "
        "اضبط BACKUP_DIR بحيث لا يغطي مجلد keys، ثم أعد الاستعادة."
    )


def stage_bundle_extras(bundle):
    """يحفظ مفاتيح الحزمة وترخيصها في مجلد مستقل (0700) ويعيد مساراته.

    لا يُكتب فوق .env ولا فوق مفتاح السيرفر: المفتاح القادم من حزمة
    يُترك في مكان صريح، والمشرف يقرر متى يستخدمه. كتابة مفتاح فوق مفتاح
    قائم تجعل الحقول المشفّرة القديمة غير قابلة للفك بلا رجعة.
    """
    result = {"keys_dir": "", "license": "", "dirs": []}
    present = [(bundle.keys_dir, "keys"), (bundle.license_dir, "license")]
    present = [(Path(src), name) for src, name in present if Path(src).is_dir()]
    if not present:
        return result
    stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
    # عشوائي: استعادتان في الثانية نفسها كانتا تتشاركان المجلد وتخلطان
    # مفاتيح حزمتين. والتقليم أدناه يمنع تراكم مجلدات مفاتيح بلا حد.
    # المجلد خارج مجلدات النسخ: مفتاح داخل مجلد النسخ يعني أن أي نسخة من
    # المجلد — أو أي مشترك على الشبكة — تأخذ النسخ المشفّرة ومفتاحها معًا،
    # وهي نفس القاعدة التي يفرضها crypto.assert_key_outside_backups على
    # المفتاح المضبوط. مفتاح الحقول في الحزمة كان يُكتب داخل مجلد النسخ.
    base = restored_package_root()
    _harden_private_path(base, 0o700)
    root = base / f"restored-package-{stamp}-{secrets.token_hex(4)}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        logger.warning("تعذّر ضبط صلاحيات مجلد مفاتيح الاستعادة: %s", root)
    for src, name in present:
        dest = root / name
        shutil.copytree(src, dest, dirs_exist_ok=True)
        if name == "keys":
            result["keys_dir"] = str(dest)
        else:
            found = sorted(item.name for item in dest.iterdir() if item.is_file())
            result["license"] = str(dest / found[0]) if found else ""
        result["dirs"].append(str(dest))
    # احتفاظ بأحدث مجلدين فقط (الحالي والسابق): كل استعادة كانت تترك
    # مجلد مفاتيح جديدًا للأبد. الحالي محمي صراحة من التقليم.
    try:
        siblings = sorted(
            (d for d in base.glob("restored-package-*") if d.is_dir()),
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        for old in siblings[2:]:
            if old != root:
                shutil.rmtree(old, ignore_errors=True)
    except OSError:
        logger.warning("تعذّر تقليم مجلدات مفاتيح الاستعادة القديمة", exc_info=True)
    return result


def _perform_restore_plain(path, restored_from, *, company_id=None, allow_plaintext=False, bundle=None):
    """الاستعادة الفعلية لملف نصي جاهز — تمهيدًا لتبديل القاعدة.

    ``allow_plaintext`` يمرَّر من ``perform_restore`` بنتيجة فك التشفير:
    الملف المفكوك نص صريح داخلي لا نسخة قديمة مسلَّمة، فرفضه برسالة
    «نسخة قديمة غير مشفرة» كان يجعل الاستعادة من داخل البرنامج تفشل
    دائمًا بالإعداد الافتراضي.
    """
    ok, reason = validate_backup(path, allow_plaintext=allow_plaintext)
    if not ok:
        raise BackupError(reason)
    target = db_settings()["NAME"]
    # أسماء فريدة (معرّف الشركة + توقيت + جزء عشوائي): طلبان في الثانية
    # نفسها كانا يتصادمان على القاعدة المؤقتة أو قاعدة الرجوع، والتوقيت
    # يبقى في الاسم ليعرف التقليم أي قاعدة رجوع أحدث.
    tmp_db = _restore_db_name(target, "restore", company_id=company_id)
    prev_db = _restore_db_name(target, "prev", company_id=company_id)
    # تحرير اتصال Django بالقاعدة الحالية قبل أي عملية تبديل.
    connection.close()
    swapped = False
    try:
        _restore_plain_to_database(path, tmp_db, allow_plaintext=allow_plaintext)
        _swap_databases(target, tmp_db, prev_db)
        swapped = True
        # الجلسات والرموز من وقت النسخة ترجع صالحة بعد التبديل (بند ١٣٨):
        # تُبطَل هنا، وكل مستخدم يسجّل دخول من جديد.
        session_error = ""
        try:
            cleared = invalidate_restored_sessions()
        except Exception as exc:  # noqa: BLE001 — لا يُسقط استعادة تمت
            logger.warning("تعذّر إبطال الجلسات بعد الاستعادة", exc_info=True)
            cleared = {}
            session_error = str(exc)
        # قاعدة الرجوع لا تتراكم: يُحتفظ بالأحدث وحدها، والأقدم يُنظّف
        # بعد نجاح التبديل فقط — فشل التنظيف لا يُفشل استعادة تمت.
        # تحذير بدل حذف — قرار تشغيلي من مساعد المالك، متسق مع اتجاه المالك
        # في عدم الحذف التلقائي: القواعد القديمة تُذكر بأسمائها ويحذفها هو
        # بعد التأكد. هذا المسار كان
        # يُسقط ما زاد عن قاعدتين بينما أداة المالك (f96bb78d) بقت تحذّر
        # فقط، فمساران لاستعادة واحدة يتبعان سياستين مختلفتين.
        leftover_rollbacks = []
        try:
            leftover_rollbacks = report_previous_databases(target, protect=prev_db)
        except Exception:
            logger.warning("تعذّر فحص قواعد الرجوع القديمة", exc_info=True)
        connection.close()
        warnings = []
        if leftover_rollbacks:
            warnings.append(
                f"قواعد رجوع قديمة موجودة ({len(leftover_rollbacks)}) ولم يُحذف شيء: "
                + "، ".join(leftover_rollbacks)
                + " — احذفها يدويًا من شاشة قواعد الرجوع بعد التأكد من سلامة الاستعادة."
            )
        if session_error:
            # فشل الإبطال يعني جلسات من وقت النسخة ما زالت صالحة — يقولها
            # صراحةً بدل أن يبقى في السجل وحده.
            warnings.append(
                "تعذّر إبطال جلسات الدخول ورموز الواجهة بعد الاستعادة — أبطلها يدويًا "
                f"(الجلسات القديمة قد تكون صالحة). التفاصيل: {session_error}"
            )
        package_summary = None
        media_info = None
        extras = None
        if bundle is not None:
            package_summary = bundle.summary()
            # ما غاب وقت إنشاء الحزمة: يصل للمستخدم نصًّا صريحًا، لا يُبتلع.
            warnings.extend(bundle.missing)
            try:
                media_info = restore_bundle_media(bundle)
                if media_info["errors"]:
                    warnings.append(
                        f"المرفقات: استُعيد {media_info['files']} ملفًا، وتعذّرت {len(media_info['errors'])} ملفًا."
                    )
                if media_info.get("orphan_files"):
                    warnings.append(
                        f"المرفقات: {media_info['orphan_files']} ملفًا قائمًا على السيرفر ليس في هذه النسخة "
                        f"({media_info.get('orphan_bytes', 0)} بايت) — لم يُحذف شيء؛ راجعه قبل الاعتماد على "
                        "المرفقات، فقد يكون أحدث من النسخة أو بقايا بيانات أخرى."
                    )
                if media_info.get("mismatches"):
                    # ملف وصل وطوله/بصمته لا يطابقان البيان: نسخة ناقصة
                    # تُقال صراحةً، لا تُحسب «مستعادة».
                    warnings.append(
                        f"المرفقات: {len(media_info['mismatches'])} ملفًا لا يطابق بيان الحزمة بعد الاستعادة "
                        "(الحجم أو البصمة) — راجع المرفقات قبل الاعتماد عليها."
                    )
            except BackupError as exc:
                warnings.append(str(exc))
            try:
                extras = stage_bundle_extras(bundle)
            except OSError as exc:
                warnings.append(f"تعذّر حفظ مفاتيح الحزمة وترخيصها في مجلد مستقل: {exc}")
            if extras and extras.get("keys_dir"):
                # معلومة لا تحذير: الاستعادة تمت، والمفاتيح في مكان صريح.
                extras["note"] = (
                    f"مفاتيح الحزمة وترخيصها محفوظة في {extras['keys_dir']} — راجعها قبل تشغيل "
                    "البرنامج على جهاز آخر (مفتاح الحقول هو ما يفتح الأرقام القومية والحسابات البنكية)."
                )
        else:
            warnings.append(
                "هذه نسخة قديمة: قاعدة البيانات فقط. المرفقات غير مشمولة ولن تُستعاد، "
                "ولا مفاتيح الحقول ولا الترخيص — لو استعدتها على جهاز آخر ستحتاج نسخ المرفقات "
                "والمفتاح والترخيص يدويًا."
            )
        # ما بعد الاستعادة: الترقيم قد يرجع لتاريخ النسخة، فيتكرر رقم
        # مستند جديد مع رقم صدر بعد النسخة. التحذير يُقال فقط عندما يكون
        # هناك ترقيم فعلًا في القاعدة المستعادة — شركة بلا مستندات مرقّمة
        # لا خطر عليها، وتحذير دائم في كل استعادة يفقد معناه.
        numbering = None
        try:
            numbering = numbering_rollback_state()
        except Exception:
            logger.warning("تعذّرت قراءة عدّادات الترقيم بعد الاستعادة", exc_info=True)
        text = numbering_rollback_warning(numbering)
        if text:
            warnings.append(text)
        # بنود مفتوحة فعلية من النسخة (ورديات/مطالبات/شيكات) لا تحذير عام.
        open_items = {}
        try:
            open_items = post_restore_open_items()
        except Exception:
            logger.warning("تعذّر فحص البنود المفتوحة بعد الاستعادة", exc_info=True)
        open_text = post_restore_open_items_warning(open_items)
        if open_text:
            warnings.append(open_text)
        # كلمات سر المشرفين رجعت لزمن النسخة: تغيير لاحق ضاع وكلمة قديمة
        # عادت صالحة — يُجبرون على التغيير ويُقال صراحة (بند ٥٠).
        admin_passwords_flagged = 0
        try:
            admin_passwords_flagged = flag_restored_admin_passwords()
        except Exception:
            logger.warning("تعذّر تعليم كلمات سر المشرفين بعد الاستعادة", exc_info=True)
        if admin_passwords_flagged:
            warnings.append(
                f"كلمات سر {admin_passwords_flagged} مشرف رجعت لما كانت عليه وقت النسخة "
                "(أي تغيير بعدها ضاع) — سيُطلب منهم تغييرها عند أول دخول."
            )
        return {
            "database": target,
            "previous_database": prev_db,
            "restored_from": restored_from,
            "package": package_summary,
            "media": media_info,
            "extras": extras,
            "warnings": warnings,
            "numbering": numbering,
            "open_items": open_items,
            "admin_passwords_flagged": admin_passwords_flagged,
            # إبلاغ لا تحذير: الاستعادة تمت، والمستخدم لازم يعرف أنه هيسجّل
            # دخول من جديد (بند ١٣٨). مفتاح مستقل حتى لا يُقرأ كعيب في النسخة.
            "sessions_invalidated": cleared,
            "sessions_invalidation_error": session_error,
        }
    except Exception as exc:
        if swapped and not getattr(exc, "swapped", False):
            # كسر جديد ٣: التبديل تم ثم فشل ما بعده (مرفقات/حزمة/…).
            # يُوسم الخطأ بأنه بعد التبديل فلا يُفرج عن رمز الاستعادة
            # ولا تُعاد المحاولة بالرمز نفسه.
            raise BackupError(
                f"قاعدة البيانات استُعيدت وبُدّلت فعلًا، ثم فشلت خطوة لاحقة: {exc}. "
                "لا تعيد الاستعادة بالرمز نفسه؛ راجع التحذير وقاعدة الرجوع.",
                swapped=True,
                previous_database=prev_db,
                database=target,
            ) from exc
        raise
    finally:
        if not swapped:
            _drop_database_quiet(tmp_db)
        connection.close()


NUMBERING_ROLLBACK_WARNING = (
    "بعد الاستعادة: ترقيم المستندات رجع لتاريخ النسخة — أي مستند أُصدر بعده برقم أكبر "
    "قد يتكرر رقمه. راجع العدادات قبل إصدار أي مستند جديد، وأغلق أي وردية/مستند مفتوح "
    "ورد من النسخة قبل البيع."
)


def numbering_rollback_state():
    """هل في القاعدة الحالية ترقيم مستندات فعلًا؟ (يُقرأ بعد الاستعادة)

    يقرأ عدّادات الترقيم الحالية: جدول `core_sequence` (الترقيم الحديث)،
    وحقول `*_counter` على الشركة (الترقيم القديم). أي قيمة موجبة تعني أن
    الاستعادة أعادت ترقيمًا إلى تاريخ النسخة، وأن مستندًا جديدًا قد يأخذ
    رقمًا صدر قبل الاستعادة.
    """
    from core.models import Company, Sequence

    sequences = Sequence.objects.filter(value__gt=0)
    counters = sequences.count()
    highest = sequences.aggregate(top=models.Max("value"))["top"] or 0
    legacy_fields = [
        field.name
        for field in Company._meta.concrete_fields
        if field.name.endswith("_counter") and field.get_internal_type() in {"PositiveIntegerField", "IntegerField"}
    ]
    legacy_total = 0
    legacy_highest = 0
    if legacy_fields:
        for row in Company.objects.values_list(*legacy_fields):
            for value in row:
                number = int(value or 0)
                legacy_total += number
                legacy_highest = max(legacy_highest, number)
    return {
        "sequences": counters,
        "highest": int(highest),
        "legacy_counters": legacy_total,
        "legacy_highest": legacy_highest,
    }


def numbering_rollback_warning(state):
    """نص التحذير إن كان الترقيم سيرجع فعلًا، وإلا None."""
    if not state:
        return None
    if not (state.get("sequences") or state.get("legacy_counters")):
        return None
    return NUMBERING_ROLLBACK_WARNING


# بنود مفتوحة ترجع من النسخة كما كانت لحظة أخذها (بند ٤٦): وردية بيع
# مفتوحة يُباع عليها قبل جرد الدرج، ومطالبة تأمين لم تُسوَّ، وشيك لم
# يُحصَّل. التحذير العام وحده لا يقول ما الموجود فعلًا.
POST_RESTORE_OPEN_ITEMS = (
    ("pos_sessions", "وردية نقطة بيع مفتوحة", "retail_possession", "status = 'OPEN'"),
    (
        "insurance_claims",
        "مطالبة تأمين غير مسوّاة",
        "medical_insuranceclaim",
        "status NOT IN ('SETTLED', 'REJECTED')",
    ),
    (
        "cheques",
        "شيك غير مصفّى",
        "cheques_cheque",
        "status IN ('PENDING', 'UNDER_COLLECTION', 'DUE')",
    ),
)


def post_restore_open_items():
    """عدّ البنود المفتوحة في القاعدة المستعادة مع عيّنة معرّفات.

    جدول غائب (نشاط غير مفعّل/نسخة أقدم) يُتخطى بلا فشل، مثل إبطال
    الجلسات. يُنادى بعد التبديل فقط.
    """
    from django.db import ProgrammingError

    out = {}
    connection.close()
    for key, _label, table, condition in POST_RESTORE_OPEN_ITEMS:
        try:
            with connection.cursor() as cursor:
                cursor.execute(f'SELECT id FROM "{table}" WHERE {condition} ORDER BY id LIMIT 11')
                ids = [row[0] for row in cursor.fetchall()]
                cursor.execute(f'SELECT count(*) FROM "{table}" WHERE {condition}')
                count = int(cursor.fetchone()[0])
        except ProgrammingError:
            connection.rollback()
            continue
        if count:
            out[key] = {"count": count, "sample_ids": ids[:10]}
    connection.close()
    return out


def post_restore_open_items_warning(items):
    """نص تحذير بقائمة البنود المفتوحة الفعلية، أو None إن لا شيء."""
    if not items:
        return None
    labels = {key: label for key, label, _table, _cond in POST_RESTORE_OPEN_ITEMS}
    parts = []
    for key, info in items.items():
        sample = "، ".join(str(item_id) for item_id in info.get("sample_ids") or [])
        parts.append(f"{labels.get(key, key)}: {info['count']}" + (f" (معرّفات: {sample})" if sample else ""))
    return (
        "بنود مفتوحة رجعت من النسخة كما كانت وقت أخذها — راجعها وأغلق/سوِّ ما انتهى "
        "قبل البيع أو التحصيل عليها: " + "؛ ".join(parts) + "."
    )


def flag_restored_admin_passwords():
    """إجبار المشرفين على تغيير كلمة السر بعد الاستعادة (بند ٥٠).

    كلمات السر ترجع لزمن النسخة: تغيير لاحق يضيع بصمت وكلمة قديمة قد
    تكون مسرّبة تعود صالحة. الجلسات والرموز تُبطَل أصلًا؛ هنا يُعلَّم
    المشرف العام وطاقم الإدارة ليغيّروا كلمة السر عند أول دخول، ويعيد
    عدد المعلَّمين. يُنادى بعد التبديل فقط.
    """
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    if not any(field.name == "must_change_password" for field in user_model._meta.concrete_fields):
        return 0
    connection.close()
    flagged = (
        user_model.objects.filter(is_active=True)
        .filter(models.Q(is_superuser=True) | models.Q(is_staff=True))
        .update(must_change_password=True)
    )
    connection.close()
    return int(flagged or 0)


# جداول جلسات/رموز تُبطَل بعد أي استعادة (بند ١٣٨). القاعدة المستعادة نسخة
# من الماضي: رمز أُبطل بعد أخذ النسخة يرجع صالحًا (انتحال جلسة)، وتحديات
# مصادقة معلّقة ترجع كأنها حيّة. الاستعادة تبديل قاعدة كامل، فكل ما بُني
# على «من سجّل دخوله الآن» يسقط.
RESTORE_INVALIDATED_TABLES = (
    "django_session",
    "authtoken_token",
    "core_mfachallenge",
    "core_passwordresettoken",
    "core_passwordresetsession",
)


def invalidate_restored_sessions():
    """يحذف الجلسات والرموز من القاعدة **المستعادة** ويعيد ما حُذف.

    يُنادى بعد نجاح التبديل فقط: قبل التبديل نكون على القاعدة القديمة.
    الجدول الغائب (تثبيت بلا تطبيق معيّن) يُتخطى بلا فشل.
    """
    from django.db import ProgrammingError

    cleared = {}
    connection.close()
    for table in RESTORE_INVALIDATED_TABLES:
        try:
            with connection.cursor() as cursor:
                cursor.execute(f'DELETE FROM "{table}"')
                cleared[table] = cursor.rowcount
        except ProgrammingError:
            connection.rollback()
            continue
    connection.close()
    if any(cleared.values()):
        logger.warning("أُبطلت جلسات/رموز بعد الاستعادة: %s", cleared)
    return cleared


def _swap_databases(target, tmp_db, prev_db):
    """تبديل القاعدة الحالية بالمستعادة: الحالية ← قاعدة رجوع، والمؤقتة ← الاسم.

    فشل إعادة التسمية الثانية يعيد الأولى فورًا، فلا يبقى البرنامج بلا
    قاعدة. منفصلة عن ``_perform_restore_plain`` لتُختبر الاستعادة كاملة
    إلى ما قبل التبديل بدون لمس قاعدة الاختبار نفسها.
    """
    with _maintenance_conn() as conn:
        _terminate_backends(conn, target)
        _terminate_backends(conn, tmp_db)
        conn.execute('ALTER DATABASE "%s" RENAME TO "%s"' % (target.replace('"', '""'), prev_db.replace('"', '""')))
        try:
            conn.execute('ALTER DATABASE "%s" RENAME TO "%s"' % (tmp_db.replace('"', '""'), target.replace('"', '""')))
        except Exception:
            # إعادة القديمة فورًا — لا يبقى البرنامج بلا قاعدة.
            conn.execute('ALTER DATABASE "%s" RENAME TO "%s"' % (prev_db.replace('"', '""'), target.replace('"', '""')))
            raise BackupError("فشل تبديل قاعدة البيانات — بقيت البيانات القديمة.")


# ---------------------------------------------------------------------------
# الاستعادة بتأكيد: رفع الملف + رمز لمرة واحدة، ثم تأكيد صريح
# ---------------------------------------------------------------------------

RESTORE_TOKEN_TTL_MINUTES = 10
# محاولات كلمة سر خاطئة في تأكيد الاستعادة قبل إبطال الرمز (حزمة ٥١):
# الرمز نفسه عشوائي ٣٢ بايت، لكن كلمة سر المشرف كانت تُخمَّن بلا حد
# داخل مهلة الرمز لمن سرق جلسة/رمزًا.
RESTORE_PASSWORD_MAX_ATTEMPTS = 5
RESTORE_STAGING_PREFIX = "erp-v3-restore-stage-"
# نافذة حماية الاستعادة الجارية: ما دام الطلب محجوزًا خلالها لا يُحذف ملفه.
RESTORE_IN_FLIGHT_HOURS = 1

# نص الرفض الموحد لغير المشرف العام.
RESTORE_SUPERUSER_REQUIRED = (
    "الاستعادة تستبدل قاعدة البيانات كلها — كل الشركات وكل بياناتها — فليست إجراءً "
    "على مستوى شركة واحدة: تحتاج حساب مشرف عام (superuser) على السيرفر. "
    "اطلب من مشرف النظام تنفيذها بحسابه."
)


def assert_restore_superuser(user):
    """حارس الاستعادة: مشرف عام فقط، وإلا رفض صريح يُعاد 403 في الواجهة."""
    if not getattr(user, "is_superuser", False):
        raise RestoreNotAllowed(RESTORE_SUPERUSER_REQUIRED)


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def prune_stale_restore_staging(now=None):
    """حذف مجلدات الاستعادة المحجوزة التي انتهت مهلتها بلا تأكيد.

    مجلد يعتمد عليه طلب استعادة معلّق (لم يُستخدم ولم تنتهِ مهلته) لا
    يُحذف ولو تجاوز عمره المهلة: حذفه يمحو ملفًا ينتظر تأكيدًا — وكان
    تأكيد فاشل يحرق الرمز ويحذف الملف، فالملف الباقي للمحاولة الثانية
    يجب ألا يمحوه التنظيف قبل انتهاء الرمز.
    """
    from .models import RestoreRequest

    cutoff = (now or time.time()) - RESTORE_TOKEN_TTL_MINUTES * 60
    pending = {
        str(Path(path).parent)
        for path in RestoreRequest.objects.filter(used_at__isnull=True, expires_at__gt=timezone.now()).values_list(
            "staged_path", flat=True
        )
        if path
    }
    # استعادة جارية الآن (حجزها مستخدم قبل قليل) لا يُحذف ملفها ولو تجاوز
    # عمر المجلد المهلة: استعادة كبيرة تستغرق أطول من مهلة الرمز، وحذف
    # الملف في منتصفها يترك القاعدة نصف مستعادة بلا مصدر.
    in_flight = {
        str(Path(path).parent)
        for path in RestoreRequest.objects.filter(
            used_at__gte=timezone.now() - timedelta(hours=RESTORE_IN_FLIGHT_HOURS)
        ).values_list("staged_path", flat=True)
        if path
    }
    protected = pending | in_flight
    for work in Path(tempfile.gettempdir()).glob(f"{RESTORE_STAGING_PREFIX}*"):
        if str(work) in protected:
            continue
        try:
            if work.is_dir() and work.stat().st_mtime < cutoff:
                shutil.rmtree(work, ignore_errors=True)
        except OSError:
            logger.warning("تعذّر حذف مجلد استعادة قديم: %s", work)


def stage_restore_upload(upload):
    """يحجز الملف المرفوع في مجلد خاص (0700) بملف 0600، ويعيد (مسار, حجم, بصمة).

    لا يُكتب الملف في مجلد النظام العام باسم متوقع: المجلد نفسه يُنشأ
    بـ mkdtemp (0700) والملف بـ mkstemp (0600)، ولا يُقرأ إلا من خطوة
    التأكيد التي تحمل مساره في سجل الطلب.
    """
    declared = getattr(upload, "size", None)
    if declared is not None and declared > MAX_UPLOAD_BYTES:
        raise BackupError("ملف الاستعادة أكبر من الحد المسموح (2 غيغابايت).")
    prune_stale_restore_staging()
    try:
        free = shutil.disk_usage(tempfile.gettempdir()).free
    except OSError:
        free = None
    if free is not None and declared is not None and free < declared:
        raise BackupError("لا توجد مساحة كافية على القرص لاستلام ملف الاستعادة.")
    work = Path(tempfile.mkdtemp(prefix=RESTORE_STAGING_PREFIX))
    fd, name = tempfile.mkstemp(prefix="upload-", suffix=".dump", dir=work)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as dest:
            for chunk in upload.chunks():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise BackupError("ملف الاستعادة أكبر من الحد المسموح (2 غيغابايت).")
                digest.update(chunk)
                dest.write(chunk)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    path = Path(name)
    os.chmod(path, 0o600)
    return path, size, digest.hexdigest()


def describe_backup_package(path):
    """ملخص حزمة ملف نسخة قبل استعادته، أو None لملف غير صالح.

    يُستدعى في خطوة طلب الاستعادة (قبل أي تبديل) فيرى المستخدم ما في
    الحزمة وما ينقصها قبل أن يؤكد. نسخة قديمة تُوصف صراحة بأنها قاعدة
    بيانات فقط.
    """
    try:
        with plain_backup(path, include_media=False) as payload:
            bundle = getattr(payload, "bundle", None)
            if bundle is None:
                return {
                    "format": None,
                    "version": None,
                    "complete": False,
                    "parts": {"database": {"included": True, "files": 1, "bytes": 0}},
                    "missing": ["نسخة قديمة: قاعدة البيانات فقط — لا مرفقات ولا مفاتيح ولا ترخيص داخلها."],
                    "backup_key_included": False,
                    "notes": [],
                    "legacy": True,
                }
            summary = bundle.summary()
            summary["legacy"] = False
            return summary
    except BackupError:
        return None


def _invalidate_pending_restore_requests(user):
    """إبطال طلبات الاستعادة المعلّقة السابقة لنفس المستخدم (حزمة ٥١).

    طلب جديد كان يترك السابق حيًّا: عشرة طلبات = عشرة ملفات محجوزة
    وعشرة رموز صالحة في وقت واحد، وأيها يُؤكَّد يستبدل القاعدة. الآن
    الأحدث وحده حيّ — السابق ينتهي فورًا ويُحذف ملفه المحجوز. سجل
    الطلب نفسه يبقى (أثر تدقيق) منتهي الصلاحية.
    """
    from .models import RestoreRequest

    pending = list(RestoreRequest.objects.filter(user=user, used_at__isnull=True, expires_at__gt=timezone.now()))
    for old in pending:
        RestoreRequest.objects.filter(pk=old.pk).update(expires_at=timezone.now())
        staged = Path(old.staged_path or "")
        if staged.parent.name.startswith(RESTORE_STAGING_PREFIX):
            shutil.rmtree(staged.parent, ignore_errors=True)
    if pending:
        logger.info("أُبطل %s طلب استعادة معلّق سابق للمستخدم %s", len(pending), getattr(user, "pk", None))
    return len(pending)


def request_restore(user, upload):
    """الخطوة 1 من الاستعادة: تحقق من الملف وحجزه، وإصدار رمز تأكيد.

    لا يبدّل شيئًا: لا قاعدة مؤقتة ولا مساس بالقاعدة الحالية. الملف
    يُتحقق منه كنسخة من هذا البرنامج قبل إصدار الرمز، ويُحجز ببصمته
    حتى تُطابق في خطوة التأكيد — فلا يُستعاد ملف غير الذي رآه الطالب.
    """
    from .models import RestoreRequest

    assert_restore_superuser(user)
    staged, size, digest = stage_restore_upload(upload)
    ok, reason = validate_backup(staged)
    if not ok:
        shutil.rmtree(staged.parent, ignore_errors=True)
        raise BackupError(reason)
    # الملف الجديد تحقّق منه أولًا: لو فشل التحقق بقي الطلب السابق حيًّا
    # بدل أن يخسر المستخدم رمزه وملفه بسبب رفع تالف (حزمة ٥١).
    invalidated_previous = _invalidate_pending_restore_requests(user)
    filename = os.path.basename(getattr(upload, "name", "") or "backup.dump")[:255]
    token = secrets.token_urlsafe(32)
    database = db_settings()["NAME"]
    expires_at = timezone.now() + timedelta(minutes=RESTORE_TOKEN_TTL_MINUTES)
    # طلب جديد يُبطل طلبات المستخدم المعلّقة ويحذف ملفاتها المحجوزة:
    # رموز حية متعددة وملفات غيغابايت محجوزة سطح بلا داعٍ.
    for old in RestoreRequest.objects.filter(user=user, used_at__isnull=True, expires_at__gt=timezone.now()):
        old.expires_at = timezone.now()
        old.save(update_fields=["expires_at"])
        staged_old = Path(old.staged_path)
        if staged_old.parent.name.startswith(RESTORE_STAGING_PREFIX):
            shutil.rmtree(staged_old.parent, ignore_errors=True)
    RestoreRequest.objects.create(
        user=user,
        token_hash=_hash_token(token),
        filename=filename,
        staged_path=str(staged),
        size_bytes=size,
        sha256=digest,
        database_name=database,
        expires_at=expires_at,
    )
    log_action(
        user=user,
        company=getattr(user, "company", None),
        action="restore",
        resource_type="restore",
        label=filename,
        details={
            "stage": "requested",
            "size": size,
            "sha256": digest,
            "database": database,
            "company_id": getattr(user, "company_id", None),
            "invalidated_previous": invalidated_previous,
        },
    )
    return {
        "token": token,
        "filename": filename,
        "size": size,
        "sha256": digest,
        "database": database,
        "confirmation": database,
        "expires_at": expires_at.isoformat(),
        "expires_in_minutes": RESTORE_TOKEN_TTL_MINUTES,
        # ما في الملف وما ينقصه — يُعرض قبل التأكيد لا بعده.
        "package": describe_backup_package(staged),
    }


def cancel_restore(user, token):
    """إلغاء خادمي لطلب استعادة معلّق من صاحبه (بند ٢٩): زر الإلغاء
    في الشاشة كان يمسح الحالة محليًا فقط، فيبقى الرمز حيًا والملف
    المحجوز على القرص حتى انتهاء المهلة والكنس. الإلغاء يبطل الرمز
    فورًا (used_at وانتهاء المهلة معًا) ويحذف الملف ويدوّن في التدقيق."""
    from .models import RestoreRequest

    assert_restore_superuser(user)
    if not token:
        raise BackupError("رمز الاستعادة مفقود.")
    request = (
        RestoreRequest.objects.filter(token_hash=_hash_token(token), user=user, used_at__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if request is None:
        raise BackupError("لا يوجد طلب استعادة معلّق بهذا الرمز — ربما انتهت مهلته أو أُلغي.")
    # إبطال الرمز قبل حذف الملف: لو فشل الحذف يبقى الرمز ميتًا والكنس
    # الدوري يزيل المجلد، ولا يبقى باب استعادة مفتوح بلا صاحب.
    RestoreRequest.objects.filter(pk=request.pk, used_at__isnull=True).update(
        used_at=timezone.now(), expires_at=timezone.now()
    )
    staged = Path(request.staged_path)
    # لا حذف شجري إلا لمجلد الحجز الذي أنشأناه ببادئته المعروفة: مسار
    # محفوظ تالف/معدَّل كان يجعل الإلغاء يمسح مجلد الأب كله أيًّا كان.
    if staged.parent.name.startswith(RESTORE_STAGING_PREFIX):
        shutil.rmtree(staged.parent, ignore_errors=True)
    else:
        staged.unlink(missing_ok=True)
    log_action(
        user=user,
        company=getattr(user, "company", None),
        action="restore",
        resource_type="restore",
        label=request.filename,
        details={"stage": "cancelled", "sha256": request.sha256},
    )
    return {"cancelled": True, "filename": request.filename}


def _release_restore_reservation(request_pk, filename, digest, user, error):
    """يفرج عن حجز الاستعادة بعد فشل قبل التبديل ويُبقي الملف للمحاولة الثانية.

    التوثيق والتفريغ محاطان بـtry: قد يكون الفشل بعد تبديل القاعدة، فالقاعدة
    الجديدة قد لا تحمل صف الطلب — وفشل التوثيق لا يحجب الخطأ الأصلي.
    """
    from .models import RestoreRequest

    try:
        # بند 3: مهلة الرمز تُمدَّد من لحظة الفشل — ملف كبير فشل بعد
        # 12 دقيقة كان يجد رمز الـ10 دقائق منتهيًا فيعيد الرفع كاملًا
        # رغم بقاء الملف المحجوز وبصمته المتحقق منها.
        RestoreRequest.objects.filter(pk=request_pk).update(
            used_at=None,
            expires_at=timezone.now() + timedelta(minutes=RESTORE_TOKEN_TTL_MINUTES),
        )
    except Exception:
        logger.warning("تعذّر الإفراج عن حجز الاستعادة بعد فشل", exc_info=True)
    try:
        log_action(
            user=user,
            company=getattr(user, "company", None),
            action="restore",
            resource_type="restore",
            label=filename,
            details={"stage": "failed", "sha256": digest, "error": str(error)[:300]},
        )
    except Exception:
        logger.warning("تعذّر تسجيل فشل الاستعادة", exc_info=True)


@contextmanager
def _restore_heartbeat(staged):
    """قلب نابض لمجلد الحجز أثناء استعادة طويلة.

    كنس المجلدات المحجوزة يحمي طلبًا استُخدم خلال ساعة؛ استعادة أطول
    من ساعة كانت تعود قابلة للكنس من مجدول ساعي فيختفي مصدرها
    منتصفها. لمس وقت تعديل المجلد كل دقيقة يجعل الكنس يراه حيًّا
    ما دامت العملية تعمل، وحجز مهجور فعلًا يتوقف قلبه فيُكنس.
    """
    stop = threading.Event()

    def beat():
        while not stop.wait(60):
            try:
                os.utime(staged.parent)
                os.utime(staged)
            except OSError:
                pass

    thread = threading.Thread(target=beat, daemon=True, name="restore-heartbeat")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)


def confirm_restore(user, token, password, confirmation):
    """الخطوة 2 من الاستعادة: رمز + كلمة سر المشرف + كتابة اسم القاعدة.

    الترتيب: الرمز، ثم الصلاحية، ثم كلمة السر، ثم الاسم المكتوب، ثم
    بصمة الملف المحجوز، ثم التبديل. لا يبدأ أي مساس بالقاعدة قبل
    اكتمالها جميعًا.

    سجل التدقيق يُكتب قبل التبديل (من طلب الاستعادة، وماذا رفع، ومتى)
    وبعده (نتيجة التبديل). سطر «قبل التبديل» لا يمكن أن يبقى في القاعدة
    الجديدة لأنها قادمة من النسخة نفسها، فيبقى في القاعدة القديمة
    المحفوظة باسم *_prev_*؛ وسطر النتيجة يُكتب بعد التبديل في القاعدة
    الجديدة، وفشله لا يُفشل استعادة تمت بالفعل.
    """
    from .models import RestoreRequest

    assert_restore_superuser(user)
    # عدّ محاولات كلمة السر الخاطئة خارج معاملة الحجز (حزمة ٥١): الرفع
    # داخل المعاملة كان يرجّع العدّاد معه فلا يُحسب شيء أبدًا. الفحص هنا
    # على طلب صاحب الرمز نفسه، والحجز الذري بعده يعيد التحقق كاملًا.
    pending = RestoreRequest.objects.filter(token_hash=_hash_token(token or ""), user=user).first()
    if (
        pending is not None
        and pending.used_at is None
        and timezone.now() <= pending.expires_at
        and not user.check_password(password or "")
    ):
        from core.login_security import hit_rate_limit

        exceeded = hit_rate_limit(
            f"restore-confirm-password:{pending.pk}",
            RESTORE_PASSWORD_MAX_ATTEMPTS - 1,
            RESTORE_TOKEN_TTL_MINUTES * 60,
        )
        if exceeded:
            RestoreRequest.objects.filter(pk=pending.pk).update(expires_at=timezone.now())
            staged_old = Path(pending.staged_path or "")
            if staged_old.parent.name.startswith(RESTORE_STAGING_PREFIX):
                shutil.rmtree(staged_old.parent, ignore_errors=True)
            logger.warning("أُبطل رمز استعادة بعد %s محاولات كلمة سر خاطئة", RESTORE_PASSWORD_MAX_ATTEMPTS)
            raise BackupError(
                "كلمة سر المشرف العام غير صحيحة — تجاوزت حد المحاولات فأُبطل رمز الاستعادة. ارفع الملف من جديد."
            )
        raise BackupError("كلمة سر المشرف العام غير صحيحة.")
    with transaction.atomic():
        # قفل الصف: طلبان متزامنان بالرمز نفسه يتسلسلان، والثاني يجد
        # الرمز مستخدمًا فيُرفض — لا استعادتان لملف واحد.
        req = RestoreRequest.objects.select_for_update().filter(token_hash=_hash_token(token or ""), user=user).first()
        if req is None:
            raise BackupError("رمز الاستعادة غير صحيح.")
        if req.used_at is not None:
            raise BackupError("رمز الاستعادة مستخدم من قبل — ارفع الملف من جديد.")
        if timezone.now() > req.expires_at:
            raise BackupError("انتهت صلاحية رمز الاستعادة (10 دقائق) — ارفع الملف من جديد.")
        if not user.check_password(password or ""):
            raise BackupError("كلمة سر المشرف العام غير صحيحة.")
        if (confirmation or "").strip() != req.database_name:
            raise BackupError(f"اكتب اسم قاعدة البيانات «{req.database_name}» حرفيًا للتأكيد.")
        staged = Path(req.staged_path)
        if not staged.exists():
            raise BackupError("ملف النسخة المحجوز لم يعد موجودًا — ارفع الملف من جديد.")
        # تحديث وقت التعديل: تنظيف المجلدات المؤقتة يمشي على mtime،
        # فاستعادة تستغرق أطول من المهلة كانت قابلة للحذف تحت قدميها.
        try:
            os.utime(staged)
        except OSError:
            logger.warning("تعذّر تحديث وقت ملف الاستعادة المحجوز", exc_info=True)
        if _sha256_file(staged) != req.sha256:
            raise BackupError("ملف النسخة المحجوز تغيّر بعد الرفع — ارفعه من جديد.")
        # حجز ذري قبل التبديل: لا يُستهلك الرمز مرتين.
        reserved = RestoreRequest.objects.filter(pk=req.pk, used_at__isnull=True).update(used_at=timezone.now())
        if reserved != 1:
            raise BackupError("رمز الاستعادة مستخدم من قبل — ارفع الملف من جديد.")
        filename = req.filename
        database = req.database_name
        company_id = getattr(user, "company_id", None)
        log_action(
            user=user,
            company=getattr(user, "company", None),
            action="restore",
            resource_type="restore",
            label=filename,
            details={
                "stage": "before-swap",
                "sha256": req.sha256,
                "size": req.size_bytes,
                "database": database,
                "company_id": company_id,
            },
        )
    try:
        # actor إلزامي في perform_restore (الاستعادة تبدّل قاعدة كل الشركات
        # فلا تُترك لدور مقيّد بفرع): استدعاؤه بلا actor كان يرمي TypeError
        # فيفشل التأكيد دائمًا بعد استهلاك الرمز وحذف الملف المحجوز.
        with _restore_heartbeat(staged):
            result = perform_restore(staged, actor=user)
    except Exception as exc:
        if getattr(exc, "swapped", False):
            # كسر جديد ٣: التبديل تم. الرمز مستهلَك نهائيًا (لا إفراج —
            # الإفراج كان يسمح بمحاولة ثانية تبدّل من جديد وتمحو
            # قاعدة الرجوع الأصلية بتقليم prev)، والملف المحجوز
            # يُحذف، والنتيجة نجاح جزئي بتحذير صريح لا فشل كامل.
            shutil.rmtree(staged.parent, ignore_errors=True)
            result = {
                "database": getattr(exc, "database", "") or database,
                "previous_database": getattr(exc, "previous_database", ""),
                "partial": True,
                "warnings": [str(exc)],
                "filename": filename,
            }
            try:
                log_action(
                    user=None,
                    company=None,
                    action="restore",
                    resource_type="restore",
                    label=filename,
                    details={
                        "stage": "completed-partial",
                        "database": result["database"],
                        "previous_database": result["previous_database"],
                        "error": str(exc)[:300],
                        "actor_id": getattr(user, "pk", None),
                        "actor_username": getattr(user, "username", ""),
                    },
                )
            except Exception:
                logger.warning("تعذّر تسجيل الاستعادة الجزئية في القاعدة الجديدة", exc_info=True)
            return result
        # فشل قبل التبديل: كان الرمز يُحرق والملف المحجوز (قد يكون غيغابايت)
        # يُحذف، فيضطر المدير لرفعه من جديد بلا سبب. الحجز يُفرج عنه
        # ويبقى الملف حتى انتهاء مهلة الرمز، فيعيد المحاولة بالرمز نفسه
        # وبالملف الذي تحقّقت بصمته فعلاً.
        _release_restore_reservation(req.pk, filename, req.sha256, user, exc)
        raise
    else:
        shutil.rmtree(staged.parent, ignore_errors=True)
    try:
        # بلا شركة عن قصد: القاعدة الجديدة قد لا تحمل الشركة أو المستخدم
        # نفسيهما، فسطر التدقيق يُحفظ بلا مفتاح خارجي ولا يُفشل الاستعادة.
        # الفاعل يُحفظ في التفاصيل لا في المفتاح الخارجي: القاعدة الجديدة قد
        # لا تحمل المستخدم نفسه، لكن حدث «اكتملت الاستعادة» بلا فاعل لا
        # يُحاسب أحدًا — فمن بدأ الاستعادة يُثبت هنا بالمعرّف والاسم.
        log_action(
            user=None,
            company=None,
            action="restore",
            resource_type="restore",
            label=filename,
            details={
                "stage": "completed",
                "database": result["database"],
                "previous_database": result["previous_database"],
                "company_id": company_id,
                "actor_id": getattr(user, "pk", None),
                "actor_username": getattr(user, "username", ""),
            },
        )
    except Exception:
        logger.warning("تعذّر تسجيل حدث الاستعادة في القاعدة الجديدة", exc_info=True)
    result["filename"] = filename
    return result


# ---------------------------------------------------------------------------
# التصفير
# ---------------------------------------------------------------------------

# جداول تُحتفظ بها عند التصفير (نظام لا بيانات عمل).
WIPE_EXCLUDE_TABLES = {
    "core_user",  # حسابات المستخدمين — ومنها المدير.
    "core_currency",  # العملات — يلزمها إنشاء شركة جديدة.
    "permissions_permission",  # تعريفات الصلاحيات (بلا شركة).
    "modules_module",  # سجل الموديولات.
    "modules_activitytype",  # أنواع الأنشطة.
    "django_migrations",  # سجل الترحيلات.
    "django_contenttype",  # أنواع المحتوى.
    "django_session",  # الجلسات — ليبقى المدير مسجلًا دخوله.
    "authtoken_token",  # رموز الدخول — ليبقى المدير مسجلًا دخوله.
    "backup_resetrequest",  # سجلات طلبات التصفير نفسها.
    "audit_auditlog",  # سجل التدقيق — لا يُمحى أبدًا، حتى بالتصفير.
}


def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _company_scoped_querysets(company):
    """استعلامات الصفوف التابعة لشركة واحدة لكل نموذج قابل للمسح.

    البذرة: الشركة نفسها وكل نموذج يحمل حقل company. ثم تنتشر الملكية
    للبنود بلا حقل شركة عبر مفاتيحها الخارجية إلى نماذج مملوكة:
    مفاتيح CASCADE (البند تابع لرأسه) أولًا إن وُجدت، وإلا مفاتيح
    PROTECT (مثال بنود الموارد البشرية التابعة للموظف). النماذج
    العامة بلا أي مسار ملكية (جداول الضرائب، صلاحيات Django) لا
    تدخل المسح أصلًا.
    """
    from core.models import Company

    candidates = [m for m in apps.get_models() if m._meta.db_table not in WIPE_EXCLUDE_TABLES]
    scoped = {}
    for model in candidates:
        if model is Company:
            scoped[model] = model.objects.filter(pk=company.pk)
            continue
        field = next(
            (f for f in model._meta.get_fields() if getattr(f, "concrete", False) and f.name == "company"),
            None,
        )
        if field is not None and field.is_relation:
            scoped[model] = model.objects.filter(company=company)
    changed = True
    while changed:
        changed = False
        for model in candidates:
            if model in scoped:
                continue
            fks = [
                f
                for f in model._meta.get_fields()
                if getattr(f, "concrete", False) and f.is_relation and f.many_to_one and f.related_model in scoped
            ]
            if not fks:
                continue
            owners = [f for f in fks if f.remote_field.on_delete is models.CASCADE] or [
                f for f in fks if f.remote_field.on_delete is models.PROTECT
            ]
            if not owners:
                continue
            condition = models.Q()
            for f in owners:
                condition |= models.Q(**{f"{f.name}__in": scoped[f.related_model]})
            scoped[model] = model.objects.filter(condition)
            changed = True
    return scoped


def deletion_summary(company):
    """عدد صفوف الشركة التي سيمسحها التصفير (للعرض قبل التأكيد)."""
    summary = {}
    total = 0
    for model, qs in _company_scoped_querysets(company).items():
        count = qs.count()
        if count:
            summary[model._meta.label] = count
            total += count
    return {"by_model": summary, "total_rows": total}


def active_sessions_count(company):
    """عدد رموز الدخول النشطة لمستخدمي الشركة غير الطالب نفسه (معلومة)."""
    from rest_framework.authtoken.models import Token

    from core.models import User

    user_ids = User.objects.filter(company=company).values_list("pk", flat=True)
    return Token.objects.filter(user_id__in=list(user_ids)).count()


def _purge_superseded_reset_backups(company, filenames, *, keep_filename=""):
    """حذف ملفات نسخ شركة طلبات تصفير أُبطلت بطلب أحدث (كسر سابق ٢).

    الملف وفهرسه (CompanyBackup) يُحذفان معًا: بقاء الملف وحده نسخة
    مشفرة يتيمة كلمة سرها صالحة للأبد، وبقاء الفهرس وحده سجل لملف
    غير موجود. اسم يطابق نسخة الطلب الجديد لا يُمسّ (تصادم اسم
    بالثانية — بند ٢٦). فشل حذف ملف يُسجَّل ولا يُفشل الطلب الجديد.
    """
    from django.db.models import Q

    from .models import CompanyBackup, ResetRequest

    removed = 0
    folder = Path(backup_dir()) / "companies" / f"c{company.pk}"
    now = timezone.now()
    for filename in dict.fromkeys(filenames or []):
        if not filename or filename == keep_filename or filename != Path(filename).name:
            continue
        # تصادم اسم بالثانية (بند ٢٦) قد يجعل طلبًا آخر معلّقًا — أو رابط
        # نسخته ساريًا بعد تنفيذ تصفيره — يشير للاسم نفسه؛ حذف الملف
        # عندها يقطع نسخة الاسترداد الوحيدة لصاحبه. الطلبات المُبطلة
        # أُغلق رمزها ورابطها قبل النداء فلا تحمي شيئًا هنا.
        still_referenced = (
            ResetRequest.objects.filter(company_backup_filename=filename, company_backup_received_at__isnull=True)
            .filter(Q(company_backup_expires_at__gt=now) | Q(used_at__isnull=True, expires_at__gt=now))
            .exists()
        )
        if still_referenced:
            continue
        try:
            (folder / filename).unlink(missing_ok=True)
        except OSError:
            logger.warning("تعذّر حذف نسخة طلب تصفير مُبطَل: %s", filename)
            continue
        CompanyBackup.objects.filter(company=company, filename=filename).delete()
        removed += 1
    return removed


def request_reset(user):
    """الخطوة 1 من التصفير: نسخة احتياطية تلقائية أولًا، ثم رمز تأكيد.

    فشل النسخة يمنع الطلب أصلًا — التصفير لا يمسح شيئًا بلا نسخة جديدة.
    """
    from .models import ResetRequest

    assert_system_backup_admin(user, getattr(user, "company", None), action=ACTION_RESET)
    company = user.company
    if company is None:
        raise BackupError("لا توجد شركة نشطة لهذا المستخدم.")
    # النسخة التلقائية قبل أي شيء — هي ضمان عدم فقدان البيانات.
    backup = create_auto_backup(company=company)
    backup["scope"] = "full"
    # نسخة شركة للمدير غير المالك: النسخة الكاملة تحتوي كل الشركات ولا
    # ينزّلها إلا مالك التنصيب، فكان مدير الشركة يخرج من التصفير بلا
    # نسخة يستعيد منها شركته. هذه نسخة شركته وحدها (تصدير مشفّر)،
    # ويحمّلها هو بنفسه قبل التأكيد وبعده.
    company_backup = {}
    if not getattr(user, "is_superuser", False):
        try:
            record, _path = create_company_backup(company, actor=user)
        except Exception as exc:
            # النسخة الكاملة التي أُخذت للتو تصير يتيمة بلا طلب يحملها
            # (سابق ٤): تُحذف مع بصمتها بدل تراكمها مع كل محاولة فاشلة.
            try:
                orphan = safe_backup_path(backup["filename"])
                orphan.unlink(missing_ok=True)
                backup_checksum_path(orphan).unlink(missing_ok=True)
            except (BackupError, OSError, KeyError):
                logger.warning("تعذّر حذف نسخة كاملة يتيمة بعد فشل نسخة الشركة", exc_info=True)
            # تصفير بلا نسخة يستعيد منها المدير هو الخطر نفسه: يُمنع الطلب
            # برسالة واضحة بدل أن يمسح ويتركه بلا شيء.
            raise BackupError(f"تعذّر إنشاء نسخة شركتك قبل التصفير: {exc}") from exc
        company_backup = {
            "filename": record.filename,
            "size": record.size_bytes,
            "created_at": record.created_at.isoformat(),
            # تُعرض مرة واحدة في الرد ولا تُحفظ في أي مكان.
            "one_time_password": record.one_time_password,
            "password_notice": (
                "كلمة سر فك حزمة نسختك تُعرض الآن مرة واحدة — احفظها خارج البرنامج؛ بلا هذه الكلمة لا تُفتح الحزمة."
            ),
        }
    summary = deletion_summary(company)
    sessions = active_sessions_count(company)
    # طلب جديد يُبطل الطلبات السابقة المعلّقة: كل طلب يحمل نسخة شركة
    # وكلمة سر صالحة، فتركها حيّة يعني نسخة قديمة وكلمة سر تعمل بعد
    # طلب أحدث — سطح هجوم بلا داعٍ.
    token = secrets.token_urlsafe(32)
    expires_at = timezone.now() + timedelta(minutes=RESET_TOKEN_TTL_MINUTES)
    company_backup_expires_at = (
        timezone.now() + timedelta(days=RESET_COMPANY_BACKUP_TTL_DAYS) if company_backup else None
    )
    # إبطال الطلبات السابقة وإنشاء الطلب الجديد في معاملة واحدة: العرض
    # صار بلا معاملة طلب (لأجل لقطة تصدير الشركة)، فلا يبقى طلب بلا رمز
    # ولا رمز بلا طلب لو انقطع الطلب في المنتصف.
    # ملفات نسخ الطلبات السابقة غير المستخدمة كلها (لا غير المنتهية
    # فقط): تُجمع قبل الإبطال لحذفها بعده مع فهرسها، وبمعرّف شركة كل
    # طلب لأن طلبًا سابقًا قد يخص شركة أخرى غير الحالية.
    superseded = list(
        ResetRequest.objects.filter(user=user, used_at__isnull=True)
        .exclude(company_backup_filename="")
        .values_list("company_id", "company_backup_filename")
    )
    with transaction.atomic():
        ResetRequest.objects.filter(user=user, used_at__isnull=True, expires_at__gt=timezone.now()).update(
            expires_at=timezone.now(), company_backup_expires_at=timezone.now()
        )
        request_row = ResetRequest.objects.create(
            user=user,
            token_hash=_hash_token(token),
            company_name=company.name,
            company_id=company.pk,
            backup_filename=backup["filename"],
            backup_size=backup["size"],
            backup_created_at=timezone.now(),
            company_backup_filename=company_backup.get("filename", ""),
            company_backup_expires_at=company_backup_expires_at,
            expires_at=expires_at,
        )
    # حذف ملف وفهرس كل نسخة مُبطلة عبر المساعد (يحمي اسمًا ما زال
    # مرجعيًا لطلب حي)، مجمّعًا بشركة كل طلب سابق.
    from collections import defaultdict

    from core.models import Company

    by_company = defaultdict(list)
    for old_company_id, old_filename in superseded:
        if old_company_id and old_filename:
            by_company[old_company_id].append(old_filename)
    superseded_removed = 0
    for old_company_id, filenames in by_company.items():
        owner = company if old_company_id == company.pk else Company.objects.filter(pk=old_company_id).first()
        if owner is None:
            continue
        superseded_removed += _purge_superseded_reset_backups(
            owner, filenames, keep_filename=company_backup.get("filename", "")
        )
    # رابط نسخة الشركة يحمل معرّف الطلب: الحارس في الواجهة يتحقق أن الطالب
    # صاحب الطلب، ويخدم الملف من مجلد شركته وحده.
    if company_backup:
        company_backup["download_url"] = f"/backup/reset/{request_row.pk}/company-backup/"
        # مدة الرابط منفصلة عن مدة الرمز: الرمز 10 دقائق للتأكيد، والرابط
        # أيام لتنزيل نسخة يستعيد منها المدير بعد المسح.
        company_backup["expires_at"] = company_backup_expires_at.isoformat()
        company_backup["expires_in_days"] = RESET_COMPANY_BACKUP_TTL_DAYS
    return {
        "token": token,
        "company_name": company.name,
        "company_id": company.pk,
        "backup": backup,
        "company_backup": company_backup or None,
        "counts": summary,
        "superseded_company_backups_removed": superseded_removed,
        "active_sessions": sessions,
        "expires_at": expires_at.isoformat(),
        "expires_in_minutes": RESET_TOKEN_TTL_MINUTES,
    }


def _wipe_order(models):
    """ترتيب نماذج المسح: الأبناء (التي تشير لغيرها) قبل الآباء.

    جامع الحذف في Django يرفض PROTECT إن جُمع الأب قبل الابن (مثال:
    TaxTable قبل TaxTableVersion)، لذلك نرتّب طوبولوجيًا حسب المفاتيح
    الخارجية داخل مجموعة المسح نفسها.
    """
    models = list(models)
    model_set = set(models)
    parents = {}
    for model in models:
        refs = set()
        for field in model._meta.get_fields():
            if field.is_relation and field.many_to_one:
                related = field.related_model
                if related in model_set and related is not model:
                    refs.add(related)
        parents[model] = refs
    ordered, seen, visiting = [], set(), set()

    def visit(model):
        if model in seen or model in visiting:
            return
        visiting.add(model)
        for other in models:
            if model in parents[other]:
                visit(other)
        visiting.discard(model)
        seen.add(model)
        ordered.append(model)

    for model in models:
        visit(model)
    return ordered


def _detach_audit_references(company, other_user_ids):
    """يفصل سجل التدقيق عن الصفوف التي ستُحذف، بلا حذف أي سجل.

    السجل يبقى دليلًا (قرار موثّق)، لكن مراجعه إلى الشركة والفروع
    والمستخدمين المحذوفين تُفرَّغ، وإلا فشل الحذف نفسه على مفتاح خارجي.

    الفرع يُفصل **بمعرّفه** لا بشركة الحدث: حدث تدقيقي قد يكون بلا شركة
    (company=NULL) وفرعه فرع هذه الشركة، لأن تسجيل التدقيق يأخذ الفرع من
    الفاعل حين لا تُمرَّر شركة.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE audit_auditlog SET branch_id = NULL "
            "WHERE branch_id IN (SELECT id FROM core_branch WHERE company_id = %s)",
            [company.pk],
        )
        cursor.execute(
            "UPDATE audit_auditlog SET company_id = NULL WHERE company_id = %s",
            [company.pk],
        )
        if other_user_ids:
            # نسبة الحدث إلى فاعله تبقى لمن بقي من المستخدمين (من طلب
            # التصفير)؛ المحذوفون فقط يُفصلون.
            cursor.execute(
                "UPDATE audit_auditlog SET user_id = NULL WHERE user_id = ANY(%s)",
                [other_user_ids],
            )
        # الفرع نفسه يُحذف: يُفرَّغ من كل حساب يشير إليه — لا حسابات هذه
        # الشركة وحدها، فقد يكون حساب خارجها (مشرف عام) فرعه من فروعها.
        cursor.execute(
            "UPDATE core_user SET branch_id = NULL "
            "WHERE branch_id IN (SELECT id FROM core_branch WHERE company_id = %s)",
            [company.pk],
        )


def company_media_names(company):
    """أسماء كل ملفات الشركة في التخزين — **قبل** حذف صفوفها (بند ١٣١).

    ملفات المرفقات تُحذف بإشارة `post_delete` عند حذف صفها، لكن حقول
    ملفات أخرى (شعار الشركة، إيصالات الإضافات اللوجستية) لا إشارة لها:
    تبقى على القرص بعد «التصفير». تُجمع هنا من كل حقل ملف في أي موديل
    مربوط بشركة، فالتصفير يشملها كلها.
    """
    names = set()
    logo = getattr(company, "logo", None)
    if logo and getattr(logo, "name", ""):
        names.add(logo.name)
    # بند ٤٣: الجمع عبر خريطة نطاق الشركة كاملة (نفس ما يمسحه
    # التصفير)، لا الموديلات ذات حقل company المباشر فقط — ملف موديل
    # مربوط بمسار غير مباشر (بند تابع لرأس) كان يبقى على القرص بعد
    # «التصفير» إن لم يقع تحت بادئة المرفقات.
    for model, queryset in _company_scoped_querysets(company).items():
        file_fields = [
            field for field in model._meta.concrete_fields if field.get_internal_type() in {"FileField", "ImageField"}
        ]
        if not file_fields:
            continue
        try:
            rows = queryset.values_list(*[field.attname for field in file_fields])
            for row in rows:
                for value in row:
                    if value:
                        names.add(value)
        except Exception:  # noqa: BLE001 — موديل بلا عمود ملف فعلي
            continue
    return names


def purge_media_files(names):
    """يحذف أسماء ملفات من التخزين. يعيد عدد ما حُذف فعلًا."""
    from django.core.files.storage import default_storage

    removed = 0
    for name in sorted(names):
        try:
            if default_storage.exists(name):
                default_storage.delete(name)
                removed += 1
        except OSError:
            logger.warning("تعذّر حذف ملف للشركة: %s", name)
    return removed


def company_media_files(company_id):
    """ملفات مرفقات الشركة الباقية تحت بادئتها (يتامى بلا صف)."""
    from django.core.files.storage import default_storage

    prefix = f"attachments/{company_id}/"
    found = []
    try:
        directories, files = default_storage.listdir(prefix)
    except (NotImplementedError, FileNotFoundError, OSError):
        return found
    found.extend(prefix + name for name in files)
    for directory in directories:
        found.extend(company_media_files_under(default_storage, prefix + directory + "/"))
    return found


def company_media_files_under(storage, prefix):
    """ملفات تحت بادئة معيّنة."""
    found = []
    try:
        directories, files = storage.listdir(prefix)
    except (NotImplementedError, FileNotFoundError, OSError):
        return found
    found.extend(prefix + name for name in files)
    for directory in directories:
        found.extend(company_media_files_under(storage, prefix + directory + "/"))
    return found


def purge_company_media(company_id, names=()):
    """يحذف ملفات الشركة: المعلومة قبل الحذف + يتامى مجلد المرفقات."""
    removed = purge_media_files(names)
    removed += purge_media_files(company_media_files(company_id))
    if removed:
        logger.warning("حُذفت %s ملفات للشركة %s بعد التصفير", removed, company_id)
    return removed


def perform_wipe(company, *, actor):
    """مسح بيانات شركة واحدة فقط في معاملة واحدة.

    بيانات الشركات الأخرى لا تُمسّ، وسجل التدقيق لا يُمحى: صفوفه
    تُفصل عن الشركة المحذوفة (company=NULL) وتبقى بفعلها وفاعلها
    وبيانها وتفاصيلها — ومنها حدث التصفير نفسه. ويعيد البرنامج إلى حالة
    جديدة فعلًا: مستخدمو الشركة (عدا من طلب التصفير) يُحذفون، وتُحذف
    جلساتهم ورموز دخولهم وأجهزتهم وتحديات مصادقتهم الثنائية. يعيد ملخص
    ما حُذف.

    actor: من طلب المسح. إلزامي عن قصد: مسح كل بيانات شركة إجراء
    إداري على مستوى الشركة لا على مستوى فرع، فلا يُسمح به لدور مقيّد بفرع.
    """
    from rest_framework.authtoken.models import Token

    from core.models import MfaChallenge, MfaDevice, User
    from core.session_auth import revoke_sessions_for_users

    assert_system_backup_admin(actor, company, action=ACTION_RESET)

    scoped = _company_scoped_querysets(company)
    counts = {model._meta.label: qs.count() for model, qs in scoped.items()}
    # حسابات الشركة قبل المسح: حذف صف الشركة يجعل company على مستخدميها
    # NULL (SET_NULL)، فلا يمكن تعدادهم بعده.
    # المعرّف قبل أي حذف: بعد حذف صف الشركة يصبح `company.pk` بلا قيمة،
    # ومسار ملفاتها في التخزين يعتمد عليه.
    company_id = company.pk
    # أسماء الملفات قبل أي حذف: بعضها (الشعار، إيصالات الإضافات) لا إشارة
    # تحذف ملفه مع صفّه.
    media_names = company_media_names(company)
    company_user_ids = list(User.objects.filter(company=company).values_list("pk", flat=True))
    other_user_ids = [pk for pk in company_user_ids if pk != getattr(actor, "pk", None)]
    with transaction.atomic():
        # فصل سجل التدقيق عن كل صف سيُحذف: الشركة، وفروعها، ومستخدموها
        # (عدا من طلب التصفير). السجل نفسه لا يُمحى — قرار موثّق أن الدليل
        # يبقى — لكن مفاتيحه الخارجية إلى صفوف محذوفة كانت تكسر الحذف
        # نفسه: تصفير شركة فيها أي حدث تدقيق على فرع كان يفشل بالكامل
        # بـ«update or delete on core_branch violates foreign key
        # audit_auditlog.branch_id»، فلا يستطيع العميل تصفير شركته أصلًا.
        _detach_audit_references(company, other_user_ids)
        # حذف كل نموذج على حدة بالترتيب الطوبولوجي (الأبناء قبل الآباء):
        # جامع واحد لكل النماذج يفشل على PROTECT (مثل TaxTableVersion →
        # TaxTable) لأن الصفوف المحذوفة بسرعة لا تدخل مجموعة الجامع،
        # بينما الحذف المنفصل يجد قاعدة لم يعد فيها أي صف يشير للهدف.
        order = _wipe_order(list(scoped))
        # الفروع والشركة آخرًا دائمًا: حذف مستند أثناء التصفير قد يسجّل
        # حدث تدقيق على فرع الشركة (سجلات التدقيق تُكتب من إشارات
        # الموديلات)، وحدث كهذا بعد الفصل الأول كان يُعيد المرجع إلى فرع
        # سيُحذف. الفصل يُعاد قبل حذف الفرع، فيغطي ما كُتب في المنتصف.
        tail = [model for model in order if model._meta.db_table in {"core_branch", "core_company"}]
        for model in [item for item in order if item not in tail]:
            scoped[model].delete()
        _detach_audit_references(company, other_user_ids)
        for model in tail:
            scoped[model].delete()
        # الحسابات والجلسات والرموز والمصادقة الثنائية: التصفير يعيد البرنامج
        # إلى حالة جديدة، فلا يبقى مستخدم شركة يدخل بحساب قديم، ولا جلسة
        # مفتوحة، ولا رمز API صالح، ولا جهاز مصادقة ثنائية. يبقى حساب من
        # طلب التصفير وحده (ليدخل من جديد بكلمة مروره) — بلا جلسات ولا رموز
        # ولا أجهزة، فيُطلب منه تسجيل المصادقة الثنائية من جديد.
        # إعادة الفصل قبل حذف الحسابات: أي حدث تدقيق كُتب أثناء المسح
        # لمن سيُحذف من المستخدمين يُفصل هنا أيضًا.
        _detach_audit_references(company, other_user_ids)
        Token.objects.filter(user_id__in=company_user_ids).delete()
        revoke_sessions_for_users(company_user_ids)
        MfaDevice.objects.filter(user_id__in=company_user_ids).delete()
        MfaChallenge.objects.filter(user_id__in=company_user_ids).delete()
        if other_user_ids:
            User.objects.filter(pk__in=other_user_ids).delete()
    remaining = {
        model._meta.label: qs.count() for model, qs in _company_scoped_querysets(company).items() if qs.count()
    }
    # الملفات بعد الصفوف: الحذف من التخزين لا يتراجع، فلا يُنفَّذ إلا بعد
    # نجاح معاملة المسح (بند ١٣١).
    media_purge_error = ""
    try:
        media_files_deleted = purge_company_media(company_id, media_names)
    except Exception as exc:  # noqa: BLE001 — المسح تم؛ لا نُفشل الطلب بعده
        # الملفات تُحذف بعد نجاح المعاملة: فشل الحذف لا يلغي تصفيرًا تم،
        # ويُبلَّغ صراحةً بدل خطأ ٥٠٠ يعيد المستخدم التصفير كله.
        logger.warning("تعذّر حذف ملفات الشركة بعد التصفير", exc_info=True)
        media_files_deleted = 0
        media_purge_error = str(exc)
    return {
        "deleted": counts,
        "total_deleted": sum(counts.values()),
        "remaining": remaining,
        "users_deleted": len(other_user_ids),
        "users_kept": User.objects.count(),
        "media_files_deleted": media_files_deleted,
        "media_purge_error": media_purge_error,
    }


def _assert_reset_backups_present(req):
    """النسخ التي يعتمد عليها طلب التصفير موجودة وسليمة لحظة المسح.

    النسخة التلقائية تُكتب لحظة الطلب، لكن التقليم (أو حذف يدوي) قد
    يزيلها قبل التأكيد — فيُمسح البرنامج بلا نسخة يستعيد منها أحد. الفحص
    يشمل الحجم المسجّل والبصمة (ملف .sha256 بجوار النسخة) ونسخة الشركة
    إن كانت للطلب واحدة، ويحدث داخل معاملة المسح قبل أي حذف.
    """
    filename = str(req.backup_filename or "")
    if not filename or filename != Path(filename).name:
        raise BackupError("طلب التصفير لا يحمل اسم نسخة صالحًا — اطلب تصفيرًا جديدًا.")
    path = safe_backup_path(filename)
    if not path.is_file():
        raise BackupError(
            "نسخة الطلب الاحتياطية لم تعد موجودة على السيرفر — لم يُمسح شيء. اطلب تصفيرًا جديدًا يأخذ نسخة جديدة."
        )
    if req.backup_size and path.stat().st_size != req.backup_size:
        raise BackupError("حجم نسخة الطلب تغيّر بعد إنشائها — لم يُمسح شيء. اطلب تصفيرًا جديدًا.")
    # بصمة مسجّلة بجوار النسخة: ملف تغيّر بعد كتابته يُرفض قبل المسح لا بعده.
    assert_backup_checksum(path)
    company_copy = str(req.company_backup_filename or "")
    if not company_copy:
        return
    if company_copy != Path(company_copy).name or not req.company_id:
        raise BackupError("اسم ملف نسخة الشركة في الطلب غير صالح — لم يُمسح شيء.")
    company_path = backup_dir() / "companies" / f"c{req.company_id}" / company_copy
    if not company_path.is_file():
        raise BackupError("نسخة شركتك التي أُخذت مع الطلب لم تعد موجودة على السيرفر — لم يُمسح شيء. اطلب تصفيرًا جديدًا.")


def confirm_reset(user, token, password, confirmation, *, company_backup_acknowledged=False):
    """الخطوة 2 من التصفير: رمز + كلمة سر المدير + كتابة اسم الشركة.

    الترتيب: الرمز، ثم كلمة السر، ثم الاسم، ثم المسح. أي خطأ يرفض
    التصفير دون مسح أي صف.

    طلب يحمل نسخة شركة للمدير (غير المشرف) لا يُمسح إلا بتأكيد صريح
    أنه نزّل النسخة وحفظ كلمة سرها المعروضة مرة واحدة (بند ٢٥): كان
    المدير يؤكّد ثم يكتشف ضياع كلمة السر فيملك ملفًا لا يُفتح وشركة
    ممسوحة. التأكيد علم صريح من الشاشة، لا استنتاج من تنزيل مسجّل
    وحده (التنزيل لا يثبت حفظ كلمة السر).
    """
    from .models import ResetRequest

    assert_system_backup_admin(user, getattr(user, "company", None), action=ACTION_RESET)

    # كل شيء في معاملة واحدة تبدأ بقفل سجل الطلب: طلبان متزامنان بنفس
    # الرمز يتسلسلان على الصف، فالثاني ينتظر حتى تثبت الأولى (أو تتراجع)
    # ثم يعيد قراءة الحالة فيجد الرمز مستخدمًا فيُرفض — لا مسح مكررًا.
    # والحجز (used_at) يحدث قبل المسح داخل المعاملة نفسها، فأي فشل في
    # المسح يتراجع بالحجز والمسح معًا ويبقى الرمز صالحًا للمحاولة.
    with transaction.atomic():
        req = (
            ResetRequest.objects.select_for_update()
            .filter(
                token_hash=_hash_token(token or ""),
                user=user,
            )
            .first()
        )
        if req is None:
            raise BackupError("رمز التصفير غير صحيح.")
        if user.company_id is None or req.company_id != user.company_id:
            raise BackupError("رمز التصفير لا يخص شركة هذا المستخدم.")
        if req.used_at is not None:
            raise BackupError("رمز التصفير مستخدم من قبل — اطلب رمزًا جديدًا.")
        if timezone.now() > req.expires_at:
            raise BackupError("انتهت صلاحية رمز التصفير (10 دقائق) — اطلب رمزًا جديدًا.")
        if not user.check_password(password or ""):
            raise BackupError("كلمة سر مدير الشركة غير صحيحة.")
        if (confirmation or "").strip() != req.company_name:
            raise BackupError("اسم الشركة المكتوب غير مطابق لاسم الشركة.")
        if req.company_backup_filename and not company_backup_acknowledged:
            raise BackupError(
                "لم يُؤكَّد حفظ نسخة شركتك وكلمة سرها — نزّل نسخة الشركة واحفظ كلمة سر فكّها "
                "(تُعرض مرة واحدة) خارج البرنامج، ثم علّم على تأكيد الحفظ وأعد التأكيد. لم يُمسح شيء."
            )
        # النسخة التي يعتمد عليها الطلب تُفحص لحظة المسح لا لحظة الطلب:
        # تقليم النسخ التلقائية (أو حذف يدوي) قد يزيلها فيبقى المسح بلا
        # نسخة يستعيد منها أحد — وهذا أسوأ من رفض التصفير. الفحص داخل
        # المعاملة قبل أي حذف.
        _assert_reset_backups_present(req)
        # حجز ذري للاستخدام مرة واحدة قبل المسح: التحديث المشروط لا
        # ينجح إلا إن كان الرمز ما زال غير مستخدم لحظة الحجز.
        reserved = ResetRequest.objects.filter(pk=req.pk, used_at__isnull=True).update(used_at=timezone.now())
        if reserved != 1:
            raise BackupError("رمز التصفير مستخدم من قبل — اطلب رمزًا جديدًا.")
        company = user.company
        # قفل الصيانة العام (حصري): تصفير أثناء استعادة أو نسخة كاملة
        # يمسح صفوفًا في قاعدة يجري تبديلها أو تُقرأ لنسخة.
        with maintenance_lock():
            # تسجيل الحدث قبل المسح — سجل التدقيق لا يُمحى بالتصفير،
            # فيبقى حدث التصفير نفسه دليلًا بعد حذف الشركة.
            log_action(
                user=user,
                company=company,
                action="reset",
                resource_type="reset",
                label=f"تصفير البرنامج — {req.company_name}",
                details={
                    "backup_filename": req.backup_filename,
                    "backup_size": req.backup_size,
                    "company_id": req.company_id,
                    # لماذا: طلب تصفير مؤكَّد بكلمة سر مدير الشركة وكتابة اسمها.
                    "reason": "تصفير مؤكَّد بكلمة سر المدير وكتابة اسم الشركة",
                    "company_backup_filename": req.company_backup_filename,
                    "company_backup_acknowledged": bool(company_backup_acknowledged),
                },
            )
            summary = perform_wipe(company, actor=user)
    summary["backup"] = {
        "filename": req.backup_filename,
        "size": req.backup_size,
        "download_url": f"/backup/auto/{req.backup_filename}/",
    }
    if req.company_backup_filename:
        # نسخة شركة المدير: تبقى على القرص بعد المسح (المسح يزيل الفهرس
        # لا الملف)، وتُحمَّل من مسار الطلب نفسه.
        summary["company_backup"] = {
            "filename": req.company_backup_filename,
            "download_url": f"/backup/reset/{req.pk}/company-backup/",
        }
    summary["company_name"] = req.company_name
    return summary


# ---------------------------------------------------- نسخ الشركات المفردة


def company_backup_root(company):
    """مجلد نسخ شركة واحدة — خارج مجلد البرنامج، تحت مجلد النسخ المعروف."""
    root = Path(backup_dir()) / "companies" / f"c{company.pk}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def create_company_backup(company, *, actor=None, prefix="erp-v3-company", password=None):
    """تصدير شركة وحفظ الملف في مجلدها، مع صف فهرس في CompanyBackup.

    الملف يُكتب في مجلد الشركة وحدها، والفهرس يحمل بصمته وحجمه وعدد
    صفوفه. أي فشل أثناء التصدير يُسجَّل صفًّا فاشلًا (بلا ملف) حتى يراه
    مالك النسخة في الشاشة، ثم يُرفع الخطأ للمستدعي.
    """
    from . import company_export
    from .models import CompanyBackup

    stamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
    folder = company_backup_root(company)
    # بند 26 (جزئي): رمز عشوائي — نسختان في الثانية نفسها كانتا تكتبان
    # على المسار نفسه فتمحو الثانية الأولى وبصمتان لسجلين.
    # لاحقة عشوائية (بند ٢٦): الاسم بالثانية وحدها كان يجعل نسختين في
    # ثانية واحدة تكتب الثانية فوق الأولى وبصمتين لسجلين.

    path = folder / f"{prefix}-c{company.pk}-{stamp}-{secrets.token_hex(4)}.zip.enc"
    # كلمة السر: من المشغّل إن أعطاها، وإلا تُولَّد هنا وتُعرض مرة واحدة في
    # الرد ولا تُحفظ في أي مكان (لا في الفهرس ولا في السجل ولا في الاسم).
    one_time_password = ""
    if not password:
        password = secrets.token_urlsafe(18)
        one_time_password = password
    write_backup_progress("export", started_at=time.time(), kind="company")
    try:
        manifest = company_export.export_company(company, path, password=password)
    except Exception as exc:
        write_backup_progress("failed", kind="company", detail=str(exc)[:200])
        CompanyBackup.objects.create(
            company=company,
            filename=path.name,
            status=CompanyBackup.STATUS_FAILED,
            error=str(exc)[:2000],
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        raise
    record = CompanyBackup.objects.create(
        company=company,
        filename=path.name,
        size_bytes=path.stat().st_size,
        sha256=company_export.sha256_file(path),
        rows_count=manifest["counts"]["rows"],
        files_count=manifest["counts"]["files"],
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    log_action(
        user=actor if getattr(actor, "pk", None) else None,
        company=company,
        action=ACTION_DOWNLOAD,
        resource_type="backup",
        object_id=record.pk,
        label=f"نسخة شركة: {record.filename}",
        details={"rows": record.rows_count, "files": record.files_count, "size": record.size_bytes},
    )
    write_backup_progress("done", kind="company", filename=path.name)
    try:
        prune_company_backups(company, protect=record)
    except Exception:
        logger.warning("تعذّر تقليم نسخ الشركة القديمة", exc_info=True)
    # كلمة السر المولّدة تُعرض مرة واحدة في الرد، ولا تُحفظ في أي مكان.
    record.one_time_password = one_time_password
    return record, path


def _pending_reset_company_backups(company=None):
    """أسماء نسخ شركة يعتمد عليها طلب تصفير معلّق أو رابط تنزيل حي."""
    from django.db.models import Q

    from .models import ResetRequest

    now = timezone.now()
    qs = ResetRequest.objects.filter(
        Q(used_at__isnull=True, expires_at__gt=now) | Q(company_backup_expires_at__gt=now)
    ).exclude(company_backup_filename="")
    if company is not None:
        qs = qs.filter(company_id=company.pk)
    return set(qs.values_list("company_backup_filename", flat=True))


def delete_company_backup(record, *, actor=None):
    """حذف نسخة شركة واحدة (ملف + بصمة + سجل) مع تدقيق قبل الحذف.

    نسخة يعتمد عليها طلب تصفير معلّق/رابط حي محمية، وآخر نسخة سليمة
    لا تُحذف — أنشئ أحدث أولًا.
    """
    from .models import CompanyBackup

    if record.filename in _pending_reset_company_backups(record.company):
        raise BackupError("هذه النسخة يعتمد عليها طلب تصفير معلّق — لا تُحذف قبل حسمه.")
    if record.status == CompanyBackup.STATUS_OK:
        newer = (
            CompanyBackup.objects.filter(company_id=record.company_id, status=CompanyBackup.STATUS_OK)
            .exclude(pk=record.pk)
            .exists()
        )
        if not newer:
            raise BackupError("لا تُحذف آخر نسخة شركة سليمة — أنشئ نسخة أحدث أولًا.")
    folder = company_backup_root(record.company)
    path = (folder / record.filename).resolve()
    if path.parent != folder.resolve():
        raise BackupError("مسار ملف النسخة خارج مجلد الشركة — رُفض الحذف.")
    log_action(
        user=actor if getattr(actor, "pk", None) else None,
        company=record.company,
        action="delete",
        resource_type="company_backup",
        object_id=record.pk,
        label=record.filename,
        details={"filename": record.filename, "status": record.status, "size": record.size_bytes},
    )
    try:
        path.unlink(missing_ok=True)
        backup_checksum_path(path).unlink(missing_ok=True)
    except OSError as exc:
        raise BackupError(f"تعذّر حذف ملف نسخة الشركة: {exc}") from exc
    record.delete()
    return True


def prune_company_backups(company, keep=None, protect=None):
    """احتفاظ بأحدث `keep` نسخة شركة ناجحة؛ الأقدم يُحذف ملفًا وسجلًا.

    المحمية بطلب تصفير معلّق ونسخة `protect` الحالية والأحدث دائمًا
    خارج الحذف، والفاشلة تُقلَّم بنفس العدد حتى لا يتراكم فهرسها.
    """
    from .models import CompanyBackup

    if keep is None:
        keep = getattr(settings, "BACKUP_COMPANY_KEEP", None) or getattr(
            settings, "COMPANY_BACKUP_KEEP", COMPANY_BACKUP_KEEP
        )
    keep = max(1, int(keep or 0))
    protected = _pending_reset_company_backups(company)
    removed = 0
    folder = company_backup_root(company)
    for status in (CompanyBackup.STATUS_OK, CompanyBackup.STATUS_FAILED):
        records = list(CompanyBackup.objects.filter(company=company, status=status).order_by("-created_at", "-id"))
        survivors = {record.pk for record in records[:keep]}
        if protect is not None:
            survivors.add(protect.pk)
        for record in records:
            if record.pk in survivors or record.filename in protected:
                continue
            path = (folder / record.filename).resolve()
            if path.parent != folder.resolve():
                continue
            try:
                path.unlink(missing_ok=True)
                backup_checksum_path(path).unlink(missing_ok=True)
            except OSError:
                logger.warning("تعذّر حذف نسخة شركة قديمة: %s", record.filename, exc_info=True)
                continue
            record.delete()
            removed += 1
    return removed


def company_backup_file(record):
    """مسار ملف النسخة المحفوظ لصف فهرس (بلا الخروج عن مجلد الشركة)."""
    folder = company_backup_root(record.company)
    path = (folder / record.filename).resolve()
    if folder.resolve() not in path.parents:
        raise BackupError("مسار ملف النسخة خارج مجلد الشركة.")
    if not path.exists():
        raise BackupError("ملف النسخة غير موجود على الخادم (رُبما حُذف من القرص).")
    return path
