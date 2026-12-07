from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import BackupRun, BackupSchedule


class BackupScheduleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    frequency_display = serializers.CharField(source="get_frequency_display", read_only=True)
    weekday_display = serializers.CharField(source="get_weekday_display", read_only=True)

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
            "created_at",
        ]
        read_only_fields = ["id", "last_run_at", "created_at"]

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
            "secondary_status",
            "secondary_error",
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields
