from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import BackupRun, BackupSchedule


class BackupScheduleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    frequency_display = serializers.CharField(source="get_frequency_display", read_only=True)
    weekday_display = serializers.CharField(source="get_weekday_display", read_only=True)
    next_due_at = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()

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

    class Meta:
        model = BackupRun
        fields = [
            "id",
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
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields
