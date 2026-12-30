"""واجهات النسخ الاحتياطي والاستعادة والتصفير — إدارة فقط.

كل الإجراءات هنا تتطلب صلاحية backup:manage (دور المدير)، عدا العرض
الذي يتطلب backup:view. والعمليات التي تتجاوز الفرع بطبيعتها — تحميل
نسخة كاملة، استعادتها، التصفير، وجهة النسخة الثانية، وجداول النسخ —
تتطلب فوق ذلك صلاحية إدارية على مستوى الشركة كلها (دور عام غير مقيّد
بفرع أو core:branch_all)، فلا ينفّذها حاملُ دور فرعي ولو ملك
backup:manage.

الاستعادة تستبدل قاعدة البيانات كلها (كل الشركات)، فتحتاج فوق ذلك
مشرفًا عامًا (superuser) ولا تتم إلا على خطوتين: رفع الملف ورمز تأكيد،
ثم كلمة السر واسم القاعدة. والتصفير مقيّد بشركة الطالب وحدها ولا يمسّ
شركة أخرى ولا يمحو سجل التدقيق.
"""

import os
import re
import shutil
import tempfile
from pathlib import Path

from django.db import transaction
from django.http import FileResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import log_action
from core.permissions import CompanyScopedMixin, company_from_request
from permissions.permissions import ModulePermission
from permissions.services import permission_is_company_wide

from . import services
from .models import BackupRun, BackupSchedule, CompanyBackup
from .serializers import BackupRunSerializer, BackupScheduleSerializer, CompanyBackupSerializer
from .services import ACTION_DOWNLOAD, ACTION_RESTORE, BackupError, backup_dir, is_test_database, safe_backup_path

# اسم ملف نسخة محفوظة: معرّف الشركة (c<id>) اختياري لأن الملفات القديمة
# سابقة له، والملكية تُتحقق من السجل على أي حال.
SAFE_FILENAME = re.compile(r"^erp-v3-(auto-|scheduled-)?backup-(c\d+-)?\d{8}_\d{6}(_\d{6}-[0-9a-f]{8})?\.dump$")


class _TempFileResponse(FileResponse):
    """استجابة ملف من مجلد مؤقت خاص، تحذفه كله عند إغلاق الاستجابة.

    الملف المشفر يُكتب في مجلد 0700 بملف 0600، ويُحذف المجلد بعد أن
    يقرأه العميل — لا تبقى نسخة كاملة في مجلد النظام بعد التنزيل.
    """

    def __init__(self, *args, temp_dir, **kwargs):
        self._temp_dir = Path(temp_dir)
        super().__init__(*args, **kwargs)

    def close(self):
        try:
            super().close()
        finally:
            shutil.rmtree(self._temp_dir, ignore_errors=True)


def _admin_company(request):
    """شركة المدير — لسجل التدقيق فقط (قد تكون None بعد التصفير)."""
    return getattr(request.user, "company", None)


class SystemBackupAdmin(BasePermission):
    """حارس العمليات الإدارية للنسخ: دور عام على مستوى الشركة لا فرع.

    backup:manage وحدها لا تكفي: دور فرعي يحملها يقدر على تنزيل قاعدة
    البيانات كاملة أو استعادتها أو تصفير الشركة، وكلها تتجاوز فرعه بكثير.
    الرفض برسالة عربية تذكر السبب وما ينقص المستخدم.
    """

    message = services.system_admin_message("هذا الإجراء")

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        if permission_is_company_wide(user, company_from_request(request), "backup", "manage"):
            return True
        # رسالة الرفض تُخصّص حسب العملية المطلوبة (تنزيل/استعادة/تصفير...).
        self.message = getattr(view, "system_admin_denied_message", self.__class__.message)
        return False


class SystemSuperuserOnly(BasePermission):
    """نسخة قاعدة البيانات كاملة: المشرف العام وحده.

    الملف يحتوي بيانات كل الشركات (pg_dump للقاعدة كلها)، فلا ينزل لمدير
    شركة واحدة مهما كان دوره عامًا على شركته: مدير شركة A كان ينزّل قاعدة
    فيها بيانات شركة B. نسخة الشركة وحدها تحتاج مسار تصدير مقيّد بالشركة،
    وهو غير هذا التنزيل.
    """

    message = (
        "نسخة قاعدة البيانات الكاملة تحتوي بيانات كل الشركات — تنزيلها للمشرف العام "
        "(مالك السيرفر) وحده. لنسخة شركتك استخدم تقارير التصدير الخاصة بالشركة."
    )

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and user.is_superuser)


class _BackupBase(APIView):
    permission_classes = [IsAuthenticated, ModulePermission]
    required_permission = ("backup", "manage")


class _SystemBackupBase(_BackupBase):
    """عمليات تتجاوز الفرع: backup:manage + صلاحية إدارية على مستوى الشركة."""

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin]


