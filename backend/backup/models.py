"""نماذج النسخ الاحتياطي والتصفير — طلب تصفير واحد لكل تأكيد.

طلب الاستعادة نفس الفكرة: الملف المرفوع يُحجز ببصمته في مجلد خاص،
ويُصدر رمز لمرة واحدة، ولا يحدث التبديل إلا بتأكيد من مشرف عام.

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

    def _latest_occurrence(self, now):
        """آخر موعد مجدول حلّ بالفعل، حتى لو كان في اليوم/الأسبوع السابق."""
        import datetime

        candidate_date = now.date()
        if self.frequency == self.FREQUENCY_WEEKLY and self.weekday is not None:
            candidate_date -= datetime.timedelta(days=(now.weekday() - self.weekday) % 7)
        candidate = datetime.datetime.combine(candidate_date, self.time_of_day, tzinfo=now.tzinfo)
        if candidate > now:
            weekly = self.frequency == self.FREQUENCY_WEEKLY and self.weekday is not None
            candidate -= datetime.timedelta(days=7 if weekly else 1)
        return candidate

    def _occurrence_counts(self, occurrence):
        """موعد قبل يوم إنشاء الجدول لا يُحسب فائتًا على جدول جديد."""
        from django.utils import timezone

        return self.created_at is None or occurrence.date() >= timezone.localtime(self.created_at).date()

    def is_due(self, now=None):
        """مستحق إذا فات موعده ولم تنجح نسخة منذ ذلك الموعد.

        لا يقتصر الاستحقاق على يوم الموعد نفسه: إن كان الجهاز مطفأً
        وقت النسخة الأسبوعية ثم عاد في اليوم التالي، تظل النسخة
        مستحقة للتعويض بدل انتظار أسبوع كامل. وكذلك اليومية التي
        فاتت أمس تظل مستحقة قبل موعد اليوم.
        """
        from django.utils import timezone

        if not self.is_active:
            return False
        now = timezone.localtime(now or timezone.now())
        if self.next_retry_at:
            return now >= timezone.localtime(self.next_retry_at)
        latest = self._latest_occurrence(now)
        if not self._occurrence_counts(latest):
            return False
        return self.last_success_at is None or timezone.localtime(self.last_success_at) < latest

    def next_due_at(self, now=None):
        """موعد التشغيل التالي (أو المستحق المتأخر) بالتوقيت المحلي."""
        import datetime

        from django.utils import timezone

        if not self.is_active:
            return None
        if self.next_retry_at:
            return timezone.localtime(self.next_retry_at)
        now = timezone.localtime(now or timezone.now())
        latest = self._latest_occurrence(now)
        if self._occurrence_counts(latest) and (
            self.last_success_at is None or timezone.localtime(self.last_success_at) < latest
        ):
            return latest
        weekly = self.frequency == self.FREQUENCY_WEEKLY and self.weekday is not None
        period = datetime.timedelta(days=7 if weekly else 1)
        return latest + period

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
    # الأساسية نجحت والثانية (الخارجية) فشلت: ليست فشلًا كاملًا، وليست
    # نجاحًا — نسخة واحدة على نفس الجهاز ليست نسخة.
    STATUS_PARTIAL = "PARTIAL"
    STATUS_CHOICES = (
        (STATUS_RUNNING, "جارٍ"),
        (STATUS_OK, "ناجحة"),
        (STATUS_FAILED, "فاشلة"),
        (STATUS_PARTIAL, "جزئية — الأساسية نجحت والثانية فشلت"),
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
    # إعادة محاولة الوجهة الثانية وحدها (بلا pg_dump جديد): النسخة
    # الأساسية سليمة، والمفقود هو النسخة الخارجية.
    secondary_attempts = models.PositiveIntegerField("محاولات النسخة الثانية", default=0)
    secondary_retry_at = models.DateTimeField("إعادة محاولة النسخة الثانية", null=True, blank=True)
    secondary_retry_exhausted = models.BooleanField("توقفت إعادة محاولة الثانية", default=False)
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
    # نسخة الشركة وحدها (تصدير مشفّر) لمدير غير مالك: النسخة الكاملة
    # تحتوي كل الشركات ولا ينزّلها إلا المشرف العام.
    company_backup_filename = models.CharField("ملف نسخة الشركة", max_length=128, blank=True, default="")
    # مهلة رابط نسخة الشركة مستقلة عن مهلة رمز التصفير: الرمز للتأكيد
    # (دقائق)، والرابط لتنزيل نسخة يستعيد منها المدير بعد المسح (أيام).
    # كان الرابط يورث مهلة الرمز فيموت بعد 10 دقائق ويبقى المدير بلا
    # مسار إلى نسخته. و`company_backup_received_at` يُغلق الرابط فور
    # تأكيد الاستلام، فلا يبقى مفتاحًا مفتوحًا لبقية المدة.
    company_backup_expires_at = models.DateTimeField("انتهاء صلاحية رابط نسخة الشركة", null=True, blank=True)
    company_backup_downloaded_at = models.DateTimeField("آخر تنزيل لنسخة الشركة", null=True, blank=True)
    company_backup_received_at = models.DateTimeField("تأكيد استلام نسخة الشركة", null=True, blank=True)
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


class CompanyRestoreRecord(models.Model):
    """بصمة كل حزمة شركة استُعيدت على هذا التنصيب.

    استرجاع الحزمة نفسها مرتين يكرّر بيانات الشركة كاملة بصمت: شركتان
    متطابقتان، أو استبدال حديث بنسخة قديمة بضغطة ثانية. البصمة تجعل
    التكرار قرارًا صريحًا (allow_repeat) لا نتيجة إعادة محاولة.
    """

    fingerprint = models.CharField("بصمة الحزمة", max_length=64, db_index=True)
    filename = models.CharField("اسم الملف", max_length=255, blank=True, default="")
    source_company_id = models.PositiveIntegerField("معرّف الشركة في الحزمة", null=True, blank=True)
    source_company_name = models.CharField("اسم الشركة في الحزمة", max_length=255, blank=True, default="")
    company = models.ForeignKey(
        "core.Company",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="restore_records",
        verbose_name="الشركة الناتجة",
    )
    replaced = models.BooleanField("استبدال شركة قائمة", default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="company_restore_records",
        verbose_name="الفاعل",
    )
    created_at = models.DateTimeField("وقت الاسترجاع", auto_now_add=True)

    class Meta:
        verbose_name = "سجل استرجاع شركة"
        verbose_name_plural = "سجلات استرجاع الشركات"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.filename or self.fingerprint[:12]} — {self.created_at:%Y-%m-%d %H:%M}"


class RestoreRequest(models.Model):
    """طلب استعادة معلّق بانتظار التأكيد (رمز + كلمة سر المشرف + اسم القاعدة).

    الاستعادة تستبدل قاعدة البيانات كلها — كل الشركات — فلا تُنفَّذ
    بطلب واحد: الملف يُرفع ويُتحقق منه ويُحجز في مجلد خاص (0600)
    ببصمة SHA-256، ويُعاد رمز لمرة واحدة (10 دقائق) لا تُخزَّن منه
    إلا تجزئته. خطوة التأكيد تشترط الرمز + كلمة سر مشرف عام + كتابة
    اسم قاعدة البيانات حرفيًا، ثم تطابق بصمة الملف المحجوز.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المستخدم",
        related_name="restore_requests",
    )
    token_hash = models.CharField("تجزئة الرمز", max_length=64, unique=True, db_index=True)
    filename = models.CharField("اسم الملف المرفوع", max_length=255)
    # مسار الملف المحجوز بين الخطوتين — داخل مجلد خاص أنشأه mkdtemp باسم عشوائي.
    staged_path = models.CharField("مسار الملف المحجوز", max_length=1024)
    size_bytes = models.BigIntegerField("حجم الملف (بايت)", default=0)
    sha256 = models.CharField("بصمة الملف SHA-256", max_length=64)
    database_name = models.CharField("اسم قاعدة البيانات المطلوب كتابته", max_length=128)
    created_at = models.DateTimeField("وقت الطلب", auto_now_add=True)
    expires_at = models.DateTimeField("تنتهي الصلاحية")
    used_at = models.DateTimeField("وقت التنفيذ", null=True, blank=True)

    class Meta:
        verbose_name = "طلب استعادة"
        verbose_name_plural = "طلبات الاستعادة"
        ordering = ("-created_at",)

    def __str__(self):
        return f"استعادة {self.filename} — {self.created_at:%Y-%m-%d %H:%M}"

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


