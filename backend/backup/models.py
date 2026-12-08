"""نماذج النسخ الاحتياطي والتصفير — طلب تصفير واحد لكل تأكيد.

طلب التصفير رمز لمرة واحدة (10 دقائق) يربط التصفير بنسخة احتياطية
تلقائية أُخذت لحظة الطلب، وباسم الشركة المطلوب كتابته، وبكلمة سر
مدير الشركة التي تُتحقق عند التأكيد. الرمز نفسه لا يُخزَّن —
يُخزَّن تجزئة SHA-256 منه فقط.
"""

from django.conf import settings
from django.db import models


class BackupSchedule(models.Model):
    """جدول نسخ احتياطي مجدول — يُنفَّذ بالأمر run_scheduled_backups
    (يُشغَّل من cron في لينكس أو Task Scheduler في ويندوز)."""

    FREQUENCY_DAILY = "daily"
    FREQUENCY_WEEKLY = "weekly"
    FREQUENCY_CHOICES = (
        (FREQUENCY_DAILY, "يوميًا"),
        (FREQUENCY_WEEKLY, "أسبوعيًا"),
    )
    WEEKDAY_CHOICES = (
        (0, "الاثنين"),
        (1, "الثلاثاء"),
        (2, "الأربعاء"),
        (3, "الخميس"),
        (4, "الجمعة"),
        (5, "السبت"),
        (6, "الأحد"),
    )

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="backup_schedules",
    )
    frequency = models.CharField(
        "التكرار",
        max_length=10,
        choices=FREQUENCY_CHOICES,
        default=FREQUENCY_DAILY,
    )
    weekday = models.PositiveSmallIntegerField(
        "يوم الأسبوع (للأسبوعي)",
        choices=WEEKDAY_CHOICES,
        null=True,
        blank=True,
        help_text="0 = الاثنين … 6 = الأحد. يُترك فارغًا لليومي.",
    )
    time_of_day = models.TimeField("وقت التنفيذ", default="02:00")
    keep_n = models.PositiveIntegerField(
        "الاحتفاظ بآخر N نسخة",
        default=7,
    )
    is_active = models.BooleanField("مفعّل", default=True)
    last_run_at = models.DateTimeField("آخر محاولة تشغيل", null=True, blank=True)
    last_success_at = models.DateTimeField("آخر نسخة ناجحة", null=True, blank=True)
    last_status = models.CharField("آخر حالة", max_length=10, blank=True, default="")
    last_error = models.TextField("آخر خطأ", blank=True, default="")
    consecutive_failures = models.PositiveIntegerField("فشل متتالٍ", default=0)
    next_retry_at = models.DateTimeField("إعادة المحاولة التالية", null=True, blank=True)
    created_at = models.DateTimeField("أنشئ", auto_now_add=True)

    class Meta:
        verbose_name = "جدول نسخ احتياطي"
        verbose_name_plural = "جداول النسخ الاحتياطي"
        ordering = ("company", "-is_active", "time_of_day")

    def __str__(self):
        freq = dict(self.FREQUENCY_CHOICES).get(self.frequency, self.frequency)
        return f"نسخ {freq} {self.time_of_day} — {self.company}"

    def is_due(self, now=None):
        """مستحق إذا حلّ وقته ولم تنجح نسخة اليوم، أو حان وقت إعادة محاولة فاشلة."""
        from django.utils import timezone

        if not self.is_active:
            return False
        now = timezone.localtime(now or timezone.now())
        if self.next_retry_at:
            return now >= timezone.localtime(self.next_retry_at)
        if self.last_success_at and timezone.localtime(self.last_success_at).date() == now.date():
            return False
        if self.frequency == self.FREQUENCY_WEEKLY:
            if self.weekday is not None and now.weekday() != self.weekday:
                return False
        return now.time() >= self.time_of_day

    def next_due_at(self, now=None):
        """موعد التشغيل التالي (أو المستحق المتأخر) بالتوقيت المحلي."""
        import datetime

        from django.utils import timezone

        if not self.is_active:
            return None
        if self.next_retry_at:
            return timezone.localtime(self.next_retry_at)
        now = timezone.localtime(now or timezone.now())
        candidate = datetime.datetime.combine(now.date(), self.time_of_day, tzinfo=now.tzinfo)
        if self.frequency == self.FREQUENCY_WEEKLY and self.weekday is not None:
            candidate += datetime.timedelta(days=(self.weekday - now.weekday()) % 7)
        period = datetime.timedelta(days=7 if self.frequency == self.FREQUENCY_WEEKLY else 1)
        if candidate <= now and self.last_success_at:
            if timezone.localtime(self.last_success_at) >= candidate:
                candidate += period
        return candidate

    def is_overdue(self, now=None, grace_hours=2):
        """المجدول الخارجي غالبًا لا يعمل: استحقاق قديم بلا محاولة بعده."""
        import datetime

        from django.utils import timezone

        if not self.is_active:
            return False
        now = timezone.localtime(now or timezone.now())
        due = self.next_due_at(now)
        if due is None or due > now - datetime.timedelta(hours=grace_hours):
            return False
        # محاولة بعد الاستحقاق (حتى لو فشلت) تثبت أن المجدول يعمل؛
        # الفشل نفسه له تنبيه مستقل.
        return self.last_run_at is None or timezone.localtime(self.last_run_at) < due


