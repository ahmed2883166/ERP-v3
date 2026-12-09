"""واجهات النسخ الاحتياطي والاستعادة والتصفير — إدارة فقط.

كل الإجراءات هنا تتطلب صلاحية backup:manage (دور المدير)، عدا العرض
الذي يتطلب backup:view. الاستعادة عملية على مستوى قاعدة البيانات
كلها، أما التصفير فمقيّد بشركة الطالب وحدها ولا يمسّ شركة أخرى
ولا يمحو سجل التدقيق.
"""

import os
import re
import tempfile
from pathlib import Path

from django.db import transaction
from django.http import FileResponse
from django.utils.decorators import method_decorator
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import log_action
from core.permissions import CompanyScopedMixin
from permissions.permissions import ModulePermission

from . import services
from .models import BackupRun, BackupSchedule
from .serializers import BackupRunSerializer, BackupScheduleSerializer
from .services import BackupError, backup_dir, is_test_database

SAFE_FILENAME = re.compile(r"^erp-v3-(auto-)?backup-\d{8}_\d{6}(_\d{6}-[0-9a-f]{8})?\.dump$")


def _admin_company(request):
    """شركة المدير — لسجل التدقيق فقط (قد تكون None بعد التصفير)."""
    return getattr(request.user, "company", None)


class _BackupBase(APIView):
    permission_classes = [IsAuthenticated, ModulePermission]
    required_permission = ("backup", "manage")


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
        return Response(
            {
                "database": s["NAME"],
                "host": s["HOST"],
                "size_bytes": services.database_size_bytes(),
                "pg_tools": services.pg_tools_available(),
                "auto_backups": (services.list_auto_backups() if can_manage else []),
                "secondary": _secondary_payload(request) if can_manage else None,
                "scheduler": services.scheduler_status(_admin_company(request)) if can_manage else None,
            }
        )


def _secondary_payload(request):
    settings_obj = services.get_backup_settings(_admin_company(request))
    if settings_obj is None:
        return None
    return {
        "secondary_dir": settings_obj.secondary_dir,
        "warning": services.secondary_drive_warning(settings_obj.secondary_dir),
        "last_status": settings_obj.last_secondary_status,
        "last_error": settings_obj.last_secondary_error,
        "last_at": settings_obj.last_secondary_at.isoformat() if settings_obj.last_secondary_at else None,
    }