class BackupStatusView(_BackupBase):
    """معلومات النسخ: قاعدة البيانات وحجمها وتوافر أدوات pg_dump."""

    required_permission = ("backup", "view")

    def get(self, request):
        s = services.db_settings()
        # قائمة النسخ التلقائية (وملفاتها الكاملة) للمدير فقط — المشاهد
        # يرى معلومات القاعدة دون روابط تنزيل.
        from permissions.services import user_has_permission

        can_manage = user_has_permission(
            request.user,
            _admin_company(request),
            "backup",
            "manage",
        )
        # اسم قاعدة البيانات والمضيف بيانات بنية داخلية لا يحتاجها من لا
        # يدير النسخ — تُعرض لمن يملك backup:manage على مستوى الشركة فقط.
        company_wide = can_manage and permission_is_company_wide(
            request.user, _admin_company(request), "backup", "manage"
        )
        # حجم القاعدة وأدوات pg_dump بيانات بنية داخلية (حجم قاعدة كل
        # الشركات وما هو مثبَّت على السيرفر) — تُعرض لمدير النسخ على مستوى
        # الشركة وحده، لا لدور فرعي حمل backup:view.
        infrastructure = (
            {
                "database": s["NAME"],
                "host": s["HOST"],
                "size_bytes": services.database_size_bytes(),
                "pg_tools": services.pg_tools_available(),
            }
            if company_wide
            else {}
        )
        return Response(
            {
                **infrastructure,
                # هل يملك الطالب الصلاحية الإدارية على مستوى الشركة؟ (تنزيل
                # نسخة كاملة / استعادة / تصفير) — الواجهة تخفي بها الأزرار
                # وتشرح الرفض لدور فرعي قبل أن يجرّبه.
                "system_admin": can_manage
                and permission_is_company_wide(request.user, _admin_company(request), "backup", "manage"),
                # جرد النسخ (أسماء ملفات وأحجام وروابط) وإعدادات الوجهة
                # الثانية وحالة المجدول بيانات إدارة: لمدير النسخ على مستوى
                # الشركة وحده، لا لدور فرعي حمل backup:manage (16/12 بند 4/8).
                "auto_backups": (
                    services.list_auto_backups(
                        company=_admin_company(request),
                        include_untagged=bool(getattr(request.user, "is_superuser", False)),
                    )
                    if company_wide
                    else []
                ),
                # مؤشر التقدم: شاشة النسخ تقرأه فتعرف أن العملية ما زالت
                # شغالة بدل ما تقف ساكتة ثم تبدأ نسخة ثانية. اسم ملف
                # النسخة وتفاصيلها بيانات إدارة (حزمة ٥٢): لمدير النسخ
                # على مستوى الشركة وحده، وحامل backup:view الفرعي يرى
                # أن عملية جارية فقط.
                "progress": (
                    services.read_backup_progress()
                    if company_wide
                    else {
                        key: value
                        for key, value in services.read_backup_progress().items()
                        if key not in {"filename", "detail"}
                    }
                ),
                "secondary": _secondary_payload(request) if company_wide else None,
                # الوجهة الخارجية والإشعارات: حالتها فقط (بلا أسرار) ليعرف
                # مدير النسخ من الشاشة أن الرفع الخارجي أو الإشعار معطّل.
                "remote": _remote_state(request) if company_wide else None,
                "notify": _notify_state(request) if company_wide else None,
                "scheduler": services.scheduler_status(_admin_company(request)) if company_wide else None,
                # ماذا ستحتوي النسخة القادمة وما سيبقى خارجها (مرفقات،
                # مفاتيح، ترخيص) — مع تحذير صريح لو ناقصة. المسارات
                # (MEDIA_ROOT/ملف الترخيص) لمدير النسخ على مستوى الشركة وحده.
                "package": services.package_snapshot(include_paths=company_wide) if company_wide else None,
            }
        )


def _remote_state(request):
    from . import remote as remote_module

    return remote_module.remote_payload(services.read_backup_settings(_admin_company(request)))


def _notify_state(request):
    from . import alerting

    return alerting.notify_payload(services.read_backup_settings(_admin_company(request)))


def _secondary_payload(request):
    settings_obj = services.read_backup_settings(_admin_company(request))
    if settings_obj is None:
        return None
    return {
        "secondary_dir": settings_obj.secondary_dir,
        "root": services.secondary_root(),
        "root_configured": bool(services.secondary_root()),
        "warning": services.secondary_drive_warning(settings_obj.secondary_dir),
        "last_status": settings_obj.last_secondary_status,
        "last_error": settings_obj.last_secondary_error,
        "last_at": settings_obj.last_secondary_at.isoformat() if settings_obj.last_secondary_at else None,
    }


SECRET_PLACEHOLDER = "********"


def _settings_payload(request):
    """إعدادات النسخ كاملة: الوجهة الثانية + الوجهة الخارجية + الإشعارات.

    الشكل مسطّح للوجهة الثانية كما كان (الشاشة القائمة تقرأ secondary_dir
    وحقول الحالة مباشرة)، والوجهة الخارجية والإشعارات تحت مفتاحين
    مستقلين. لا يُعاد أي سر: كلمة سر SMTP وسر webhook يظهران كـ«مضبوط».
    """
    from . import alerting
    from . import remote as remote_module

    company = _admin_company(request)
    settings_obj = services.read_backup_settings(company)
    payload = _secondary_payload(request) or {
        "secondary_dir": "",
        "root": services.secondary_root(),
        "root_configured": bool(services.secondary_root()),
        "warning": None,
        "last_status": "",
        "last_error": "",
        "last_at": None,
    }
    payload["remote"] = remote_module.remote_payload(settings_obj)
    payload["remote"]["backends"] = [{"value": value, "label": label} for value, label in remote_module.BACKEND_CHOICES]
    payload["notify"] = alerting.notify_payload(settings_obj)
    return payload


def _apply_remote(settings_obj, data):
    """يطبّق إعداد الوجهة الخارجية من الطلب مع إبقاء الأسرار غير المرسلة."""
    from . import remote as remote_module

    if not isinstance(data, dict):
        raise BackupError("إعداد الوجهة الخارجية غير صالح.")
    backend = (data.get("backend") or settings_obj.remote_backend or "").strip()
    enabled = bool(data.get("enabled", settings_obj.remote_enabled))
    config = dict(settings_obj.remote_config or {})
    incoming = data.get("config")
    if incoming is not None:
        if not isinstance(incoming, dict):
            raise BackupError("إعداد الوجهة الخارجية يجب أن يكون كائن JSON.")
        for key, value in incoming.items():
            if not isinstance(key, str) or not key.strip():
                raise BackupError("اسم إعداد غير صالح في الوجهة الخارجية.")
            if isinstance(value, str) and value.strip() == SECRET_PLACEHOLDER:
                continue  # القيمة المخفية تعني «اترك السر كما هو»
            if value in (None, ""):
                config.pop(key, None)
            else:
                config[key] = value
    if enabled or backend:
        try:
            remote_module.validate_config(backend, config)
        except remote_module.RemoteError as exc:
            raise BackupError(str(exc))
    settings_obj.remote_backend = backend if enabled else ""
    settings_obj.remote_enabled = enabled and bool(backend)
    settings_obj.remote_config = config
    settings_obj.save(update_fields=["remote_enabled", "remote_backend", "remote_config", "updated_at"])
    return {"enabled": settings_obj.remote_enabled, "backend": settings_obj.remote_backend}