class CompanyBackup(models.Model):
    """نسخة احتياطية لشركة واحدة — فهرس الملفات المحفوظة على الخادم.

    النسخة الكاملة (BackupRun) تخص قاعدة البيانات كلها. هذه تخص شركة
    واحدة: تُصدَّر من صفوفها وحدها، وتُسترجع إلى شركة جديدة (أو استبدال
    برمز تأكيد)، فلا ترى شركة بيانات شركة أخرى ولا العكس.

    الملف نفسه يُحفظ في مجلد نسخ الشركة (backup_dir()/companies/c<id>/)
    خارج مجلد البرنامج، وهذا الصف يحمل بصمته وحجمه ونتيجة آخر استرجاع
    منه. لا يُحفظ أي سر في الملف: كلمات المرور والتوكنات مستثناة.
    """

    STATUS_OK = "OK"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = (
        (STATUS_OK, "ناجحة"),
        (STATUS_FAILED, "فاشلة"),
    )

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="company_backups",
    )
    filename = models.CharField("اسم الملف", max_length=255)
    size_bytes = models.BigIntegerField("الحجم (بايت)", default=0)
    sha256 = models.CharField("بصمة الملف SHA-256", max_length=64, blank=True, default="")
    scope = models.CharField("النطاق", max_length=16, default="company")
    rows_count = models.PositiveIntegerField("عدد الصفوف", default=0)
    files_count = models.PositiveIntegerField("عدد المرفقات", default=0)
    status = models.CharField("الحالة", max_length=10, choices=STATUS_CHOICES, default=STATUS_OK)
    error = models.TextField("الخطأ", blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="company_backups",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    restored_at = models.DateTimeField("آخر استرجاع منها", null=True, blank=True)

    class Meta:
        verbose_name = "نسخة احتياطية لشركة"
        verbose_name_plural = "نسخ الشركات الاحتياطية"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.filename} — {self.company}"