class BackupSettingsView(_BackupBase):
    """إعداد وجهة النسخة الثانية (درايف آخر غير C:) — إدارة فقط."""

    def get(self, request):
        return Response(_secondary_payload(request) or {"secondary_dir": ""})

    def put(self, request):
        company = _admin_company(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        path_str = (request.data.get("secondary_dir") or "").strip()
        warning = None
        if path_str:
            try:
                _, warning = services.validate_secondary_dir(path_str)
            except BackupError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        settings_obj = services.get_backup_settings(company)
        settings_obj.secondary_dir = path_str
        settings_obj.save(update_fields=["secondary_dir", "updated_at"])
        payload = _secondary_payload(request)
        payload["warning"] = warning
        payload["detail"] = "تم حفظ مجلد النسخة الثانية." if path_str else "تم إيقاف النسخة الثانية."
        return Response(payload)


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class BackupDownloadView(_BackupBase):
    """تحميل نسخة احتياطية جديدة (pg_dump -Fc) كملف.

    خارج معاملة الطلب حتى لا تبقى معاملة مفتوحة طوال pg_dump؛
    سجل التدقيق يُكتب قبل تسليم الملف، وفشله يمنع التنزيل.
    """

    def get(self, request):
        # تحميل النسخة قراءة فقط — مسموح حتى في الاختبارات (لا يغيّر شيئًا).
        try:
            filename = services.backup_filename_now()
            tmp = Path(tempfile.gettempdir()) / filename
            services.write_encrypted_backup(tmp)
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
            response = FileResponse(
                open(tmp, "rb"),
                as_attachment=True,
                filename=filename,
                content_type="application/octet-stream",
            )
            response["X-Backup-Filename"] = filename
            response["X-Backup-Size"] = str(size)
            response["X-Secondary-Backup"] = (
                "ok" if secondary["ok"] else ("failed" if secondary["configured"] else "not-configured")
            )
            response["Content-Length"] = str(size)
            return response
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class AutoBackupDownloadView(_BackupBase):
    """تحميل نسخة تلقائية محفوظة (من طلبات التصفير) — إدارة فقط، لأن
    الملف نسخة كاملة من قاعدة البيانات."""

    def get(self, request, filename):
        if not SAFE_FILENAME.match(filename or ""):
            return Response({"detail": "اسم الملف غير صالح."}, status=status.HTTP_400_BAD_REQUEST)
        path = backup_dir() / filename
        if not path.exists():
            return Response({"detail": "ملف النسخة غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        # تنزيل نسخة كاملة عملية إدارية حساسة: لا ملف بلا سجل محفوظ.
        log_action(
            user=request.user,
            company=_admin_company(request),
            action="backup",
            resource_type="backup",
            label=filename,
            details={"auto_backup_download": True},
        )
        return FileResponse(
            open(path, "rb"),
            as_attachment=True,
            filename=filename,
            content_type="application/octet-stream",
        )


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class BackupRestoreView(_BackupBase):
    """استعادة قاعدة البيانات من ملف نسخة مرفوع.

    خارج معاملة الطلب لأن الاستعادة تغلق اتصال Django وتبدّل قاعدة
    البيانات نفسها؛ سجل التدقيق بعد التبديل يرفع خطأه ولا يبتلعه.

    يرفض في بيئة الاختبار، ويرفض أي ملف ليس نسخة صحيحة من هذا البرنامج
    قبل أي مسح. الاستعادة نفسها تتم في قاعدة مؤقتة ثم تبديل آمن.
    """

    def post(self, request):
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
        tmp_path = Path(tempfile.gettempdir()) / (
            f"erp-v3-restore-{request.user.pk}-{services.backup_filename_now(prefix='')}"
        )
        try:
            with open(tmp_path, "wb") as dest:
                for chunk in upload.chunks():
                    dest.write(chunk)
            result = services.perform_restore(tmp_path)
            log_action(
                user=request.user,
                company=_admin_company(request),
                action="restore",
                resource_type="restore",
                label=result["restored_from"],
                details={
                    "previous_database": result["previous_database"],
                    "database": result["database"],
                },
            )
            return Response(
                {
                    "detail": "تمت الاستعادة بنجاح.",
                    "database": result["database"],
                    "previous_database": result["previous_database"],
                    "restored_from": result["restored_from"],
                    "encrypted": result["encrypted"],
                    "legacy_unencrypted": result["legacy_unencrypted"],
                    "warning": (
                        "الملف نسخة قديمة غير مشفرة — أُخذت قبل تفعيل التشفير. "
                        "خذ نسخة جديدة مشفرة واحذف القديمة من كل مكان."
                        if result["legacy_unencrypted"]
                        else None
                    ),
                }
            )
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


class ResetRequestView(_BackupBase):
    """الخطوة 1 من التصفير: نسخة احتياطية تلقائية + رمز تأكيد."""

    def post(self, request):
        if is_test_database():
            return Response(
                {"detail": "التصفير ممنوع أثناء تشغيل الاختبارات."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            data = services.request_reset(request.user)
        except BackupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "detail": "تم إنشاء نسخة احتياطية تلقائية. راجعها قبل تأكيد التصفير.",
                **data,
            }
        )


class ResetConfirmView(_BackupBase):
    """الخطوة 2 من التصفير: رمز + كلمة سر المدير + كتابة اسم الشركة."""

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
            )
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
    """جداول النسخ المجدولة — إدارة فقط (قراءة وكتابة)."""

    queryset = BackupSchedule.objects.select_related("company").all()
    serializer_class = BackupScheduleSerializer
    permission_classes = [IsAuthenticated, ModulePermission]
    permission_map = {
        "list": ("backup", "view"),
        "retrieve": ("backup", "view"),
        "create": ("backup", "manage"),
        "update": ("backup", "manage"),
        "partial_update": ("backup", "manage"),
        "destroy": ("backup", "manage"),
    }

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
    permission_map = {
        "list": ("backup", "view"),
        "retrieve": ("backup", "view"),
    }