def _apply_notify(settings_obj, data):
    """يطبّق إعداد الإشعارات: SMTP + webhook، وكلمات السر تبقى إن لم تُرسل."""
    from django.core.exceptions import ValidationError as DjangoValidationError
    from django.core.validators import validate_email

    if not isinstance(data, dict):
        raise BackupError("إعداد الإشعارات غير صالح.")
    recipients = [
        part.strip() for part in str(data.get("to", settings_obj.notify_to) or "").replace(";", ",").split(",")
    ]
    recipients = [address for address in recipients if address]
    for address in recipients:
        try:
            validate_email(address)
        except DjangoValidationError:
            raise BackupError(f"بريد مستلم غير صحيح: {address}")
    port = data.get("smtp_port", settings_obj.smtp_port)
    if port not in (None, ""):
        try:
            port = int(port)
        except (TypeError, ValueError):
            raise BackupError("منفذ SMTP يجب أن يكون رقمًا.")
        if not 1 <= port <= 65535:
            raise BackupError("منفذ SMTP خارج النطاق الصحيح (1-65535).")
    else:
        port = None
    webhook_url = str(data.get("webhook_url", settings_obj.webhook_url) or "").strip()
    if webhook_url and not webhook_url.startswith(("http://", "https://")):
        raise BackupError("عنوان webhook يجب أن يبدأ بـhttp:// أو https://.")
    settings_obj.notify_enabled = bool(data.get("enabled", settings_obj.notify_enabled))
    settings_obj.smtp_enabled = bool(data.get("smtp_enabled", settings_obj.smtp_enabled))
    settings_obj.smtp_host = str(data.get("smtp_host", settings_obj.smtp_host) or "").strip()[:255]
    settings_obj.smtp_port = port
    settings_obj.smtp_user = str(data.get("smtp_user", settings_obj.smtp_user) or "").strip()[:255]
    password = data.get("smtp_password")
    if isinstance(password, str) and password and password != SECRET_PLACEHOLDER:
        settings_obj.smtp_password = password
    settings_obj.smtp_use_tls = bool(data.get("smtp_use_tls", settings_obj.smtp_use_tls))
    settings_obj.smtp_from = str(data.get("smtp_from", settings_obj.smtp_from) or "").strip()[:254]
    settings_obj.notify_to = ",".join(recipients)[:512]
    settings_obj.webhook_enabled = bool(data.get("webhook_enabled", settings_obj.webhook_enabled))
    settings_obj.webhook_url = webhook_url[:512]
    secret = data.get("webhook_secret")
    if isinstance(secret, str) and secret and secret != SECRET_PLACEHOLDER:
        settings_obj.webhook_secret = secret
    settings_obj.save(
        update_fields=[
            "notify_enabled",
            "smtp_enabled",
            "smtp_host",
            "smtp_port",
            "smtp_user",
            "smtp_password",
            "smtp_use_tls",
            "smtp_from",
            "notify_to",
            "webhook_enabled",
            "webhook_url",
            "webhook_secret",
            "updated_at",
        ]
    )
    return {"enabled": settings_obj.notify_enabled, "smtp": settings_obj.smtp_enabled}


