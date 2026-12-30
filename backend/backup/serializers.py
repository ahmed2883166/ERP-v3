from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import BackupRun, BackupSchedule, CompanyBackup

SAFE_RUN_ERROR = "فشل تشغيل النسخة — التفاصيل في سجل التدقيق."
SAFE_SECONDARY_ERROR = "فشل النسخ إلى الوجهة الثانية — التفاصيل في سجل التدقيق."


def _company_wide(serializer):
    """هل الطالب مدير نسخ على مستوى الشركة؟ (افتراضي: نعم — استدعاء مباشر)."""
    return bool(serializer.context.get("backup_company_wide", True))


class BackupScheduleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    frequency_display = serializers.CharField(source="get_frequency_display", read_only=True)
    weekday_display = serializers.CharField(source="get_weekday_display", read_only=True)
    next_due_at = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()
    # نص الخطأ الخام يحمل مسارات ملفات الخادم: رسالة عامة لصاحب backup:view
    # الفرعي، والنص الحقيقي لمدير النسخ على مستوى الشركة (16/12 بند 4/8).
    last_error = serializers.SerializerMethodField()

    def get_last_error(self, obj):
        if not obj.last_error:
            return ""
        return obj.last_error if _company_wide(self) else SAFE_RUN_ERROR

    def get_next_due_at(self, obj):
        due = obj.next_due_at()
        return due.isoformat() if due else None

    def get_overdue(self, obj):
        return obj.is_overdue()

    def validate_keep_n(self, value):
        """الاحتفاظ بأقل من نسخة واحدة يمحو كل النسخ — يُرفض."""
        if value < 1:
            raise serializers.ValidationError("الاحتفاظ يجب أن يكون نسخة واحدة على الأقل (1 أو أكثر).")
        return value

    class Meta:
        model = BackupSchedule
        fields = [
            "id",
            "company",
            "frequency",
            "frequency_display",
            "weekday",
            "weekday_display",
            "time_of_day",
            "keep_n",
            "is_active",
            "last_run_at",
            "last_success_at",
            "last_status",
            "last_error",
            "consecutive_failures",
            "next_retry_at",
            "next_due_at",
            "overdue",
            "created_at",
        ]
        read_only_fields = [
            "id",
            # الشركة تُقرأ ولا تُكتب: الجدول يبقى في شركة إنشائه. قبل ذلك كان
            # حقل company قابلًا للتعديل، فيستطيع من يملك backup:manage في
            # شركة أن ينقل الجدول إلى أي شركة أخرى بـ PATCH واحد
            # (مراجعة أمان SEC-01).
            "company",
            "last_run_at",
            "last_success_at",
            "last_status",
            "last_error",
            "consecutive_failures",
            "next_retry_at",
            "created_at",
        ]

    def validate(self, attrs):
        frequency = attrs.get("frequency", getattr(self.instance, "frequency", None))
        weekday = attrs.get("weekday", getattr(self.instance, "weekday", None))
        if frequency == BackupSchedule.FREQUENCY_WEEKLY and weekday is None:
            raise serializers.ValidationError({"weekday": "الجدول الأسبوعي يتطلب يومًا من الأسبوع."})
        if frequency == BackupSchedule.FREQUENCY_DAILY and weekday is not None:
            attrs["weekday"] = None
        return attrs


class BackupRunSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    # مدة التشغيل بالثواني (بند ٤٠): نسخة تستغرق أطول كل ليلة تُرى قبل
    # أن تصير مشكلة، لا تُستنتج من طرح وقتين في الشاشة.
    duration_seconds = serializers.SerializerMethodField()

    def get_duration_seconds(self, obj):
        if not obj.started_at or not obj.finished_at:
            return None
        return max(0, int((obj.finished_at - obj.started_at).total_seconds()))

    # نطاق الملف صريحًا: كل نسخ الجدول نسخ كاملة للتنصيب (كل الشركات)،
    # واسم الملف يحمل الشركة التي طلبتها. الشاشة كانت تعرضها كأنها «نسخة
    # الشركة» — وهذا وهم عزل. التصدير المشفّر بكلمة سر هو نسخة الشركة وحدها.
    scope = serializers.SerializerMethodField()
    scope_label = serializers.SerializerMethodField()

    def get_scope(self, obj):
        return "full_install"

    def get_scope_label(self, obj):
        from .services import FULL_INSTALL_BACKUP_LABEL

        return FULL_INSTALL_BACKUP_LABEL

    # محتوى الحزمة (قاعدة/مرفقات/مفاتيح/ترخيص) وما غاب منها: من السطر
    # الثاني في ملف بصمة النسخة بجوارها — بلا فك تشفير.
    package = serializers.SerializerMethodField()
    # اسم الملف ونص الخطأ الخام (بمسارات الوجهة الثانية) بيانات إدارة:
    # تُعرض لمدير النسخ على مستوى الشركة وحده، لا لأي حامل backup:view.
    filename = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()
    secondary_error = serializers.SerializerMethodField()

    def get_filename(self, obj):
        return obj.filename if _company_wide(self) else None

    def get_error(self, obj):
        if not obj.error:
            return ""
        return obj.error if _company_wide(self) else SAFE_RUN_ERROR

    def get_secondary_error(self, obj):
        if not obj.secondary_error:
            return ""
        return obj.secondary_error if _company_wide(self) else SAFE_SECONDARY_ERROR

    def get_package(self, obj):
        if not obj.filename or not _company_wide(self):
            return None
        from .services import read_backup_package_info, safe_backup_path

        return read_backup_package_info(safe_backup_path(obj.filename))

    class Meta:
        model = BackupRun
        fields = [
            "id",
            "scope",
            "scope_label",
            "company",
            "schedule",
            "filename",
            "size_bytes",
            "status",
            "status_display",
            "error",
            "attempts",
            "secondary_status",
            "secondary_error",
            "remote_status",
            "remote_error",
            "package",
            "started_at",
            "finished_at",
            "duration_seconds",
        ]
        read_only_fields = fields


class CompanyBackupSerializer(serializers.ModelSerializer):
    """صف نسخة شركة — للعرض في الشاشة (بلا مسار ملف على الخادم)."""

    status_display = serializers.CharField(source="get_status_display", read_only=True)
    size_display = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default="")
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = CompanyBackup
        fields = [
            "id",
            "company",
            "filename",
            "size_bytes",
            "size_display",
            "rows_count",
            "files_count",
            "status",
            "status_display",
            "error",
            "created_by",
            "created_by_name",
            "created_at",
            "restored_at",
            "download_url",
        ]
        read_only_fields = fields

    def get_size_display(self, obj):
        size = obj.size_bytes or 0
        for unit, factor in (("م.ب", 1024 * 1024), ("ك.ب", 1024)):
            if size >= factor:
                return f"{size / factor:.1f} {unit}"
        return f"{size} بايت"

    def get_download_url(self, obj):
        return f"/api/backup/company-backups/{obj.pk}/download/"