class BackupRun(models.Model):
    """سجل تشغيل نسخة مجدولة (ناجحة أو فاشلة)."""

    STATUS_RUNNING = "RUNNING"
    STATUS_OK = "OK"
    STATUS_FAILED = "FAILED"
    STATUS_SKIPPED = "SKIPPED"
    STATUS_CHOICES = (
        (STATUS_RUNNING, "جارٍ"),
        (STATUS_OK, "ناجحة"),
        (STATUS_FAILED, "فاشلة"),
        (STATUS_SKIPPED, "تم تخطيها — تشغيل آخر جارٍ"),
    )

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="backup_runs",
    )
    schedule = models.ForeignKey(
        BackupSchedule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الجدول",
        related_name="runs",
    )
    filename = models.CharField("ملف النسخة", max_length=128, blank=True, default="")
    size_bytes = models.BigIntegerField("الحجم (بايت)", null=True, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_RUNNING,
    )
    error = models.TextField("الخطأ", blank=True, default="")
    attempts = models.PositiveIntegerField("عدد المحاولات", default=1)
    secondary_status = models.CharField("حالة النسخة الثانية", max_length=16, blank=True, default="")
    secondary_error = models.TextField("خطأ النسخة الثانية", blank=True, default="")
    started_at = models.DateTimeField("بدأ", auto_now_add=True)
    finished_at = models.DateTimeField("انتهى", null=True, blank=True)

    class Meta:
        verbose_name = "تشغيل نسخة احتياطية"
        verbose_name_plural = "سجل تشغيل النسخ الاحتياطية"
        ordering = ("-started_at",)

    def __str__(self):
        return f"{self.filename or 'تشغيل'} — {self.status} — {self.started_at:%Y-%m-%d %H:%M}"


class ResetRequest(models.Model):
    """طلب تصفير معلّق بانتظار التأكيد (كلمة السر + كتابة اسم الشركة)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المستخدم",
        related_name="reset_requests",
    )
    token_hash = models.CharField(
        "تجزئة الرمز",
        max_length=64,
        unique=True,
        db_index=True,
    )
    company_name = models.CharField("اسم الشركة المطلوب كتابته", max_length=255)
    company_id = models.PositiveIntegerField("معرّف الشركة", null=True, blank=True)
    # النسخة الاحتياطية التلقائية التي أُخذت لحظة الطلب.
    backup_filename = models.CharField("ملف النسخة الاحتياطية", max_length=128)
    backup_size = models.BigIntegerField("حجم النسخة (بايت)", default=0)
    backup_created_at = models.DateTimeField("وقت إنشاء النسخة")
    created_at = models.DateTimeField("وقت الطلب", auto_now_add=True)
    expires_at = models.DateTimeField("تنتهي الصلاحية")
    used_at = models.DateTimeField("وقت التنفيذ", null=True, blank=True)

    class Meta:
        verbose_name = "طلب تصفير"
        verbose_name_plural = "طلبات التصفير"
        ordering = ("-created_at",)

    def __str__(self):
        return f"تصفير {self.company_name} — {self.created_at:%Y-%m-%d %H:%M}"

    @property
    def is_used(self):
        return self.used_at is not None


class BackupSettings(models.Model):
    """إعدادات النسخ الاحتياطي لشركة — وجهة ثانية على درايف آخر."""

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="backup_settings",
    )
    secondary_dir = models.CharField("مجلد النسخة الثانية", max_length=512, blank=True, default="")
    last_secondary_status = models.CharField("آخر حالة نسخة ثانية", max_length=16, blank=True, default="")
    last_secondary_error = models.TextField("آخر خطأ نسخة ثانية", blank=True, default="")
    last_secondary_at = models.DateTimeField("آخر نسخة ثانية", null=True, blank=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "إعدادات النسخ الاحتياطي"
        verbose_name_plural = "إعدادات النسخ الاحتياطي"

    def __str__(self):
        return f"نسخ {self.company}: {self.secondary_dir or 'بدون وجهة ثانية'}"