class BackupSettingsView(_BackupBase):
    """إعدادات النسخ: الوجهة الثانية (درايف آخر) + وجهة خارجية + إشعارات.

    الكتابة على مستوى الشركة: المجلد الذي تُكتب فيه نسخ كاملة من قاعدة
    البيانات، فلا يكفي له دور فرعي.
    """

    system_admin_denied_message = services.system_admin_message(services.ACTION_SETTINGS)

    def get_permissions(self):
        # القراءة أيضًا: مسار الوجهة الثانية بيانات بنية إدارية لا يحتاجها
        # دور فرعي (16/12 بند 4/8).
        perms = super().get_permissions()
        perms.append(SystemBackupAdmin())
        return perms

    def get(self, request):
        return Response(_settings_payload(request))

    def put(self, request):
        company = _admin_company(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        settings_obj = services.get_backup_settings(company)
        # الأقسام الثلاثة تُحفظ في طلب واحد أو منفصلة: من يرسل
        # secondary_dir وحده (الشاشة القديمة) لا تتغيّر إعداداته الأخرى.
        if "secondary_dir" in request.data:
            path_str = (request.data.get("secondary_dir") or "").strip()
            warning = None
            if path_str:
                try:
                    _, warning = services.validate_secondary_dir(path_str)
                except BackupError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            previous_dir = settings_obj.secondary_dir
            settings_obj.secondary_dir = path_str
            settings_obj.save(update_fields=["secondary_dir", "updated_at"])
            # وجهة النسخة الثانية قرار إداري حساس (نسخ كاملة تُكتب على مسار
            # آخر) وكان تغييره يمر بلا أي أثر في سجل التدقيق.
            log_action(
                user=request.user,
                company=company,
                action="update",
                resource_type="backup_settings",
                object_id=settings_obj.pk,
                label=path_str or "إيقاف النسخة الثانية",
                details={"previous_secondary_dir": previous_dir, "secondary_dir": path_str},
            )
        else:
            warning = None
        changed = {}
        try:
            if "remote" in request.data:
                changed["remote"] = _apply_remote(settings_obj, request.data.get("remote"))
            if "notify" in request.data:
                changed["notify"] = _apply_notify(settings_obj, request.data.get("notify"))
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if changed:
            log_action(
                user=request.user,
                company=company,
                action="update",
                resource_type="backup_settings",
                object_id=settings_obj.pk,
                label="إعدادات الوجهة الخارجية/الإشعارات",
                details={key: value for key, value in changed.items()},
            )
        payload = _settings_payload(request)
        payload["warning"] = warning
        payload["detail"] = "تم حفظ إعدادات النسخ."
        return Response(payload)


class BackupSettingsTestNotificationView(_BackupBase):
    """زر «جرّب الإشعار»: يرسل تنبيهًا تجريبيًا على القنوات المضبوطة الآن."""

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin]
    system_admin_denied_message = services.system_admin_message(services.ACTION_SETTINGS)

    def post(self, request):
        from . import alerting

        company = _admin_company(request)
        settings_obj = services.read_backup_settings(company) if company else None
        if settings_obj is None:
            return Response({"detail": "احفظ إعدادات الإشعار أولًا ثم جرّبها."}, status=status.HTTP_400_BAD_REQUEST)
        result = alerting.send_test(settings_obj)
        if not result["ok"]:
            return Response(
                {"detail": f"فشل إرسال تنبيه الاختبار: {result['error']}", "channels": result["channels"]},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        log_action(
            user=request.user,
            company=company,
            action="send",
            resource_type="backup_alert_test",
            object_id=settings_obj.pk,
            label="تنبيه اختبار",
            details={"channels": result["channels"]},
        )
        return Response({"detail": f"أُرسل تنبيه الاختبار عبر: {result['channels']}", "channels": result["channels"]})


class BackupSettingsTestRemoteView(_BackupBase):
    """«جرّب الاتصال» بالوجهة الخارجية: جرد بسيط يثبت الوصول والصلاحيات."""

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin]
    system_admin_denied_message = services.system_admin_message(services.ACTION_SETTINGS)

    def post(self, request):
        from . import remote as remote_module

        company = _admin_company(request)
        settings_obj = services.read_backup_settings(company) if company else None
        if settings_obj is None or not settings_obj.remote_backend:
            return Response({"detail": "اختر وجهة خارجية واحفظ إعدادها أولًا."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            target = remote_module.build_target(settings_obj)
            if target is None:
                return Response({"detail": "الوجهة الخارجية معطّلة — فعّلها أولًا."}, status=status.HTTP_400_BAD_REQUEST)
            target.check()
        except remote_module.RemoteError as exc:
            return Response({"detail": f"تعذّر الاتصال بالوجهة: {exc}"}, status=status.HTTP_502_BAD_GATEWAY)
        except Exception as exc:  # noqa: BLE001 — رسالة واضحة بدل 500
            return Response({"detail": f"تعذّر الاتصال بالوجهة: {exc}"}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"detail": "الوجهة الخارجية تستجيب — الإعداد سليم."})


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class BackupDownloadView(_SystemBackupBase):
    """تحميل نسخة احتياطية جديدة (pg_dump -Fc) كملف.

    نسخة كاملة للتنصيب — قاعدة البيانات كلها بكل شركاتها، فهي إجراء على مستوى
    النظام: المشرف العام وحده (SystemSuperuserOnly). ملف «نسخة شركة» في هذا
    البرنامج هو التصدير المشفّر بكلمة سر (شاشة «نسخة احتياطية لكل شركة»)، لا
    هذه النسخة؛ واسم الملف هنا يحمل شركة الطالب ولا يجعل محتواه مقتصرًا عليها. خارج معاملة الطلب حتى
    لا تبقى معاملة مفتوحة طوال pg_dump؛ سجل التدقيق يُكتب قبل تسليم الملف،
    وفشله يمنع التنزيل.
    """

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin, SystemSuperuserOnly]
    # صلاحية منفصلة عن عرض الشاشة: التحميل وحده والاستعادة وحدها (قرار 16/12).
    required_permission = ("backup", "download")
    system_admin_denied_message = services.system_admin_message(services.ACTION_DOWNLOAD)

    def get(self, request):
        # تحميل النسخة قراءة فقط — مسموح حتى في الاختبارات (لا يغيّر شيئًا).
        # مجلد خاص (0700) وملف 0600 من لحظة الإنشاء (mkstemp): لا اسم متوقع
        # في مجلد النظام ولا قراءة للملف من مستخدم آخر على الجهاز.
        work = Path(tempfile.mkdtemp(prefix="erp-v3-download-"))
        try:
            # اسم الملف يحمل شركة الطالب (c<id>): ملكية الملف تُعرف من اسمه،
            # وتقليم الوجهة الثانية يطابق ملفات الشركة نفسها بدل تركها تتكدس.
            filename = services.backup_filename_now(company=_admin_company(request))
            fd, tmp_name = tempfile.mkstemp(prefix="backup-", suffix=".dump", dir=work)
            os.close(fd)
            tmp = Path(tmp_name)
            services.write_encrypted_backup(tmp)
            os.chmod(tmp, 0o600)
            size = tmp.stat().st_size
            secondary = services.copy_to_secondary(_admin_company(request), tmp, prefix="erp-v3-backup-", keep=7)
            log_action(
                user=request.user,
                company=_admin_company(request),
                action="backup",
                resource_type="backup",
                label=filename,
                details={"size": size, "secondary": secondary},
            )
            response = _TempFileResponse(
                open(tmp, "rb"),
                temp_dir=work,
                as_attachment=True,
                filename=filename,
                content_type="application/octet-stream",
            )
            # نطاق الملف صريح في الترويسة: نسخة كاملة للتنصيب (كل الشركات)،
            # واسم الملف يحمل شركة الطالب لا محتواه.
            response["X-Backup-Scope"] = "full-install"
            response["X-Backup-Filename"] = filename
            response["X-Backup-Size"] = str(size)
            response["X-Secondary-Backup"] = (
                "ok" if secondary["ok"] else ("failed" if secondary["configured"] else "not-configured")
            )
            response["Content-Length"] = str(size)
            return response
        except services.BackupNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BackupError as exc:
            shutil.rmtree(work, ignore_errors=True)
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class AutoBackupDownloadView(_SystemBackupBase):
    """تحميل نسخة تلقائية محفوظة (من طلبات التصفير) — المشرف العام وحده.

    الملف نسخة كاملة من قاعدة البيانات (كل الشركات) ولو حمل معرّف شركة في
    اسمه: معرّف الشركة يقول «لمن هذه النسخة» ولا يجعل محتواها مقتصرًا عليها.
    """

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin, SystemSuperuserOnly]
    # صلاحية منفصلة عن عرض الشاشة: التحميل وحده والاستعادة وحدها (قرار 16/12).
    required_permission = ("backup", "download")
    system_admin_denied_message = services.system_admin_message(services.ACTION_DOWNLOAD)

    def get(self, request, filename):
        if not SAFE_FILENAME.match(filename or ""):
            return Response({"detail": "اسم الملف غير صالح."}, status=status.HTTP_400_BAD_REQUEST)
        # الملكية قبل أي شيء: الملف نسخة كاملة من قاعدة البيانات، فلا
        # يُخدم لغير شركته (أو للمشرف العام) ولو حمل backup:manage.
        try:
            owner_company_id = services.verify_backup_file_owner(request.user, filename)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        path = safe_backup_path(filename)
        if not path.exists():
            return Response({"detail": "ملف النسخة غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        # تنزيل نسخة كاملة عملية إدارية حساسة: لا ملف بلا سجل محفوظ.
        log_action(
            user=request.user,
            company=_admin_company(request),
            action="backup",
            resource_type="backup",
            label=filename,
            details={"auto_backup_download": True, "owner_company_id": owner_company_id},
        )
        response = FileResponse(
            open(path, "rb"),
            as_attachment=True,
            filename=filename,
            content_type="application/octet-stream",
        )
        response["X-Backup-Scope"] = "full-install"
        return response


class ResetCompanyBackupDownloadView(_BackupBase):
    """تحميل نسخة شركة المدير التي أُخذت لطلب تصفير — لصاحب الطلب وحده.

    مدير الشركة لا ينزّل النسخة الكاملة (فيها كل الشركات، وهي لمالك
    التنصيب)، فكان يخرج من التصفير بلا نسخة يستعيد منها شركته. هنا
    نسخة شركته وحدها (تصدير مشفّر في مجلد شركته)، وطلب التصفير يبقى في
    القاعدة بعد المسح (لا يُمحى بالتصفير)، فالسجل دليل الملكية.

    الملف يُقرأ من مجلد الشركة وحدها، ولا مسار آخر حتى للمشرف العام:
    هذه النسخة نسخة شركة لا نسخة قاعدة.
    """

    # لا صلاحية موديول هنا: بعد التصفير لا تبقى للمستخدم شركة يُقاس
    # عليها الدور (تُصفَّر الشركة ويصير company=NULL)، وصاحب الطلب نفسه
    # هو دليل الملكية. المصادقة وحدها + مطابقة صاحب الطلب تكفيان، والملف
    # نسخة شركة واحدة لا نسخة قاعدة.
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from .models import ResetRequest

        req = ResetRequest.objects.filter(pk=pk).first()
        if req is None:
            return Response({"detail": "طلب التصفير غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        if not getattr(request.user, "is_superuser", False) and req.user_id != request.user.pk:
            return Response({"detail": "هذه النسخة تخص طلب تصفير آخر."}, status=status.HTTP_403_FORBIDDEN)
        # صلاحية الرابط مستقلة عن مهلة رمز التأكيد: الرمز للتأكيد (دقائق)،
        # والرابط لتنزيل نسخة يستعيد منها المدير بعد المسح (أيام). كان
        # الرابط يورث مهلة الرمز فيموت بعد 10 دقائق ويبقى المدير بعد المسح
        # بلا مسار إلى نسخته. الطلبات القديمة بلا مدة مستقلة تبقى على مهلة
        # الرمز (الأضيق)، وتأكيد الاستلام يُغلق الرابط فورًا.
        if req.company_backup_received_at is not None:
            return Response(
                {"detail": "تم تأكيد استلام هذه النسخة — رابطها مغلق. النسخة نفسها تبقى على السيرفر."},
                status=status.HTTP_410_GONE,
            )
        link_expires_at = req.company_backup_expires_at or req.expires_at
        if timezone.now() > link_expires_at:
            return Response(
                {"detail": "انتهت صلاحية رابط النسخة — اطلب تصفيرًا جديدًا يأخذ نسخة أحدث."},
                status=status.HTTP_410_GONE,
            )
        filename = str(req.company_backup_filename or "")
        if not filename:
            return Response(
                {"detail": "طلب التصفير هذا لا يحمل نسخة شركة (أُخذ قبل تفعيلها) — اطلب تصفيرًا جديدًا."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if filename != Path(filename).name or not req.company_id:
            return Response({"detail": "اسم ملف النسخة غير صالح."}, status=status.HTTP_400_BAD_REQUEST)
        folder = (backup_dir() / "companies" / f"c{req.company_id}").resolve()
        path = folder / filename
        # رابط رمزي داخل مجلد الشركة كان يُتبع ويُسلَّم ملف خارجها.
        if path.is_symlink():
            return Response({"detail": "ملف النسخة رابط رمزي — مرفوض."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if not resolved.is_relative_to(folder) or not resolved.is_file():
            return Response(
                {"detail": "ملف نسخة الشركة لم يعد موجودًا على السيرفر."},
                status=status.HTTP_404_NOT_FOUND,
            )
        path = resolved
        # تسجيل آخر تنزيل: دليل استلام، وشرط لتأكيد الاستلام الذي يُغلق الرابط.
        downloaded_at = timezone.now()
        ResetRequest.objects.filter(pk=req.pk).update(company_backup_downloaded_at=downloaded_at)
        log_action(
            user=request.user,
            company=_admin_company(request),
            action=ACTION_DOWNLOAD,
            resource_type="backup",
            label=filename,
            details={"reset_request_id": req.pk, "company_id": req.company_id, "scope": "company"},
        )
        response = FileResponse(
            open(path, "rb"),
            as_attachment=True,
            filename=filename,
            content_type="application/octet-stream",
        )
        response["X-Company-Backup-Expires"] = link_expires_at.isoformat()
        # نطاق صريح: هذه نسخة شركة واحدة (تصدير مشفّر)، بخلاف النسخة الكاملة
        # للتنصيب — التمييز في الترويسة يجعل الخلط بين الملفين مستحيلًا في
        # أي أداة تنزيل أو سكربت.
        response["X-Backup-Scope"] = "company"
        return response


class ResetCompanyBackupReceivedView(APIView):
    """تأكيد استلام نسخة الشركة — يُغلق رابطها بعد أن وصلت لصاحبها.

    الملف نسخة مشفّرة كاملة لشركة واحدة، فبقاء رابطها مفتوحًا أيامًا بعد
    الاستلام مفتاح بلا داعٍ. التأكيد لا يحذف الملف (يُستعاد منه بعد
    المسح) — يغلق الرابط وحده.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from .models import ResetRequest

        req = ResetRequest.objects.filter(pk=pk).first()
        if req is None:
            return Response({"detail": "طلب التصفير غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        if not getattr(request.user, "is_superuser", False) and req.user_id != request.user.pk:
            return Response({"detail": "هذه النسخة تخص طلب تصفير آخر."}, status=status.HTTP_403_FORBIDDEN)
        if req.company_backup_received_at is not None:
            return Response(
                {
                    "detail": "الاستلام مؤكّد من قبل — الرابط مغلق.",
                    "received_at": req.company_backup_received_at.isoformat(),
                }
            )
        if not req.company_backup_filename:
            return Response({"detail": "طلب التصفير هذا لا يحمل نسخة شركة."}, status=status.HTTP_404_NOT_FOUND)
        # تأكيد بلا تنزيل مسجّل يغلق الرابط على نسخة لم تُستلم بعد.
        if req.company_backup_downloaded_at is None:
            return Response(
                {"detail": "لم يُسجّل تنزيل لهذه النسخة — نزّلها أولًا ثم أكّد استلامها."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # وإغلاق الرابط بلا تأكيد حفظ كلمة السر المعروضة مرة واحدة
        # يترك صاحبها بملف لا يُفتح ولا رابط (بند ٢٥).
        if not bool(request.data.get("password_saved")):
            return Response(
                {"detail": "أكّد حفظ كلمة سر فك النسخة خارج البرنامج أولًا — بلا هذه الكلمة لا تُفتح الحزمة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        now = timezone.now()
        ResetRequest.objects.filter(pk=req.pk).update(company_backup_received_at=now, company_backup_expires_at=now)
        log_action(
            user=request.user,
            company=_admin_company(request),
            action=ACTION_DOWNLOAD,
            resource_type="backup",
            label=req.company_backup_filename,
            details={"reset_request_id": req.pk, "company_id": req.company_id, "stage": "received"},
        )
        return Response(
            {
                "detail": "تم تأكيد استلام النسخة وأُغلق رابطها. الملف يبقى على السيرفر للاستعادة.",
                "received_at": now.isoformat(),
            }
        )


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class BackupRestoreView(_SystemBackupBase):
    """الخطوة 1 من الاستعادة: رفع الملف + تحقق + رمز تأكيد — بلا أي تبديل.

    الاستعادة تستبدل قاعدة البيانات كلها (كل الشركات)، فلا تُنفَّذ بطلب
    واحد: هذا الطلب يتحقق من الملف ويحجزه في مجلد خاص ويعيد رمزًا لمرة
    واحدة، ولا يمسّ القاعدة الحالية إطلاقًا. التبديل يحدث في
    /restore/confirm/ وحده، بكلمة سر مشرف عام + اسم قاعدة البيانات مكتوبًا.
    """

    # صلاحية منفصلة عن عرض الشاشة: التحميل وحده والاستعادة وحدها (قرار 16/12).
    required_permission = ("backup", "restore")
    system_admin_denied_message = services.system_admin_message(services.ACTION_RESTORE)

    def post(self, request):
        try:
            services.assert_restore_superuser(request.user)
        except services.RestoreNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        if is_test_database():
            return Response(
                {"detail": "الاستعادة ممنوعة أثناء تشغيل الاختبارات."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "أرفق ملف النسخة أولًا."}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > services.MAX_UPLOAD_BYTES:
            return Response({"detail": "ملف النسخة كبير جدًا (الحد 2 غيغابايت)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            data = services.request_restore(request.user, upload)
        except services.RestoreNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "detail": (
                    "تم التحقق من الملف وحجزه. أكمل التأكيد بكلمة سر المشرف العام وكتابة اسم قاعدة البيانات حرفيًا."
                ),
                **data,
            }
        )


class BackupRestoreCancelView(_SystemBackupBase):
    """إلغاء طلب استعادة معلّق خادميًا: إبطال الرمز وحذف المحجوز."""

    required_permission = ("backup", "restore")
    system_admin_denied_message = services.system_admin_message(services.ACTION_RESTORE)

    def post(self, request):
        try:
            services.assert_restore_superuser(request.user)
            result = services.cancel_restore(request.user, request.data.get("token") or "")
        except services.RestoreNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "أُلغي طلب الاستعادة وحُذف الملف المحجوز.", **result})


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class BackupRestoreConfirmView(_SystemBackupBase):
    """الخطوة 2 من الاستعادة: رمز + كلمة سر المشرف العام + كتابة اسم القاعدة.

    تحتاج مع المشرف العام صلاحية إدارية على مستوى الشركة كلها، مثل خطوة
    الرفع: الاستعادة تبدّل قاعدة البيانات كلها.

    لا يبدأ أي مساس بالقاعدة قبل اكتمال الثلاثة، ثم مطابقة بصمة الملف
    المحجوز. سجل التدقيق يُكتب قبل التبديل وبعده.
    """

    # صلاحية منفصلة عن عرض الشاشة: التحميل وحده والاستعادة وحدها (قرار 16/12).
    required_permission = ("backup", "restore")
    system_admin_denied_message = services.system_admin_message(services.ACTION_RESTORE)

    def post(self, request):
        try:
            services.assert_restore_superuser(request.user)
        except services.RestoreNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        if is_test_database():
            return Response(
                {"detail": "الاستعادة ممنوعة أثناء تشغيل الاختبارات."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            result = services.confirm_restore(
                request.user,
                token=request.data.get("token") or "",
                password=request.data.get("password") or "",
                confirmation=request.data.get("confirmation") or "",
            )
        except services.RestoreNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "detail": "تمت الاستعادة بنجاح.",
                "database": result["database"],
                "previous_database": result["previous_database"],
                "restored_from": result["restored_from"],
                "encrypted": result["encrypted"],
                "legacy_unencrypted": result["legacy_unencrypted"],
                # ماذا استُعيد فعلًا: القاعدة، والمرفقات، وما غاب من الحزمة.
                "package": result.get("package"),
                "media": result.get("media"),
                "extras": result.get("extras"),
                "warnings": result.get("warnings") or [],
                "open_items": result.get("open_items") or {},
                "admin_passwords_flagged": result.get("admin_passwords_flagged") or 0,
                "warning": (
                    "الملف نسخة قديمة غير مشفرة — أُخذت قبل تفعيل التشفير. خذ نسخة جديدة مشفرة واحذف القديمة من كل مكان."
                    if result["legacy_unencrypted"]
                    else None
                ),
            }
        )


class PreviousDatabasesView(_SystemBackupBase):
    """قواعد الرجوع بعد الاستعادة: عرض أحجامها وحذفها من البرنامج (٣٣).

    كانت الشاشة تقول «احذفها يدويًا» لقاعدة قد تكون ٤ غيغابايت بلا أي
    مسار حذف. الحذف للمشرف العام وحده وبكتابة اسم القاعدة حرفيًا،
    ويُدوَّن في سجل التدقيق قبل التنفيذ.
    """

    required_permission = ("backup", "restore")
    system_admin_denied_message = services.system_admin_message(ACTION_RESTORE)

    def get(self, request):
        if not getattr(request.user, "is_superuser", False):
            return Response({"detail": "قواعد الرجوع للمشرف العام وحده."}, status=status.HTTP_403_FORBIDDEN)
        return Response({"previous_databases": services.list_previous_databases()})

    def delete(self, request, name):
        if not getattr(request.user, "is_superuser", False):
            return Response({"detail": "حذف قاعدة رجوع للمشرف العام وحده."}, status=status.HTTP_403_FORBIDDEN)
        if (request.data.get("confirmation") or "") != name:
            return Response(
                {"detail": "اكتب اسم قاعدة الرجوع حرفيًا لتأكيد حذفها."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        log_action(
            user=request.user,
            company=_admin_company(request),
            action="delete",
            resource_type="previous_database",
            label=name,
            details={"database": name},
        )
        try:
            services.delete_previous_database(name)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "حُذفت قاعدة الرجوع.", "previous_databases": services.list_previous_databases()})


class ResetRequestView(_SystemBackupBase):
    """الخطوة 1 من التصفير: نسخة احتياطية تلقائية + رمز تأكيد."""

    system_admin_denied_message = services.system_admin_message(services.ACTION_RESET)

    def post(self, request):
        if is_test_database():
            return Response(
                {"detail": "التصفير ممنوع أثناء تشغيل الاختبارات."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            data = services.request_reset(request.user)
        except services.BackupNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "detail": "تم إنشاء نسخة احتياطية تلقائية. راجعها قبل تأكيد التصفير.",
                **data,
            }
        )


class ResetConfirmView(_SystemBackupBase):
    """الخطوة 2 من التصفير: رمز + كلمة سر المدير + كتابة اسم الشركة."""

    system_admin_denied_message = services.system_admin_message(services.ACTION_RESET)

    def post(self, request):
        if is_test_database():
            return Response(
                {"detail": "التصفير ممنوع أثناء تشغيل الاختبارات."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            summary = services.confirm_reset(
                request.user,
                token=request.data.get("token") or "",
                password=request.data.get("password") or "",
                confirmation=request.data.get("confirmation") or "",
                company_backup_acknowledged=bool(request.data.get("company_backup_acknowledged")),
            )
        except services.BackupNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "detail": "تم تصفير البرنامج بنجاح — عاد إلى حالة جديدة.",
                **summary,
            }
        )


# ---------------------------------------------------------------------------
# جداول النسخ المجدولة + سجل التشغيل (إدارة فقط للكتابة، عرض للإدارة).
# ---------------------------------------------------------------------------


class BackupScheduleViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """جداول النسخ المجدولة — إدارة فقط (قراءة وكتابة).

    القراءة بـbackup:view. أما الإنشاء والتعديل والحذف فتغيّر متى وأين
    تُكتب نسخ كاملة من قاعدة البيانات — إجراء على مستوى الشركة كلها،
    فلا يكفيه دور فرعي.
    """

    queryset = BackupSchedule.objects.select_related("company").all()
    serializer_class = BackupScheduleSerializer
    permission_classes = [IsAuthenticated, ModulePermission]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        # القراءة تبقى مفتوحة لصاحب backup:view، لكن نصوص الأخطاء الخام
        # (وفيها مسارات الملفات) لمدير الشركة وحده.
        context["backup_company_wide"] = permission_is_company_wide(
            self.request.user, company_from_request(self.request), "backup", "manage"
        )
        return context

    system_admin_denied_message = services.system_admin_message(services.ACTION_SCHEDULE)
    permission_map = {
        "list": ("backup", "view"),
        "retrieve": ("backup", "view"),
        "create": ("backup", "manage"),
        "update": ("backup", "manage"),
        "partial_update": ("backup", "manage"),
        "destroy": ("backup", "manage"),
    }

    def get_permissions(self):
        perms = super().get_permissions()
        if self.action in ("create", "update", "partial_update", "destroy"):
            perms.append(SystemBackupAdmin())
        return perms

    def create(self, request, *args, **kwargs):
        # الشركة تُملأ من الطلب لا من الواجهة: الواجهة ترسل الطلب بلا company
        # (الشركة تُشتق من المستخدم)، ولذلك كان طلب بلا شركة نشطة — مشرف عام
        # بلا شركة مثلًا — يصل إلى قاعدة البيانات ويُرد بـ500 بدل رسالة واضحة.
        if self.get_company() is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return super().create(request, *args, **kwargs)

    def perform_update(self, serializer):
        # تثبيت الشركة عند التعديل (SEC-01): الحقل للقراءة فقط في المسلسل،
        # وهذا سطر ثانٍ يضمن ألا ينتقل الجدول بين الشركات حتى لو عاد الحقل
        # قابلًا للكتابة يومًا ما.
        serializer.save(company=serializer.instance.company)


class BackupRunViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    """سجل تشغيل النسخ المجدولة — قراءة فقط."""

    queryset = BackupRun.objects.select_related("company", "schedule").all()
    serializer_class = BackupRunSerializer
    permission_classes = [IsAuthenticated, ModulePermission]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["backup_company_wide"] = permission_is_company_wide(
            self.request.user, company_from_request(self.request), "backup", "manage"
        )
        return context

    permission_map = {
        "list": ("backup", "view"),
        "retrieve": ("backup", "view"),
        "destroy": ("backup", "manage"),
    }
    http_method_names = ["get", "delete", "head", "options"]

    def get_queryset(self):
        # فلتر خادمي (بند ٤٠): فشل قبل ٢٥ تشغيلًا كان يختفي خلف slice في
        # الشاشة. الحالة والجدول والفترة تُفلتر هنا، والترقيم الافتراضي
        # (page/page_size) يقسم النتيجة.
        queryset = super().get_queryset()
        params = self.request.query_params
        status_value = (params.get("status") or "").strip()
        if status_value:
            queryset = queryset.filter(status=status_value)
        schedule_id = (params.get("schedule") or "").strip()
        if schedule_id.isdigit():
            queryset = queryset.filter(schedule_id=int(schedule_id))
        for param, lookup in (("date_from", "started_at__date__gte"), ("date_to", "started_at__date__lte")):
            value = (params.get(param) or "").strip()
            if value:
                queryset = queryset.filter(**{lookup: value})
        return queryset

    def perform_destroy(self, instance):
        try:
            services.delete_backup_run(instance, actor=self.request.user)
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc


# ---------------------------------------------------- نسخ الشركة الواحدة


class CompanyBackupViewSet(viewsets.GenericViewSet):
    """نسخ شركة واحدة: إنشاء/عرض/تنزيل/استرجاع — على مستوى الشركة كلها.

    نسخة الشركة تحتوي بيانات شركة واحدة فقط (بخلاف النسخة الكاملة التي
    تكون للمشرف العام). الصلاحية: backup:manage من دور عام غير مقيّد
    بفرع، لأن العملية تتجاوز الفرع، ولكل إجراء سجل تدقيق.
    """

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin]
    required_permission = ("backup", "manage")
    serializer_class = CompanyBackupSerializer
    system_admin_denied_message = services.system_admin_message("نسخة الشركة واسترجاعها")

    def get_company(self):
        return company_from_request(self.request)

    def get_queryset(self):
        company = self.get_company()
        if company is None:
            return CompanyBackup.objects.none()
        return CompanyBackup.objects.filter(company=company).select_related("created_by")

    def list(self, request):
        serializer = self.get_serializer(self.get_queryset(), many=True)
        return Response({"results": serializer.data})

    def create(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة مرتبطة بحسابك."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            record, _path = services.create_company_backup(company, actor=request.user)
        except services.BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        data = self.get_serializer(record).data
        one_time = getattr(record, "one_time_password", "")
        if one_time:
            # تُعرض مرة واحدة فقط: لا تُحفظ في قاعدة البيانات ولا في أي سجل.
            data["one_time_password"] = one_time
            data["password_notice"] = (
                "كلمة سر فك الحزمة تُعرض الآن مرة واحدة. أرسلها للعميل بقناة منفصلة عن "
                "ملف الحزمة، ولا تُحفظ في أي مكان — بلا هذه الكلمة لا تُفتح الحزمة."
            )
        return Response(data, status=status.HTTP_201_CREATED)

    def destroy(self, request, pk=None):
        """حذف نسخة شركة (بند ٢٦) — محمية إن اعتمد عليها تصفير معلّق."""
        record = self.get_object()
        try:
            services.delete_company_backup(record, actor=request.user)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        record = self.get_object()
        try:
            path = services.company_backup_file(record)
        except services.BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        response = FileResponse(open(path, "rb"), as_attachment=True, filename=record.filename)
        log_action(
            user=request.user,
            company=record.company,
            action="تنزيل نسخة شركة",
            resource_type="backup",
            object_id=record.pk,
            label=record.filename,
            details={"size": record.size_bytes},
        )
        return response

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        """استرجاع نسخة محفوظة إلى شركة جديدة — الافتراضي الآمن."""
        record = self.get_object()
        try:
            path = services.company_backup_file(record)
        except services.BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return _run_company_restore(request, path, record=record)


def _run_company_restore(request, path, *, record=None):
    """تنفيذ الاسترجاع من واجهة API — شركة جديدة فقط.

    الاستبدال ممنوع هنا نهائيًا: حارس الصلاحية يتحقق من شركة الطلب،
    والهدف يُقرأ من الطلب، فلو قُبل هدف لاستطاع مدير شركة استبدال
    بيانات شركة أخرى. الاستبدال يبقى في سطر الأوامر وحده (منفّذه يملك
    وصول السيرفر أصلًا). ولا يُقبل استرجاع نسخة شركة أخرى إلا لمشرف
    عام: النسخة تحمل معرّف شركتها في ترويستها.
    """
    from . import company_restore

    if request.data.get("replace") or (request.data.get("target") not in (None, "", "new")):
        return Response(
            {
                "detail": "الاستبدال غير متاح من الواجهة. الاسترجاع من هنا يُنشئ شركة جديدة دائمًا؛ "
                "استبدال شركة قائمة يُنفَّذ من سطر الأوامر (restore_company --replace)."
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    company = company_from_request(request)
    # الحزمة مشفرة: كلمة السر تصل في الطلب ولا تُخزَّن ولا تُسجَّل.
    password = str(request.data.get("password") or "")
    temporary_package = None
    try:
        plain_path, temporary_package = company_restore.open_encrypted(path, password)
        package = company_restore.BackupPackage(plain_path)
    except company_restore.CompanyBackupError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    try:
        source_company_id = (package.manifest.get("company") or {}).get("id")
        if not getattr(request.user, "is_superuser", False) and source_company_id != getattr(company, "pk", None):
            return Response(
                {"detail": "هذه النسخة لا تخص شركتك — استرجاع نسخة شركة أخرى مقصور على المشرف العام."},
                status=status.HTTP_403_FORBIDDEN,
            )
        report = company_restore.restore_company(path, target="new", actor=request.user, password=password)
    except company_restore.CompanyBackupError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    finally:
        package.close()
        if temporary_package is not None:
            Path(temporary_package).unlink(missing_ok=True)
    if record is not None:
        record.restored_at = timezone.now()
        record.save(update_fields=["restored_at"])
    return Response(report, status=status.HTTP_201_CREATED)


class CompanyRestoreUploadView(_SystemBackupBase):
    """استرجاع نسخة مرفوعة من الجهاز إلى شركة جديدة — للمشرف العام وحده.

    الملف المرفوع من خارج السيرفر لا يثبت مصدره: بصمة SHA-256 تثبت سلامة
    المحتوى لا هوية من أنشأه، ومعرّف الشركة داخل الترويسة يمكن تزييفه.
    لذلك رفع نسخة من برّه مقصور على مالك التنصيب (superuser)؛ مدير
    الشركة يسترجع من النسخ المحفوظة على السيرفر (سجل CompanyBackup
    المقيّد بشركته)، وهي إثبات مصدر حقيقي.
    """

    permission_classes = [IsAuthenticated, ModulePermission, SystemBackupAdmin, SystemSuperuserOnly]
    system_admin_denied_message = services.system_admin_message("استرجاع نسخة شركة")

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "ارفع ملف النسخة (ZIP)."}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > services.MAX_UPLOAD_BYTES:
            return Response({"detail": "حجم الملف أكبر من الحد المسموح."}, status=status.HTTP_400_BAD_REQUEST)
        folder = Path(tempfile.mkdtemp(prefix="company-restore-"))
        path = folder / "upload.zip"
        try:
            with open(path, "wb") as handle:
                for chunk in upload.chunks():
                    handle.write(chunk)
            return _run_company_restore(request, path)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
