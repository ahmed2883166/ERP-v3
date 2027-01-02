"""نماذج الموارد البشرية — النواة.

مصممة على آلية البرنامج القديم نفسه (نفس الكيانات والضوابط)،
بكود جديد كليًا: ملف موظف، إدارات ووظائف، عقود وتاريخ رواتب،
عناصر مرتب، حضور وإجازات، سلف، مجموعات قواعد مؤرخة، جداول ضريبية
مؤرخة الإصدار، دورات مرتبات ونتائجها وترحيلها وصرفها وتسوياتها.
"""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField
from django.db.models import F, Func, Q, Value
from django.utils import timezone

from core.country_features import is_feature_available
from core.fields import EncryptedCharField
from countries.services import contract_type_entry, has_income_tax


# ترتيب الموظفين في الكشوفات (طلب أحمد ٧:٢٣ م): تاريخ التعيين أولًا (الأقدم
# الأول) ثم الكود كفاصل ثابت بين موظفين بنفس تاريخ التعيين. ثابت واحد يستخدمه
# كل موديل وكويري بيطلّع صفوف موظفين، عشان الشاشة والكشف المطبوع وملف التحويل
# البنكي يطلعوا بنفس الترتيب.
EMPLOYEE_ORDER = ("employee__hire_date", "employee__code")


class CompanyScopedModel(models.Model):
    """أساس مشترك للنماذج المرتبطة بالشركة."""

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT)

    class Meta:
        abstract = True


class Department(CompanyScopedModel):
    """إدارة أو قسم تنظيمي داخل الشركة."""

    code = models.CharField("الكود", max_length=30)
    name_ar = models.CharField("الاسم", max_length=160)
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    is_active = models.BooleanField("نشطة", default=True)

    class Meta:
        ordering = ("code",)
        constraints = [models.UniqueConstraint(fields=("company", "code"), name="uq_hr_department_code")]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.parent_id and self.parent.company_id != self.company_id:
            raise ValidationError({"parent": "الإدارة الأعلى يجب أن تتبع نفس الشركة."})
        ancestor = self.parent
        visited = set()
        while ancestor:
            if ancestor.pk in visited:
                raise ValidationError({"parent": "يوجد تسلسل إداري دائري."})
            visited.add(ancestor.pk)
            if self.pk and ancestor.pk == self.pk:
                raise ValidationError({"parent": "لا يمكن تكوين دورة في التسلسل الإداري."})
            ancestor = ancestor.parent

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class JobGrade(CompanyScopedModel):
    """درجة وظيفية موحدة يمكن ربطها بعدة مسميات."""

    code = models.CharField("الكود", max_length=30)
    name_ar = models.CharField("الاسم", max_length=120)
    min_salary = models.DecimalField("الحد الأدنى للراتب", max_digits=18, decimal_places=4, null=True, blank=True)
    max_salary = models.DecimalField("الحد الأقصى للراتب", max_digits=18, decimal_places=4, null=True, blank=True)
    description = models.TextField("الوصف", blank=True)
    is_active = models.BooleanField("نشطة", default=True)

    class Meta:
        ordering = ("code",)
        constraints = [
            models.UniqueConstraint(fields=("company", "code"), name="uq_hr_job_grade_code"),
            models.CheckConstraint(
                condition=Q(min_salary__isnull=True)
                | Q(max_salary__isnull=True)
                | Q(max_salary__gte=models.F("min_salary")),
                name="ck_hr_job_grade_salary_range",
            ),
        ]

    def clean(self):
        super().clean()
        if self.min_salary is not None and self.min_salary < 0:
            raise ValidationError({"min_salary": "الحد الأدنى للراتب لا يمكن أن يكون سالبًا."})
        if self.max_salary is not None and self.max_salary < 0:
            raise ValidationError({"max_salary": "الحد الأقصى للراتب لا يمكن أن يكون سالبًا."})
        if self.min_salary is not None and self.max_salary is not None and self.max_salary < self.min_salary:
            raise ValidationError({"max_salary": "الحد الأقصى أقل من الحد الأدنى."})

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class JobPosition(CompanyScopedModel):
    """المسمى الوظيفي ووصفه وطاقته المعتمدة."""

    code = models.CharField("الكود", max_length=30)
    name_ar = models.CharField("الاسم", max_length=160)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT)
    grade = models.ForeignKey(
        JobGrade,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="positions",
    )
    job_level = models.CharField("المستوى الوظيفي", max_length=80, blank=True)
    description = models.TextField("الوصف الوظيفي", blank=True)
    approved_headcount = models.PositiveIntegerField("العدد المعتمد", default=0)
    is_active = models.BooleanField("نشطة", default=True)

    class Meta:
        ordering = ("code",)
        constraints = [models.UniqueConstraint(fields=("company", "code"), name="uq_hr_position_code")]

    def clean(self):
        super().clean()
        if self.department_id and self.department.company_id != self.company_id:
            raise ValidationError({"department": "الإدارة يجب أن تتبع نفس الشركة."})
        if self.grade_id and self.grade.company_id != self.company_id:
            raise ValidationError({"grade": "الدرجة يجب أن تتبع نفس الشركة."})

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


def employee_service_window(employee):
    """نافذة خدمة الموظف: (أول يوم خدمة، آخر يوم خدمة أو None للمفتوحة).

    آخر يوم = أقرب تاريخ خروج مسجَّل (إنهاء الخدمة أو الإحالة للمعاش).
    الحضور والإجازات خارجه سجلات لفترة لا يعمل فيها الموظف.
    """
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    exits = []
    for day in (employee.termination_date, employee.pension_date):
        if day is None:
            continue
        exits.append(date.fromisoformat(day) if isinstance(day, str) else day)
    return hire, (min(exits) if exits else None)


def assert_inside_service_window(employee, first_day, last_day, field, label):
    """يرفض سجلًا يقع قبل التعيين أو بعد نهاية الخدمة (بند M-060).

    كان الحضور والإجازة يُقبلان بأي تاريخ: أيام قبل التعيين تُخصم من
    الرصيد وتحسب في الغياب، وأيام بعد نهاية الخدمة تدخل تقارير فترة لا
    خدمة فيها. الفحص هنا لأن شاشة الإدارة والاستيراد يمشيان على clean().
    """
    hire, exit_date = employee_service_window(employee)
    if isinstance(first_day, str):
        first_day = date.fromisoformat(first_day)
    if isinstance(last_day, str):
        last_day = date.fromisoformat(last_day)
    if hire and first_day and first_day < hire:
        raise ValidationError({field: f"{label} قبل تاريخ التعيين ({hire}) — الموظف لم يكن على رأس العمل."})
    if exit_date and last_day and last_day > exit_date:
        raise ValidationError({field: f"{label} بعد نهاية الخدمة ({exit_date}) — لا سجل خدمة بعد هذا التاريخ."})


class Employee(CompanyScopedModel):
    """ملف الموظف — البيانات الوظيفية والتعاقدية والمالية."""

    class EmploymentStatus(models.TextChoices):
        PERMANENT = "permanent", "دائم"
        TEMPORARY = "temporary", "مؤقت"
        PROBATION = "probation", "تحت الاختبار"
        RESIGNED = "resigned", "مستقيل"
        RETIRED = "retired", "معاش"
        UNPAID_LEAVE = "unpaid_leave", "إجازة بدون راتب"

    class ContractType(models.TextChoices):
        PERMANENT = "permanent", "دائم"
        FIXED = "fixed", "محدد المدة"
        TEMPORARY = "temporary", "مؤقت"
        PART_TIME = "part_time", "دوام جزئي"

    class Status(models.TextChoices):
        ACTIVE = "active", "نشط"
        LEAVE = "leave", "في إجازة"
        UNPAID_LEAVE = "unpaid_leave", "إجازة بدون راتب"
        SUSPENDED = "suspended", "موقوف"
        RESIGNED = "resigned", "مستقيل"
        RETIRED = "retired", "معاش"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="hr_employee_profiles",
    )
    code = models.CharField("الكود", max_length=30)
    # كود الموظف على جهاز البصمة (اختياري — بلا جهاز لا أثر له).
    device_code = models.CharField("كود جهاز البصمة", max_length=64, blank=True)
    full_name_ar = models.CharField("الاسم بالعربية", max_length=180)
    full_name_en = models.CharField("الاسم بالإنجليزية", max_length=180, blank=True)
    birth_date = models.DateField("تاريخ الميلاد", null=True, blank=True)
    # مشفَّر عند التخزين (Fernet — انظر core/fields.py): القيمة في قاعدة
    # البيانات نص مشفر ببادئة "enc:v1:"، وتُفك عند القراءة تلقائيًا.
    national_id = EncryptedCharField("الرقم القومي / الهوية", max_length=40, blank=True)
    # بصمة بحث للرقم القومي (HMAC-SHA256): التشفير غير حتمي فلا يُبحث في
    # العمود المشفّر. تُملأ من national_id عند الحفظ، والبحث يطابقها تامًّا
    # بلا فك تشفير أي صف.
    national_id_bidx = models.CharField("بصمة الرقم القومي", max_length=64, blank=True, db_index=True, editable=False)
    # إعادة تعيين نفس الشخص: السجل الجديد يشير للسجل القديم المغلق بتسوية.
    previous_employee = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rehired_employees",
        verbose_name="السجل السابق (إعادة تعيين)",
    )
    is_insured = models.BooleanField("خاضع للتأمينات", default=False)
    is_gosi_new_law = models.BooleanField(
        "مشمول بالنظام الجديد لـ GOSI (أول تسجيل في 3 يوليو 2024 أو بعده)",
        default=False,
        help_text="يحدد شريحة المعاش المتصاعدة (9.5% ← 11%) بدل الثابتة 9% للشركات السعودية.",
    )
    insurance_wage = models.DecimalField("الأجر التأميني", max_digits=18, decimal_places=4, default=0)
    is_saudi_national = models.BooleanField(
        "سعودي الجنسية",
        default=False,
        help_text="يؤثر في اشتراكات GOSI للشركات السعودية فقط.",
    )
    employment_status = models.CharField(
        "الموقف الوظيفي",
        max_length=24,
        choices=EmploymentStatus.choices,
        default=EmploymentStatus.PERMANENT,
    )
    pension_date = models.DateField("تاريخ الإحالة للمعاش", null=True, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    phone = models.CharField("الهاتف", max_length=40, blank=True)
    address = models.TextField("العنوان", blank=True)
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="employees")
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT)
    # مركز التكلفة التحليلي للموظف (16 ديسمبر): مصدر بُعد مرتبات الموظف.
    # اختياري — موظف بلا مركز يظهر في سلة «بدون مركز تكلفة» في التقرير.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employees",
        verbose_name="مركز التكلفة",
    )
    position = models.ForeignKey(JobPosition, null=True, blank=True, on_delete=models.PROTECT)
    # بند ٥١ (طبي): الطبيب موظف HR — لا جدول أطباء منفصل. العلامة تميّزه
    # في شاشة الموظفين وتفتح له تبويب «الأطباء»، فيبقى العقد والمرتب
    # والحضور في سجل واحد لكل شخص (لا تكرار ملفين لنفس الطبيب).
    is_doctor = models.BooleanField("طبيب", default=False)
    medical_specialty = models.CharField("التخصص الطبي", max_length=120, blank=True)
    consultation_fee = models.DecimalField("قيمة الكشف الافتراضية", max_digits=18, decimal_places=2, default=0)
    # حصة الطبيب في إيراد الكشف (بند: تقرير إيراد الطبيب). نسبة على إجمالي
    # الكشف المحتسب له في الفترة، وصفر = بلا حصة. لا تُصرف من المرتبات
    # تلقائيًا: التقرير يبيّنها، وقرار صرفها يمر بدورة المرتبات.
    doctor_share_pct = models.DecimalField("نسبة حصة الطبيب من الكشف %", max_digits=7, decimal_places=4, default=0)
    manager = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="direct_reports",
    )
    contract_type = models.CharField(
        "نوع العقد",
        max_length=16,
        choices=ContractType.choices,
        default=ContractType.PERMANENT,
    )
    hire_date = models.DateField("تاريخ التعيين")
    contract_end_date = models.DateField("نهاية العقد", null=True, blank=True)
    termination_date = models.DateField("تاريخ انتهاء الخدمة", null=True, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    basic_salary = models.DecimalField("الراتب الأساسي", max_digits=18, decimal_places=4, default=0)
    currency = models.ForeignKey("core.Currency", on_delete=models.PROTECT)
    payment_method = models.CharField(
        "طريقة الصرف",
        max_length=12,
        choices=(("bank", "تحويل بنكي"), ("cash", "نقدي")),
        default="bank",
    )
    bank_name = models.CharField("البنك", max_length=120, blank=True)
    # مشفَّر عند التخزين مثل الرقم القومي (انظر core/fields.py).
    bank_account = EncryptedCharField("رقم الحساب البنكي", max_length=40, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="hr_employees_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = [
            models.UniqueConstraint(fields=("company", "code"), name="uq_hr_employee_code"),
            models.UniqueConstraint(
                fields=("company", "device_code"),
                condition=Q(device_code__gt=""),
                name="uq_hr_employee_device_code",
            ),
            models.UniqueConstraint(
                fields=("company", "user"),
                condition=Q(user__isnull=False),
                name="uq_hr_employee_company_user",
            ),
            # الرقم القومي فريد بين السجلات المفتوحة فقط — على مستوى قاعدة
            # البيانات، فالفحص في clean() وحده لا يحمي من طلبين متزامنين.
            models.UniqueConstraint(
                fields=("company", "national_id_bidx"),
                condition=~Q(employment_status__in=("resigned", "retired")) & ~Q(national_id_bidx=""),
                name="uq_hr_employee_open_national_id",
            ),
        ]
        indexes = [
            models.Index(fields=("company", "status", "branch"), name="hr_employee_scope_idx"),
        ]

    def save(self, *args, **kwargs):
        from core.fields import blind_index

        # البصمة تُشتق من القيمة الصريحة في كل حفظ: لا تبقى قديمة بعد تعديل
        # الرقم، ولا تُحسب في أي مسار كتابة آخر.
        self.national_id_bidx = blind_index(self.national_id)
        # حفظ انتقائي للرقم وحده كان يترك البصمة القديمة في القاعدة (الحقل
        # غير مشمول في update_fields)، فيضيع البحث بالرقم الجديد.
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "national_id" in update_fields:
            kwargs["update_fields"] = tuple(update_fields) + ("national_id_bidx",)
        if not self.currency_id and self.company_id:
            self.currency_id = self.company.currency_id
        if self.pk:
            previous_salary = type(self).objects.filter(pk=self.pk).values_list("basic_salary", flat=True).first()
            if (
                previous_salary is not None
                and previous_salary != self.basic_salary
                and not getattr(self, "_salary_history_update", False)
            ):
                raise ValidationError(
                    {
                        "basic_salary": "لا تعدّل الراتب الأساسي مباشرة؛ سجّل التغيير "
                        "من إجراء تغيير الراتب لضمان حفظ الأثر التاريخي.",
                    }
                )
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        for field in ("department", "position", "manager", "cost_center"):
            value = getattr(self, field, None)
            if value and value.company_id != self.company_id:
                raise ValidationError({field: "يجب أن يتبع نفس الشركة."})
        # L-024: الإدارة التابعة لفرع آخر كانت تُقبل، فيظهر الموظف في تقارير
        # إدارة لا تخص فرعه. إدارة بلا فرع (شركة كاملة) تجوز.
        if self.department_id and self.branch_id and self.department.branch_id:
            if self.department.branch_id != self.branch_id:
                raise ValidationError({"department": "الإدارة تتبع فرعًا آخر غير فرع الموظف."})
        # L-024: مدير = نفسه، أو سلسلة مديرين دائرية (أ ← ب ← أ)، كانت تُقبل
        # فتنكسر تقارير التسلسل الإداري ومسار اعتماد الإجازة بلا نهاية.
        if self.manager_id:
            if self.pk and self.manager_id == self.pk:
                raise ValidationError({"manager": "لا يكون الموظف مديرًا لنفسه."})
            seen = {self.pk} if self.pk else set()
            ancestor = self.manager
            depth = 0
            while ancestor is not None and depth < 50:
                if ancestor.pk in seen:
                    raise ValidationError({"manager": "سلسلة المديرين فيها دورة — الموظف يظهر مديرًا لنفسه."})
                seen.add(ancestor.pk)
                ancestor = ancestor.manager
                depth += 1
        if self.currency_id and self.company_id and self.currency_id != self.company.currency_id:
            raise ValidationError({"currency": "عملة راتب الموظف يجب أن تطابق عملة الشركة."})
        # M-059: تسوية نهاية الخدمة المرحّلة تقفل حالة الخدمة وتواريخها.
        # الفحص هنا لا في المسلسل فقط: شاشة الإدارة والاستيراد بيمشوا على
        # clean()، والمسار الشرعي (ترحيل التسوية) يكتب بـsave(update_fields).
        if self.pk:
            current = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("employment_status", "termination_date", "pension_date", "hire_date")
                .first()
            )
            if current:
                changed = [
                    field
                    for field in ("employment_status", "termination_date", "pension_date", "hire_date")
                    if getattr(self, field) != current[field]
                ]
                if (
                    changed
                    and self.eos_settlements.filter(
                        status__in=(EndOfServiceSettlement.Status.POSTED, EndOfServiceSettlement.Status.PAID)
                    ).exists()
                ):
                    raise ValidationError(
                        {
                            changed[0]: "الموظف له تسوية نهاية خدمة مرحّلة أو مصروفة: اعكس التسوية أولًا "
                            "قبل تعديل حالة الخدمة أو تواريخها — وإلا اختلف المستند عن السجل.",
                        }
                    )
        # إعادة التعيين: السجل السابق مغلق بتسوية، والرقم القومي مطابق.
        closed = (self.EmploymentStatus.RESIGNED, self.EmploymentStatus.RETIRED)
        if self.previous_employee_id:
            previous = self.previous_employee
            if self.pk and previous.pk == self.pk:
                raise ValidationError({"previous_employee": "لا يكون الموظف سجلًا سابقًا لنفسه."})
            if previous.employment_status not in closed:
                raise ValidationError(
                    {"previous_employee": "السجل السابق ما زال على رأس العمل — لا إعادة تعيين قبل إنهاء خدمته."}
                )
            if not previous.eos_settlements.filter(
                status__in=(EndOfServiceSettlement.Status.POSTED, EndOfServiceSettlement.Status.PAID)
            ).exists():
                raise ValidationError(
                    {
                        "previous_employee": "السجل السابق بلا تسوية نهاية خدمة مرحّلة أو مصروفة — "
                        "أغلق خدمته أولًا ثم أعد تعيينه."
                    }
                )
            if self.national_id and previous.national_id and self.national_id != previous.national_id:
                raise ValidationError({"national_id": "الرقم القومي لا يطابق السجل السابق."})
            # حارس دورة: A → B → A كان ممكن يتخزن فتصير السلسلة دائرية.
            seen = {self.pk} if self.pk else set()
            ancestor = self.previous_employee
            depth = 0
            while ancestor is not None and depth < 3:
                if ancestor.pk in seen:
                    raise ValidationError(
                        {"previous_employee": "سلسلة إعادة التعيين فيها دورة — السجل السابق يعود للموظف نفسه."}
                    )
                seen.add(ancestor.pk)
                ancestor = ancestor.previous_employee
                depth += 1
        if self.national_id:
            from core.fields import blind_index

            fingerprint = blind_index(self.national_id)
            open_clash = (
                type(self)
                .objects.filter(company_id=self.company_id, national_id_bidx=fingerprint)
                .exclude(pk=self.pk)
                .exclude(employment_status__in=closed)
            )
            if open_clash.exists():
                raise ValidationError(
                    {"national_id": "يوجد موظف على رأس العمل بنفس الرقم القومي — لا يُفتح سجل ثانٍ له."}
                )
        if self.basic_salary < 0:
            raise ValidationError({"basic_salary": "الراتب الأساسي لا يمكن أن يكون سالبًا."})
        if self.insurance_wage < 0:
            raise ValidationError({"insurance_wage": "الأجر التأميني لا يمكن أن يكون سالبًا."})
        if self.employment_status == self.EmploymentStatus.RETIRED and not self.pension_date:
            raise ValidationError({"pension_date": "أدخل تاريخ الإحالة للمعاش عند اختيار موقف معاش."})
        if self.termination_date and self.termination_date < self.hire_date:
            raise ValidationError({"termination_date": "تاريخ انتهاء الخدمة يسبق تاريخ التعيين."})
        # بنود سعودية (الجنسية ونظام GOSI الجديد) لا تُحفظ لشركة غير سعودية —
        # من جدول بنود البلد الواحد (core/country_features)، لا شرط محلي.
        if (
            self.company_id
            and (self.is_saudi_national or self.is_gosi_new_law)
            and not is_feature_available(self.company.country, "saudi_payroll")
        ):
            raise ValidationError(
                {"is_saudi_national": "«سعودي الجنسية» ونظام GOSI الجديد يخصان الشركات السعودية فقط."}
            )

    def __str__(self):
        return f"{self.code} — {self.full_name_ar}"


class EmployeeContract(models.Model):
    """عقد توظيف موثّق للموظف."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="contracts")
    contract_type = models.CharField(
        "نوع العقد",
        max_length=16,
        choices=Employee.ContractType.choices,
        default=Employee.ContractType.PERMANENT,
    )
    start_date = models.DateField("بداية العقد")
    end_date = models.DateField("نهاية العقد", null=True, blank=True)
    salary = models.DecimalField("الراتب المتعاقد عليه", max_digits=18, decimal_places=4)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-start_date",)
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=models.F("start_date")),
                name="ck_hr_contract_dates",
            ),
        ]

    def clean(self):
        super().clean()
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "تاريخ نهاية العقد لا يمكن أن يسبق تاريخ بدايته."})
        if self.salary is not None and self.salary < 0:
            raise ValidationError({"salary": "راتب العقد لا يمكن أن يكون سالبًا."})
        # L-024: عقدان متداخلان براتبين مختلفين كانا يُقبلان، فلا يُعرف راتب
        # الموظف في تلك الفترة ولا أي عقد يُبنى عليه أجره. التداخل براتب
        # مماثل (تكرار تسجيل) يبقى مسموحًا.
        if self.employee_id and self.start_date:
            window_end = self.end_date or date.max
            overlapping = (
                type(self)
                .objects.filter(employee_id=self.employee_id, start_date__lte=window_end)
                .filter(Q(end_date__isnull=True) | Q(end_date__gte=self.start_date))
            )
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exclude(salary=self.salary).exists():
                raise ValidationError(
                    {
                        "start_date": "يوجد عقد متداخل مع هذه الفترة براتب مختلف — "
                        "أغلق العقد السابق (تاريخ نهاية) أو صحّح راتبه قبل تسجيل عقد جديد.",
                    }
                )


class EmployeeSalaryHistory(models.Model):
    """سجل تاريخي لتغييرات الراتب الأساسي — لا يُعدَّل بأثر رجعي."""

    class ChangeType(models.TextChoices):
        ADJUSTMENT = "adjustment", "تعديل"
        PROMOTION = "promotion", "ترقية"
        ANNUAL = "annual", "زيادة سنوية"
        CORRECTION = "correction", "تصحيح"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="salary_history")
    effective_date = models.DateField("تاريخ السريان")
    previous_salary = models.DecimalField("الراتب السابق", max_digits=18, decimal_places=4)
    new_salary = models.DecimalField("الراتب الجديد", max_digits=18, decimal_places=4)
    change_type = models.CharField(
        "نوع التغيير",
        max_length=16,
        choices=ChangeType.choices,
        default=ChangeType.ADJUSTMENT,
    )
    reason = models.TextField("السبب", blank=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("effective_date", "id")

    def clean(self):
        super().clean()
        if self.new_salary < 0 or self.previous_salary < 0:
            raise ValidationError("الراتب لا يمكن أن يكون سالبًا.")


class PayrollComponent(CompanyScopedModel):
    """عنصر استحقاق أو استقطاع قابل للاستخدام في المرتبات."""

    class Kind(models.TextChoices):
        EARNING = "earning", "استحقاق"
        DEDUCTION = "deduction", "استقطاع موظف"
        EMPLOYER_SHARE = "employer_share", "حصة صاحب العمل"

    class Method(models.TextChoices):
        FIXED = "fixed", "مبلغ ثابت"
        PERCENT_BASIC = "percent_basic", "نسبة من الأساسي"
        PER_DAY = "per_day", "حسب الأيام"
        PER_HOUR = "per_hour", "حسب الساعات"
        FRIDAY_DOUBLE_DAY = "friday_double_day", "عمل الجمعة بضعف اليومية"
        EMPLOYEE_INSURANCE = "employee_insurance", "تأمينات الموظف حسب القواعد"
        EMPLOYER_INSURANCE = "employer_insurance", "تأمينات صاحب العمل حسب القواعد"
        PROGRESSIVE_TAX = "progressive_tax", "ضريبة شرائح حسب القواعد"
        MANUAL = "manual", "إدخال يدوي"
        FORMULA = "formula", "معادلة بمتغيّرات"

    class Base(models.TextChoices):
        BASIC = "basic", "الراتب الأساسي"
        INSURANCE_WAGE = "insurance_wage", "الأجر التأميني (بعد الحد الأدنى والأقصى)"
        BASIC_PLUS_ALLOWANCES = "basic_plus_allowances", "الأساسي + البدلات المحسوبة"
        GROSS = "gross", "إجمالي الاستحقاقات حتى الآن"

    code = models.CharField("الكود", max_length=32)
    name_ar = models.CharField("الاسم", max_length=160)
    kind = models.CharField("النوع", max_length=20, choices=Kind.choices)
    method = models.CharField(
        "طريقة الاحتساب",
        max_length=20,
        choices=Method.choices,
        default=Method.FIXED,
    )
    base = models.CharField(
        "أساس الاحتساب",
        max_length=24,
        choices=Base.choices,
        default=Base.BASIC,
        help_text="يُستخدم في النسبة والمعادلة: الأساسي، أو الأجر التأميني، أو الأساسي + البدلات، أو الإجمالي.",
    )
    formula = models.CharField(
        "المعادلة",
        max_length=300,
        blank=True,
        default="",
        help_text="متغيّرات فقط: basic, insurance_wage, allowances, gross, days, hours, daily_rate…",
    )
    default_value = models.DecimalField("القيمة الافتراضية", max_digits=18, decimal_places=4, default=0)
    # افتراضي النموذج «لا» يخص المسارات المباشرة (بذور/استيراد/سكربتات) التي
    # كانت تُنشئ الاستحقاقات غير خاضعة للضريبة؛ مسار المستخدم (الشاشة والـAPI)
    # يضع العلامة على كل استحقاق جديد ويترك الإعفاء قرارًا صريحًا — انظر
    # PayrollComponentSerializer.validate. لم يُقلب افتراضي العمود حتى لا
    # تتغيّر أرقام ضريبة بنود قائمة أُنشئت بالإعفاء.
    # الافتراضي «خاضع» على مستوى الموديل أيضًا: أي إنشاء خارج الشاشة (بذور،
    # سكربتات، migration بيانات) كان ياخد «معفى» بلا سند فينقص وعاء الضريبة
    # بصمت. الإعفاء قرار صريح بسند مكتوب — انظر save() وclean().
    affects_taxable_base = models.BooleanField("خاضع لضريبة المرتبات", default=True)
    # الإعفاء من ضريبة المرتبات قرار لا يُقبل بلا سند: المادة (٩) من قانون
    # ٩١/٢٠٠٥ تخضع كل المستحقات أيًا كانت مسمياتها، والمعفى محدد بالمادة
    # (١٣) — فتعطيل العلامة بلا مادة أو بند أو سبب مكتوب يُرفض عند الحفظ.
    # قرار أحمد ٢٤/١٢/٢٠٢٦.
    tax_exemption_reference = models.CharField("سند الإعفاء من الضريبة", max_length=300, blank=True, default="")
    affects_insurance_base = models.BooleanField("يؤثر في أجر التأمين", default=False)
    pay_during_unpaid_leave = models.BooleanField("يُصرف أثناء الإجازة بدون راتب", default=False)
    # HR-12ج (قرار ٢٠ ديسمبر ٢٠٢٦): البند اليدوي متغيّر بطبيعته، فلا يدخل
    # أجر نهاية الخدمة إلا بعلامة صريحة. «أي بند يدوي له قيمة مسندة =
    # مستمر» تخمين؛ العلامة تجعل الاستمرار قرارًا واعيًا على البند.
    is_recurring = models.BooleanField("بدل مستمر (يدخل أجر نهاية الخدمة)", default=False)
    # العلاوة «غير المضمومة» معزولة عن وعاء نهاية الخدمة (قرار أحمد ٢٨/١٢/٢٠٢٦):
    # بند يُنشأ من قرار زيادة بنمط «بند مستقل» لا يدخل الوعاء ولو كانت طريقته
    # ثابتة أو نسبة — لأن قاعدة `component_in_eos_base` تدخل الثابت والنسبي
    # افتراضيًا، فتزوّد المخصص بلا سند. الافتراضي «لا» فلا يتغيّر أي بند قائم.
    excludes_from_eos_base = models.BooleanField("مستثنى من وعاء نهاية الخدمة", default=False)
    is_variable = models.BooleanField(
        "بند متغيّر",
        default=False,
        help_text="المتغيّر يدخل «بنود متغيرة» في تقرير الأجر التأميني؛ الثابت يدخل «بدلات ثابتة».",
    )
    # طريقة الصرف: مع المرتب (يُسند ويظهر في الدورة) أو كشف منفصل يُصرف من
    # الخزينة/البنك ولا يدخل المرتب ولا تأميناته وضرائبه (قرار أحمد ٢٤/١٢).
    payout_mode = models.CharField(
        "طريقة الصرف",
        max_length=12,
        choices=(("payroll", "مع المرتب"), ("separate", "كشف منفصل")),
        default="payroll",
    )
    is_active = models.BooleanField("نشط", default=True)

    class AccountType(models.TextChoices):
        """تصنيف البند الذي يحدد الحساب في الترحيل (قرار أحمد ٢٨/١٢/٢٠٢٦).

        كل نوع بحساب مصروف وحساب مستحق باسمه في «ربط الحسابات»؛ والبنود
        العادية تبقى على 6200/2200 كما هي. التصنيف حقل صريح لا استنتاج من
        الاسم أو من وجود دورة مكافأة — الاسم يتغيّر والاستنتاج يغلط.
        """

        REGULAR = "regular", "عادي"
        BONUS = "bonus", "مكافأة"
        SALARY_INCREASE = "salary_increase", "علاوة"
        HOLIDAY_ALLOWANCE = "holiday_allowance", "بدل عطلات"

    account_type = models.CharField(
        "تصنيف البند (للترحيل)",
        max_length=20,
        choices=AccountType.choices,
        default=AccountType.REGULAR,
        help_text="عادي يقفل على 6200/2200، والمكافأة/العلاوة/بدل العطلات على حسابهما المربوط.",
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_components_expense",
    )
    payable_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_components_payable",
    )

    class Meta:
        ordering = ("kind", "code")
        constraints = [models.UniqueConstraint(fields=("company", "code"), name="uq_hr_component_code")]

    def save(self, *args, **kwargs):
        """الإعفاء بلا سند مرفوض على أي مسار حفظ، لا على الـAPI وحده.

        `clean()` لا تُنادى وحدها على `save()`، فأي إنشاء خارج السيريالايزر
        (بذور، سكربتات، migration بيانات) كان يمرّ ببند معفي بلا سند فينقص
        وعاء ضريبة كسب العمل بصمت. الفحص هنا مقصور على قاعدة الإعفاء —
        لا full_clean، حتى لا تتحوّل كل عملية حفظ إلى تحقق كامل.
        """
        # الاستقطاع وحصة صاحب العمل لا يدخلان وعاء ضريبة الموظف أبدًا: الوعاء
        # كسب عمل، والاستقطاع يخصمه لا يضيف إليه. افتراضي العمود صار «خاضع»
        # للاستحقاقات، فتُصفَّر هنا لكل بند غير استحقاق — أي إنشاء خارج
        # السيريالايزر (بذور، سكربتات، تستات) لا يورّث العلم خطأً.
        if self.kind != self.Kind.EARNING and self.affects_taxable_base:
            self.affects_taxable_base = False
        if (
            self.kind == self.Kind.EARNING
            and not self.affects_taxable_base
            and not (self.tax_exemption_reference or "").strip()
        ):
            raise ValidationError(
                {
                    "tax_exemption_reference": (
                        "الإعفاء من ضريبة المرتبات يحتاج سندًا مكتوبًا (مادة/بند/سبب). "
                        "اترك البند خاضعًا للضريبة أو اكتب السند."
                    )
                }
            )
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        for field in ("expense_account", "payable_account"):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب المحاسبي يجب أن يتبع نفس الشركة."})
        statutory_labels = {
            self.Method.PROGRESSIVE_TAX: "ضريبة شرائح",
            self.Method.EMPLOYEE_INSURANCE: "تأمينات موظف",
            self.Method.EMPLOYER_INSURANCE: "تأمينات صاحب عمل",
        }
        if self.payout_mode == "separate" and self.kind != self.Kind.EARNING:
            raise ValidationError({"payout_mode": "الكشف المنفصل للاستحقاقات فقط؛ الاستقطاع يُخصم من المرتب."})
        # نفس قاعدة save(): الاستقطاع وحصة صاحب العمل ليسا خاضعين للضريبة.
        if self.kind != self.Kind.EARNING and self.affects_taxable_base:
            self.affects_taxable_base = False
        # إعفاء بلا سند مرفوض: المادة (٩) تخضع كل المستحقات، والمادة (١٣)
        # هي الاستثناء — فلا إعفاء بلا مادة أو بند أو سبب مكتوب.
        if (
            self.kind == self.Kind.EARNING
            and not self.affects_taxable_base
            and not (self.tax_exemption_reference or "").strip()
        ):
            raise ValidationError(
                {
                    "tax_exemption_reference": (
                        "الإعفاء من ضريبة المرتبات يحتاج سندًا مكتوبًا (مادة/بند/سبب). "
                        "اترك البند خاضعًا للضريبة أو اكتب السند."
                    )
                }
            )
        if self.company_id and self.method in statutory_labels and self.is_active:
            duplicate = (
                PayrollComponent.objects.filter(
                    company_id=self.company_id,
                    method=self.method,
                    is_active=True,
                )
                .exclude(pk=self.pk)
                .first()
            )
            if duplicate is not None:
                raise ValidationError(
                    {
                        "method": f"يوجد بند «{statutory_labels[self.method]}» بالفعل في الشركة "
                        f"({duplicate.code} — {duplicate.name_ar}). عدّل الموجود بدل ما تعمل واحد جديد: "
                        "بندان بنفس الطريقة يُحتسبان معًا فيُخصم من الموظف ضعف المستحق."
                    }
                )
        if self.method == self.Method.FORMULA:
            from .formula import validate_formula

            if not (self.formula or "").strip():
                raise ValidationError({"formula": "طريقة «معادلة» تحتاج معادلة مكتوبة."})
            validate_formula(self.formula)
        if self.affects_insurance_base and self.pk and self.bonus_runs.exists():
            raise ValidationError(
                {
                    "affects_insurance_base": "هذا البند مستخدم في دورات مكافآت، والمكافأة لا تدخل أجر "
                    "الاشتراك؛ أوقف «يؤثر في أجر التأمين» على بند المكافآت."
                }
            )
        if self.company_id and self.method == self.Method.PROGRESSIVE_TAX and not has_income_tax(self.company.country):
            raise ValidationError(
                {
                    "method": "لا توجد ضريبة دخل على رواتب الموظفين في السعودية؛ استخدم إعدادات التأمينات GOSI فقط.",
                }
            )

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class EmployeeComponent(models.Model):
    """ربط عنصر المرتبات بموظف وقيمته وتاريخ سريانه."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="compensation_items")
    component = models.ForeignKey(
        PayrollComponent,
        on_delete=models.PROTECT,
        related_name="employee_assignments",
    )
    value = models.DecimalField("القيمة", max_digits=18, decimal_places=4, null=True, blank=True)
    effective_from = models.DateField("سارٍ من")
    effective_to = models.DateField("سارٍ حتى", null=True, blank=True)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # من أسند البند ومن أوقفه ومتى: دورة حياة الموظف تُقرأ من هذه التواريخ
    # (إضافة/إيقاف)، فلا يعود الإيقاف مجرد علم بلا تاريخ.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_component_assignments_created",
        verbose_name="أسنده",
    )
    deactivated_at = models.DateTimeField("أُوقف في", null=True, blank=True)
    deactivated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_component_assignments_deactivated",
        verbose_name="أوقفه",
    )

    class Meta:
        ordering = ("-effective_from",)
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True) | Q(effective_to__gte=models.F("effective_from")),
                name="ck_hr_component_dates",
            ),
        ]

    def clean(self):
        super().clean()
        if self.employee_id and self.component_id and self.employee.company_id != self.component.company_id:
            raise ValidationError("عنصر المرتب والموظف يجب أن يتبعا نفس الشركة.")
        if self.value is not None and self.value < 0:
            raise ValidationError({"value": "قيمة العنصر لا يمكن أن تكون سالبة."})


class ComponentApplication(CompanyScopedModel):
    """تطبيق بند على مجموعة موظفين في شهر: مستند يوثّق من أخد ومن استُبعد وليه.

    التطبيق نفسه يُنشئ إسنادات EmployeeComponent (سارية في الشهر المختار أو
    من بدايته بلا نهاية)، فلا يتغيّر محرك الحساب: هو يقرأ الإسنادات بفترة
    الدورة كما كان. هذا المستند للتوثيق والطباعة والتصدير والسجل — ومن
    استُبعد يُحفظ باسمه وسببه لقطةً وقت التطبيق (لا يُسأل عنه بعدين).
    """

    class Mode(models.TextChoices):
        ONCE = "once", "مرة واحدة في هذا الشهر"
        RECURRING = "recurring", "مستمر من هذا الشهر"

    class Scope(models.TextChoices):
        ALL = "all", "كل موظفي الشركة"
        DEPARTMENT = "department", "إدارة محددة"
        LIST = "list", "قائمة موظفين"

    component = models.ForeignKey(PayrollComponent, on_delete=models.PROTECT, related_name="applications")
    year = models.PositiveIntegerField("السنة")
    month = models.PositiveSmallIntegerField("الشهر")
    mode = models.CharField("طريقة الإسناد", max_length=10, choices=Mode.choices, default=Mode.ONCE)
    # القيمة المتجاوزة على البند لهذا التطبيق فقط؛ فارغة = قيمة البند/حسابه.
    value = models.DecimalField("القيمة المطبَّقة", max_digits=18, decimal_places=4, null=True, blank=True)
    scope = models.CharField("النطاق", max_length=12, choices=Scope.choices, default=Scope.ALL)
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="component_applications"
    )
    grade = models.ForeignKey(
        JobGrade, null=True, blank=True, on_delete=models.PROTECT, related_name="component_applications"
    )
    position = models.ForeignKey(
        JobPosition, null=True, blank=True, on_delete=models.PROTECT, related_name="component_applications"
    )
    branch = models.ForeignKey(
        "core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="component_applications"
    )
    contract_type = models.CharField("نوع العقد", max_length=16, blank=True, default="")
    employees = models.ManyToManyField(Employee, blank=True, related_name="component_applications")
    effective_from = models.DateField("سارٍ من")
    effective_to = models.DateField("سارٍ حتى", null=True, blank=True)
    # لقطة طريقة الصرف وقت التطبيق: البند قد يتغيّر بعدين، والكشف يبقى
    # موثقًا بالطريقة التي عُمل بها.
    payout_mode = models.CharField(
        "طريقة الصرف",
        max_length=12,
        choices=(("payroll", "مع المرتب"), ("separate", "كشف منفصل")),
        default="payroll",
    )
    status = models.CharField(
        "الحالة",
        max_length=10,
        # الكشف المنفصل: مُطبَّق ← معتمد ← مصروف. «معتمد» هى اللحظة اللي
        # يُثبت فيها الاستحقاق في الدفاتر (مدين مصروف البند / دائن التزامه)،
        # فالصرف بعدها يقفل الالتزام ولا يمسّ المصروف مرة تانية.
        choices=(("applied", "مُطبَّق"), ("approved", "معتمد"), ("paid", "مصروف")),
        default="applied",
    )
    payment_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="component_applications",
    )
    payment_reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversed_component_applications",
    )
    # قيد الاستحقاق الذي يُرحَّل عند الاعتماد — يُعكس وحده لو أُلغي الاعتماد،
    # ويبقى قائمًا لو عُكس الصرف (الكشف يرجع «معتمد» والالتزام ما زال مستحقًا).
    accrual_journal = models.ForeignKey(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="component_application_accrual",
        verbose_name="قيد استحقاق الكشف",
    )
    # بند ١٧ (مسح الموديولات): إلغاء الاعتماد يعكس قيد الاستحقاق ويترك
    # `accrual_journal` مشيرًا إلى القيد المعكوس، فلا يظهر قيد العكس في أي
    # مكان. الحقل يحفظ قيد العكس نفسه (نفس نمط البوليصة والفاتورة).
    accrual_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="component_application_accrual_reversals",
        verbose_name="قيد عكس استحقاق الكشف",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="component_applications_approved",
    )
    approved_at = models.DateTimeField("تاريخ الاعتماد", null=True, blank=True)
    paid_at = models.DateTimeField("تاريخ الصرف", null=True, blank=True)
    applied_count = models.PositiveIntegerField("عدد من طُبّق عليه", default=0)
    total_amount = models.DecimalField("إجمالي قيمة البند", max_digits=18, decimal_places=4, default=0)
    # ضريبة المرتبات المستقطعة من الكشف — بطريقة الصرف نفسها لا تفرق:
    # «كشف منفصل» طريقة دفع، لا إعفاء. الضريبة تُحسب بمحرك الدورة وتُرحَّل
    # على 2110، والصافي هو ما يُدفع من الخزينة/البنك.
    tax_amount = models.DecimalField("ضريبة الكشف", max_digits=18, decimal_places=4, default=0)
    net_amount = models.DecimalField("صافي الكشف بعد الضريبة", max_digits=18, decimal_places=4, default=0)
    tax_journal = models.ForeignKey(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="component_application_tax",
        verbose_name="قيد ضريبة الكشف",
    )
    # لقطتان وقت التطبيق: من أخد بكام، ومن استُبعد وليه — فالطباعة والتصدير
    # لاحقًا يطلعان نفس اللي اتعمل، لا حساب جديد على بيانات تغيّرت.
    rows = models.JSONField("صفوف التطبيق", default=list, blank=True)
    skipped = models.JSONField("المستبعدون وأسبابهم", default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="component_applications",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(month__gte=1) & Q(month__lte=12), name="ck_hr_component_application_month"
            ),
        ]

    @property
    def period_start(self):
        return date(self.year, self.month, 1)

    @property
    def period_end(self):
        return date(self.year, self.month, monthrange(self.year, self.month)[1])

    @property
    def period_label(self):
        return f"{self.year}-{self.month:02d}"

    def clean(self):
        super().clean()
        if not (1 <= self.month <= 12):
            raise ValidationError({"month": "الشهر يجب أن يكون بين 1 و12."})
        if self.scope == self.Scope.DEPARTMENT and not self.department_id:
            raise ValidationError({"department": "اختر الإدارة لنطاق «إدارة محددة»."})


class AttendanceRecord(models.Model):
    """حالة حضور الموظف في يوم محدد."""

    class Status(models.TextChoices):
        PRESENT = "present", "حضور"
        ABSENT = "absent", "غياب"
        LEAVE = "leave", "إجازة"
        UNPAID_LEAVE = "unpaid_leave", "إجازة بدون راتب"
        HOLIDAY = "holiday", "عطلة"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="attendance")
    work_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.PRESENT,
    )
    worked_hours = models.DecimalField("ساعات العمل", max_digits=8, decimal_places=2, default=0)
    overtime_hours = models.DecimalField("ساعات إضافية", max_digits=8, decimal_places=2, default=0)
    friday_worked = models.BooleanField("عمل يوم الجمعة", default=False)
    late_minutes = models.PositiveIntegerField("دقائق التأخير", default=0)
    notes = models.CharField("ملاحظات", max_length=300, blank=True)
    # تصحيح يدوي محفوظ: يُضبط عند أي كتابة بشرية للسجل (شاشة الحضور أو
    # الإدارة)، فيكفّ مزوّج البصمات عن إعادة كتابته. حقل مخزَّن بدل
    # الاستنتاج من نص الملاحظات: سجل أنشأته البصمة وعدّله إنسان تبقى
    # ملاحظاته «بصمة: …» ومع ذلك لا يجوز طمس تعديله.
    manual_override = models.BooleanField(
        "تصحيح يدوي محفوظ",
        default=False,
        help_text="السجل عدّله إنسان: لا يعيد مزوّج البصمات كتابته.",
    )
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ("work_date", "employee__code")
        constraints = [models.UniqueConstraint(fields=("employee", "work_date"), name="uq_hr_attendance_day")]
        indexes = [models.Index(fields=("employee", "work_date"), name="hr_attendance_period_idx")]

    POSTED_PERIOD_MESSAGE = (
        "لا يمكن إضافة أو تعديل أو حذف الحضور داخل فترة مرتبات مرحّلة أو مصروفة — "
        "اعكس ترحيل دورة المرتبات (أو صرفها) أولًا ثم أعد المحاولة."
    )

    PUNCH_DAY_VACATE_MESSAGE = (
        "هذا اليوم له بصمات: حذفه أو نقله لا يبقى — مزوّج البصمات يعيد إنشاء اليوم الأصلي "
        "عند أول استيراد تالٍ فيُمحى التصحيح. صحّح الحالة (غياب/إجازة) بدل الحذف أو النقل: "
        "التصحيح اليدوي محفوظ ولا يُطمس."
    )

    def has_punches(self, employee_id=None, work_date=None):
        """هل لهذا اليوم بصمات تُعيد إنشاءه لو حُذف السجل أو نُقل يومه/موظفه؟

        المزوّج يجمّع البصمات بـ(الموظف، يوم البصمة المحلي)، فأي تفريغ لهذا
        المفتاح (حذف السجل، أو تغيير التاريخ/الموظف) يترك اليوم الأصلي
        فراغًا يعيد المزوّج ملأه بـ«حاضر» عند أول استيراد تالٍ.
        """
        from integrations.models import RawPunch

        employee_id = self.employee_id if employee_id is None else employee_id
        work_date = self.work_date if work_date is None else work_date
        if not employee_id or not work_date:
            return False
        start = timezone.make_aware(datetime.combine(work_date, time.min))
        return RawPunch.objects.filter(
            employee_id=employee_id,
            punched_at__gte=start,
            punched_at__lt=start + timedelta(days=1),
        ).exists()

    @staticmethod
    def _is_locked_by_paid_payroll(employee_id, work_date):
        """هل يقع اليوم داخل دورة مرتبات مرحّلة أو مصروفة لشركة الموظف؟

        القفل على مستوى الشركة والفترة لا على مستوى نتيجة الموظف: نتيجة
        المرتبات لقطة لحظة الترحيل، فأي تعديل للحضور بعدها يجعل السجل
        يخالف ما دُفع فعلًا. ويُقفل اليوم حتى لو لم يكن للموظف نتيجة في
        الدورة (موظف أُضيف بعد الترحيل مثلًا) لأن الفترة نفسها أُغلقت
        محاسبيًا على تواريخها.
        """
        employee = Employee.objects.only("company_id").get(pk=employee_id)
        return PayrollCycle.objects.filter(
            company_id=employee.company_id,
            period_start__lte=work_date,
            period_end__gte=work_date,
            status__in=(
                PayrollCycle.Status.POSTED,
                PayrollCycle.Status.PAID,
            ),
        ).exists()

    def save(self, *args, **kwargs):
        if self.pk:
            old = type(self).objects.filter(pk=self.pk).values("employee_id", "work_date").first()
            if old and (
                self._is_locked_by_paid_payroll(old["employee_id"], old["work_date"])
                or self._is_locked_by_paid_payroll(self.employee_id, self.work_date)
            ):
                raise ValidationError(self.POSTED_PERIOD_MESSAGE)
        elif self._is_locked_by_paid_payroll(self.employee_id, self.work_date):
            raise ValidationError(self.POSTED_PERIOD_MESSAGE)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._is_locked_by_paid_payroll(self.employee_id, self.work_date):
            raise ValidationError(self.POSTED_PERIOD_MESSAGE)
        return super().delete(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.worked_hours < 0 or self.overtime_hours < 0:
            raise ValidationError("ساعات العمل لا يمكن أن تكون سالبة.")
        # الإضافي وبدل الجمعة مقابل حضور فعلي فقط: غياب/إجازة/عطلة
        # لا تولّد إضافيًا، و«عمل الجمعة» لا يصح إلا جمعةً بحضور فعلي.
        if self.overtime_hours > 0 and self.status != self.Status.PRESENT:
            raise ValidationError({"overtime_hours": "الساعات الإضافية لحضور فعلي فقط."})
        if self.friday_worked and (self.status != self.Status.PRESENT or self.work_date.weekday() != 4):
            raise ValidationError({"friday_worked": "عمل الجمعة يتطلب تاريخ جمعة وحضورًا فعليًا."})
        if self.employee_id:
            assert_inside_service_window(self.employee, self.work_date, self.work_date, "work_date", "تاريخ الحضور")


class LeaveRequest(models.Model):
    """طلب إجازة الموظف وفترتها وحالتها."""

    class Kind(models.TextChoices):
        ANNUAL = "annual", "سنوية"
        SICK = "sick", "مرضية"
        EMERGENCY = "emergency", "عارضة"
        UNPAID = "unpaid", "بدون راتب"

    class Status(models.TextChoices):
        PENDING = "pending", "قيد المراجعة"
        APPROVED = "approved", "معتمدة"
        REJECTED = "rejected", "مرفوضة"
        # إلغاء إجازة معتمدة (M-058): كان الحذف هو الطريق الوحيد، فيضيع
        # أثر الاعتماد ويُمسح الطلب من السجل بدل إبقائه ملغى.
        CANCELLED = "cancelled", "ملغاة"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_requests")
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices)
    start_date = models.DateField("من")
    end_date = models.DateField("إلى")
    days = models.DecimalField("عدد الأيام", max_digits=8, decimal_places=2)
    reason = models.TextField("السبب", blank=True)
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="created_hr_leave_requests",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_hr_leaves",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="cancelled_hr_leaves",
        verbose_name="ألغاها",
    )
    cancelled_at = models.DateTimeField("تاريخ الإلغاء", null=True, blank=True)
    cancellation_reason = models.TextField("سبب الإلغاء", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-start_date",)
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")) & Q(days__gt=0),
                name="ck_hr_leave_dates_days",
            ),
        ]

    def clean(self):
        super().clean()
        if self.end_date < self.start_date or self.days <= 0:
            raise ValidationError("راجع فترة الإجازة وعدد الأيام.")
        if self.employee_id:
            assert_inside_service_window(self.employee, self.start_date, self.end_date, "start_date", "فترة الإجازة")


class EmployeeServicePeriod(models.Model):
    """فترة خدمة واحدة لموظف — الأقدمية عبر فترات متعددة (M-059 خيار ب).

    إعادة تعيين نفس الشخص كانت تعني سجل موظف جديد، فتنقطع سنوات الخدمة
    ورصيد الإجازات وبدل نهاية الخدمة عند كل إعادة تعيين. الفترات هنا على
    **نفس السجل**: كل فترة [بداية، نهاية] بسبب إنهاء محدد.

    **الفجوة تكسر الأقدمية افتراضيًا** — النظام يسجّل ما حدث ولا يحكم:
    `continuous_with_previous` يضبطه الموارد البشرية صراحةً لما يكون فيه
    اتفاق أو حكم يجعل الفترتين متصلتين.
    """

    class EndReason(models.TextChoices):
        RESIGNATION = "resignation", "استقالة"
        RETIREMENT = "retirement", "إحالة للمعاش"
        CONTRACT_END = "contract_end", "انتهاء عقد"
        DISMISSAL = "dismissal", "فصل"
        OTHER = "other", "أخرى"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        verbose_name="الموظف",
        related_name="service_periods",
    )
    start_date = models.DateField("بداية الفترة")
    end_date = models.DateField("نهاية الفترة", null=True, blank=True, help_text="فارغ = الفترة الحالية المفتوحة")
    end_reason = models.CharField("سبب الانتهاء", max_length=16, choices=EndReason.choices, blank=True)
    continuous_with_previous = models.BooleanField(
        "متصلة بالفترة السابقة",
        default=False,
        help_text="تُفعَّل صراحةً عند وجود اتفاق أو حكم يجعل الفجوة لا تكسر الأقدمية.",
    )
    note = models.CharField("ملاحظة", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "فترة خدمة"
        verbose_name_plural = "فترات الخدمة"
        ordering = ("start_date",)
        constraints = [
            models.UniqueConstraint(fields=("employee", "start_date"), name="uq_hr_service_period_start"),
            models.UniqueConstraint(
                fields=("employee",),
                condition=Q(end_date__isnull=True),
                name="uq_hr_service_period_open",
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=models.F("start_date")),
                name="ck_hr_service_period_dates",
            ),
            # منع التداخل في قاعدة البيانات لا في clean() فقط: bulk_create
            # وupdate بيتخطوا clean()، فالقيد لازم يكون على الجدول نفسه.
            # daterange(start, NULL) = فترة مفتوحة، و'[]' لشمول يوم النهاية.
            ExclusionConstraint(
                name="ex_hr_service_period_overlap",
                expressions=[
                    (F("employee"), "="),
                    (
                        Func(
                            F("start_date"),
                            F("end_date"),
                            Value("[]"),
                            function="daterange",
                            output_field=DateRangeField(),
                        ),
                        "&&",
                    ),
                ],
            ),
        ]

    def clean(self):
        super().clean()
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValidationError("نهاية فترة الخدمة تسبق بدايتها.")
        if self.end_reason and self.end_date is None:
            raise ValidationError("سبب الانتهاء يحتاج تاريخ نهاية للفترة.")
        if self.employee_id is None:
            return
        others = EmployeeServicePeriod.objects.filter(employee_id=self.employee_id)
        if self.pk:
            others = others.exclude(pk=self.pk)
        for other in others:
            other_end = other.end_date or date.max
            my_end = self.end_date or date.max
            if self.start_date <= other_end and my_end >= other.start_date:
                raise ValidationError(
                    f"فترة الخدمة تتداخل مع فترة أخرى ({other.start_date} — {other.end_date or 'مفتوحة'})."
                )

    def __str__(self):
        return f"{self.employee_id}: {self.start_date} — {self.end_date or 'مفتوحة'}"


class EmployeeLoan(models.Model):
    """سلفة موظف تُسدد بأقساط شهرية تُخصم من المرتب."""

    class Status(models.TextChoices):
        ACTIVE = "active", "نشطة"
        SETTLED = "settled", "مُسددة"
        CANCELLED = "cancelled", "ملغاة"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="loans")
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT)
    reference = models.CharField("المرجع", max_length=40)
    issue_date = models.DateField("تاريخ الصرف")
    principal = models.DecimalField("أصل السلفة", max_digits=18, decimal_places=4)
    installment_count = models.PositiveSmallIntegerField("عدد الأقساط")
    installment_amount = models.DecimalField("قيمة القسط", max_digits=18, decimal_places=4)
    receivable_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    disbursement_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employee_loan",
    )
    disbursed_at = models.DateTimeField(null=True, blank=True)
    disbursed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="disbursed_employee_loans",
    )
    outstanding_balance = models.DecimalField("الرصيد المستحق", max_digits=18, decimal_places=4)
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    # تجميد الخصم من المرتب (٢٤ ديسمبر): الموظف يسدد السلفة خارج المرتب،
    # فالمرتب ما يخصمهاش. التجميد ليس حالة سلفة (السلفة تبقى نشطة ورصيدها
    # قائم في الدفتر) — علامة مستقلة تُقرأ في دورة المرتب وحدها.
    is_frozen = models.BooleanField("تجميد الخصم من المرتب", default=False)
    frozen_at = models.DateField("تاريخ التجميد", null=True, blank=True)
    frozen_reason = models.CharField("سبب التجميد", max_length=255, blank=True)
    unfrozen_at = models.DateField("تاريخ فك التجميد", null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)

    class Meta:
        ordering = ("-issue_date",)
        constraints = [
            models.UniqueConstraint(fields=("company", "reference"), name="uq_hr_loan_reference"),
        ]

    def clean(self):
        super().clean()
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError({"employee": "الموظف يجب أن يتبع نفس الشركة."})
        if self.principal <= 0 or self.installment_amount <= 0:
            raise ValidationError("مبلغ السلفة وقيمة القسط يجب أن يكونا أكبر من صفر.")
        if self.receivable_account and self.receivable_account.company_id != self.company_id:
            raise ValidationError({"receivable_account": "الحساب يجب أن يتبع نفس الشركة."})


class LoanInstallment(models.Model):
    """قسط من سلفة موظف."""

    class Status(models.TextChoices):
        DUE = "due", "مستحق"
        PARTIAL = "partial", "مسدد جزئيًا"
        PAID = "paid", "مسدد"
        # إلغاء صرف السلفة يوسم أقساطها ملغاة بدل مسحها: خطة السداد تبقى
        # في السجل للتدقيق، وكل استعلامات الخصم تقرأ DUE/PARTIAL وحدها.
        CANCELLED = "cancelled", "ملغى"

    loan = models.ForeignKey(EmployeeLoan, on_delete=models.PROTECT, related_name="installments")
    due_date = models.DateField("تاريخ الاستحقاق")
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    paid_amount = models.DecimalField("المسدد", max_digits=18, decimal_places=4, default=0)
    paid_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DUE,
    )
    payroll_cycle = models.ForeignKey(
        "PayrollCycle",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="loan_installments",
    )
    # تعديل قسط **دورة واحدة** («هدفع الشهر دا كذا»): يخص القسط وحده ولا
    # يغيّر جدول السلفة. الأساس هو amount، والاستثناء override_amount.
    override_amount = models.DecimalField(
        "مبلغ القسط لهذه الدورة", max_digits=18, decimal_places=4, null=True, blank=True
    )
    override_reason = models.CharField("سبب تعديل القسط", max_length=255, blank=True)
    override_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="loan_installment_overrides",
    )
    override_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("due_date",)

    @property
    def effective_amount(self):
        """المبلغ المستحق على هذا القسط: تعديل الدورة إن وُجد وإلا الأصل."""
        return self.override_amount if self.override_amount is not None else self.amount

    @property
    def due(self):
        """المتبقي على القسط الآن — المصدر الوحيد لحساب «المستحق».

        كل مسار (سداد مباشر، خصم مرتب، تسوية نهاية خدمة، عكس أي منهم)
        كان بيحسبها بنفسه، فظهرت أرقام مختلفة لنفس القسط. أي حساب جديد
        لازم يمرّ من هنا.
        """
        from decimal import Decimal as _Decimal

        remaining = (self.effective_amount or _Decimal("0")) - (self.paid_amount or _Decimal("0"))
        return remaining if remaining > _Decimal("0") else _Decimal("0")

    @property
    def is_paid(self):
        """هل القسط مسدد بالكامل؟ المقارنة على effective_amount لا amount."""
        from decimal import Decimal as _Decimal

        return (self.paid_amount or _Decimal("0")) >= (self.effective_amount or _Decimal("0"))


class LoanRepayment(models.Model):
    """سداد مباشر لسلفة موظف خارج المرتب (خزينة/بنك).

    حركة قبض تقفل جزءًا من رصيد السلفة (1150) لا إيرادًا، وتُوزَّع على
    أقساط السلفة الأقدم فالأحدث. عكسها يعيد الرصيد والأقساط كما كانا،
    فحركة الخزينة لا تُعكس من شاشة الخزينة وحدها.
    """

    loan = models.ForeignKey(EmployeeLoan, on_delete=models.PROTECT, related_name="repayments")
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    payment_date = models.DateField("تاريخ السداد")
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employee_loan_repayment",
    )
    # وجود هذا الحقل يجعل حركة السداد «حركة مستند» في بوابة الخزينة:
    # تُعكس من شاشة السلفة لا من الخزينة، فالمستند وحركته وقيده معًا.
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversed_employee_loan_repayment",
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    # توزيع السداد على الأقساط [{installment_id, amount}] — العكس يحتاجه
    # ليردّ كل قسط بالضبط ما دفعه هذا السداد، لا ما دفعه غيره.
    allocation = models.JSONField("توزيع السداد على الأقساط", default=list, blank=True)
    notes = models.CharField("ملاحظات", max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employee_loan_repayments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("payment_date", "id")

    def clean(self):
        super().clean()
        if self.amount is not None and self.amount <= 0:
            raise ValidationError("مبلغ السداد يجب أن يكون أكبر من صفر.")


class TaxTable(models.Model):
    """جدول ضريبي لدولة (حزمة بيانات) — مثال: ضريبة الدخل المصرية."""

    code = models.CharField("الكود", max_length=32, unique=True)
    country = models.CharField(
        "البلد",
        max_length=2,
        choices=(("EG", "مصر"), ("SA", "السعودية")),
    )
    name_ar = models.CharField("الاسم", max_length=160)
    law_reference = models.CharField("مرجع القانون", max_length=160, blank=True)

    class Meta:
        ordering = ("country", "code")

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class TaxTableVersion(models.Model):
    """إصدار مؤرخ من جدول ضريبي.

    valid_to فارغ = ما زال ساريًا. عند تغيير القانون يُضاف إصدار جديد
    بتاريخ سريان جديد — لا يُعاد كتابة التاريخ أبدًا.
    """

    tax_table = models.ForeignKey(TaxTable, on_delete=models.PROTECT, related_name="versions")
    valid_from = models.DateField("سارٍ من")
    valid_to = models.DateField("سارٍ حتى", null=True, blank=True)
    # إصدار الشركة يتقدّم على الإصدار العام: الجداول المبذورة عامة
    # (company = NULL) تبقى مرجعًا لكل الشركات، وللمالك إصدار خاص بشركته
    # بتاريخ سريانه دون أن يغيّر أرقام شركة أخرى على نفس الخادم.
    company = models.ForeignKey(
        "core.Company",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="tax_table_versions",
        verbose_name="الشركة (فارغ = إصدار عام)",
    )
    annual_personal_exemption = models.DecimalField("الإعفاء الشخصي السنوي", max_digits=18, decimal_places=4, default=0)
    bracket_groups = models.JSONField("مجموعات الشرائح", default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-valid_from",)
        constraints = [
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=models.F("valid_from")),
                name="ck_hr_tax_version_dates",
            ),
        ]

    def clean(self):
        super().clean()
        if self.annual_personal_exemption < 0:
            raise ValidationError({"annual_personal_exemption": "الإعفاء الشخصي لا يمكن أن يكون سالبًا."})
        if self.pk is None:
            overlapping = TaxTableVersion.objects.filter(
                tax_table=self.tax_table,
                company=self.company_id,
                valid_from__lte=self.valid_to or date.max,
            ).filter(Q(valid_to__isnull=True) | Q(valid_to__gte=self.valid_from))
            if overlapping.exists():
                raise ValidationError(
                    "يوجد إصدار آخر من هذا الجدول يتداخل مع هذه الفترة؛ أغلق الإصدار السابق أولًا ثم أضف الجديد."
                )

    @classmethod
    def effective_for(cls, country, on_date, company=None):
        """الإصدار الساري لبلد في تاريخ معين — يرفض بصوت عالٍ إن لم يوجد.

        إصدار الشركة (إن وُجد ساريًا في التاريخ) يتقدّم على الإصدار العام،
        فيبقى للمالك تحكم في أرقام شركته دون المساس ببيانات الشركات الأخرى.
        """
        from countries.services import get_tax_pack

        pack = get_tax_pack(country)
        if not pack["has_income_tax"]:
            return None
        candidates = cls.objects.filter(
            tax_table__code=pack["tax_table_code"],
            tax_table__country=country,
            valid_from__lte=on_date,
        ).filter(Q(valid_to__isnull=True) | Q(valid_to__gte=on_date))
        if company is not None:
            scoped = candidates.filter(company=company).order_by("-valid_from").first()
            if scoped is not None:
                return scoped
            candidates = candidates.filter(company__isnull=True)
        else:
            candidates = candidates.filter(company__isnull=True)
        version = candidates.order_by("-valid_from").first()
        if version is None and country == "EG" and on_date < date(2024, 3, 1):
            raise ValidationError(
                f"لا يوجد إصدار تاريخي لجدول ضريبة الدخل المصري يغطي {on_date}. "
                "راجع الشرائح والإعفاءات القانونية للفترة مع مسؤول المرتبات، "
                "ثم اطلب من المشرف العام إضافة إصدار تاريخي يغطي تاريخ الدورة "
                "عبر واجهة إصدارات الجداول الضريبية (/api/hr/tax-table-versions/)، "
                "وأعد الاحتساب. لا تستخدم إصدار مارس 2024 للدورات الأقدم."
            )
        if version is None:
            raise ValidationError(
                f"لا يوجد إصدار سارٍ من جدول ضريبة الدخل ({country}) "
                f"لتاريخ {on_date}؛ أضف إصدارًا يغطي هذا التاريخ قبل الاحتساب."
            )
        return version

    def tax_config(self):
        """إعدادات الضريبة بالشكل الذي يفهمه محرك الاحتساب."""
        return {
            "annual_personal_exemption": str(self.annual_personal_exemption),
            "annual_bracket_groups": self.bracket_groups,
        }

    def __str__(self):
        end = self.valid_to.isoformat() if self.valid_to else "…"
        return f"{self.tax_table.code} [{self.valid_from} — {end}]"


class PayrollRuleSet(CompanyScopedModel):
    """مجموعة قواعد احتساب المرتبات والتأمينات — مؤرخة لكل شركة وبلد."""

    country = models.CharField("البلد", max_length=2, choices=(("EG", "مصر"), ("SA", "السعودية")))
    name = models.CharField("الاسم", max_length=120)
    effective_from = models.DateField("سارية من")
    effective_to = models.DateField("سارية حتى", null=True, blank=True)
    configuration = models.JSONField("الإعدادات", default=dict, blank=True)
    retirement_age = models.PositiveSmallIntegerField(
        "سن التقاعد المعتمد",
        choices=((60, "60 سنة"), (61, "61 سنة")),
        default=60,
    )
    is_active = models.BooleanField("نشطة", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-effective_from",)
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True) | Q(effective_to__gte=models.F("effective_from")),
                name="ck_hr_ruleset_dates",
            ),
            models.CheckConstraint(
                condition=Q(retirement_age__in=(60, 61)),
                name="ck_hr_ruleset_retirement_age",
            ),
        ]

    def clean(self):
        super().clean()
        if self.country != self.company.country:
            raise ValidationError({"country": "بلد مجموعة القواعد يجب أن يطابق بلد الشركة."})
        configuration = self.configuration if isinstance(self.configuration, dict) else {}
        if configuration.get("insurance_expat") and not is_feature_available(self.country, "saudi_payroll"):
            raise ValidationError({"configuration": "تأمينات الوافدين (GOSI) تخص الشركات السعودية فقط."})
        if not has_income_tax(self.country) and configuration.get("tax"):
            raise ValidationError(
                {
                    "configuration": "لا تُطبق ضريبة دخل على رواتب الموظفين في السعودية؛ تُحفظ قواعد GOSI فقط.",
                }
            )
        # لا تداخل بين إصدارات القواعد النشطة لنفس الشركة والبلد.
        # لإصدار جديد: أغلق الإصدار السابق (حدد effective_to) أولًا.
        if self.company_id and self.effective_from:
            overlapping = PayrollRuleSet.objects.filter(
                company=self.company,
                country=self.country,
                is_active=True,
                effective_from__lte=self.effective_to or date.max,
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=self.effective_from))
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(
                    {
                        "effective_from": "فترة السريان تتداخل مع مجموعة قواعد "
                        "أخرى؛ أغلق الإصدار السابق (حدد effective_to) أولًا.",
                    }
                )

    def save(self, *args, **kwargs):
        if self.pk:
            old = type(self).objects.filter(pk=self.pk).first()
            if old and old.payrollcycle_set.exists():
                protected = (
                    "company_id",
                    "country",
                    "name",
                    "effective_from",
                    "configuration",
                    "retirement_age",
                )
                if any(getattr(old, field) != getattr(self, field) for field in protected):
                    raise ValidationError(
                        "مجموعة القواعد مرتبطة بدورة مرتبات؛ لا يمكن تعديل "
                        "إعداداتها. أنشئ إصدارًا جديدًا بتاريخ سريان جديد."
                    )
                if old.effective_to != self.effective_to:
                    if self.effective_to is None or (old.effective_to and self.effective_to > old.effective_to):
                        raise ValidationError("يمكن إغلاق فترة القواعد أو تقصيرها فقط؛ لا يمكن إعادة فتحها أو تمديدها.")
                    if old.payrollcycle_set.filter(period_end__gt=self.effective_to).exists():
                        raise ValidationError("توجد دورة مرتبات بعد تاريخ الإغلاق المقترح؛ لا يمكن تغييرها بأثر رجعي.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.country})"


class PayrollCycle(CompanyScopedModel):
    """دورة مرتبات شهرية: احتساب → مراجعة → اعتماد → ترحيل → صرف."""

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        CALCULATED = "calculated", "تم الاحتساب"
        REVIEW = "review", "تحت المراجعة"
        APPROVED = "approved", "معتمدة"
        POSTED = "posted", "مرحّلة"
        PAID = "paid", "تم الصرف"

    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    payment_date = models.DateField("تاريخ الصرف")
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    rule_set = models.ForeignKey(PayrollRuleSet, null=True, blank=True, on_delete=models.PROTECT)
    # بند ٢٢١: لقطة إعدادات مجموعة القواعد وقت أول احتساب. قراءة
    # `rule_set.configuration` الحية كانت تجعل دورة قديمة تُحتسب بقواعد
    # عُدّلت بعدها (سقف تأمينات أو نسبة ضريبة)، فتعطي مبلغًا غير مبلغها
    # المرحّل. اللقطة تُكتب مرة واحدة ولا تُستبدل بإعادة الاحتساب.
    rule_configuration_snapshot = models.JSONField("لقطة إعدادات القواعد", default=dict, blank=True)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_cycle",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="created_payroll_cycles",
    )
    calculated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="calculated_payroll_cycles",
    )
    calculated_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_payroll_cycles",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_payroll_cycles",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="posted_payroll_cycles",
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="paid_payroll_cycles",
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-period_start",)
        constraints = [
            models.CheckConstraint(
                condition=Q(period_end__gte=models.F("period_start")),
                name="ck_hr_cycle_period",
            ),
            models.CheckConstraint(
                condition=Q(payment_date__gte=models.F("period_start")),
                name="ck_hr_cycle_payment_date",
            ),
            models.UniqueConstraint(
                fields=("company", "period_start", "period_end"),
                name="uq_hr_cycle_period",
            ),
        ]

    def _assert_cycle_open(self):
        """دورة مرحّلة أو مصروفة: نتائجها وسطورها سجل تاريخي لا يُعدَّل.

        الشرط شرط الدورة (حالتها)، فمكانه هنا: الخدمة وحدها كانت تحرس، وأي
        مسار آخر (admin · import · shell) كان يعدّل صافي مرتبات مرحّلة بصمت.
        """
        if self.status in (PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID):
            raise ValidationError("لا يمكن تعديل نتيجة مرتبات بعد ترحيل الدورة أو صرفها.")

    def clean(self):
        super().clean()
        if self.rule_set_id and self.rule_set.company_id != self.company_id:
            raise ValidationError({"rule_set": "مجموعة القواعد يجب أن تتبع نفس الشركة."})

    def __str__(self):
        return f"دورة {self.period_start} — {self.period_end} ({self.get_status_display()})"


class PayrollResult(models.Model):
    """نتيجة احتساب موظف في دورة — سجل تاريخي لا يُعاد حسابه بعد الاعتماد."""

    cycle = models.ForeignKey(PayrollCycle, on_delete=models.PROTECT, related_name="results")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payroll_results")
    # فرع النتيجة وقت الاحتساب: نقل الموظف لفرع آخر بعد الاحتساب لا ينقل
    # ترحيل مرتبات فترة سابقة إلى الفرع الجديد. فارغ في النتائج القديمة
    # فقط، ويُقرأ حينها فرع الموظف الحالي (سلوك ما قبل اللقطة).
    branch = models.ForeignKey(
        "core.Branch",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_results",
        verbose_name="فرع النتيجة",
    )
    # لقطة مركز التكلفة وقت الاحتساب (مثل لقطة الفرع): نقل الموظف لمركز آخر
    # لاحقًا لا يعيد تصنيف مرتبات فترة سابقة.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_results",
        verbose_name="مركز التكلفة وقت الاحتساب",
    )
    basic_salary_snapshot = models.DecimalField("الأساسي وقت الاحتساب", max_digits=18, decimal_places=4)
    earnings_total = models.DecimalField("إجمالي الاستحقاقات", max_digits=18, decimal_places=4)
    employee_deductions_total = models.DecimalField("إجمالي استقطاعات الموظف", max_digits=18, decimal_places=4)
    employer_share_total = models.DecimalField("إجمالي حصة صاحب العمل", max_digits=18, decimal_places=4)
    net_pay = models.DecimalField("صافي المستحق", max_digits=18, decimal_places=4)
    company_cost = models.DecimalField("تكلفة الشركة", max_digits=18, decimal_places=4)
    calculation_snapshot = models.JSONField("لقطة الاحتساب", default=dict, blank=True)

    class Meta:
        ordering = EMPLOYEE_ORDER
        constraints = [
            models.UniqueConstraint(fields=("cycle", "employee"), name="uq_hr_result_cycle_employee"),
        ]

    def _assert_cycle_open(self):
        """نتيجة المرتبات سجل تاريخي: لا تُعدَّل بعد ترحيل الدورة أو صرفها.

        الحارس على الدورة نفسها (`PayrollCycle._assert_cycle_open`) — لا نسخة
        ثانية من نفس الشرط هنا.
        """
        if self.cycle_id is None:
            return
        self.cycle._assert_cycle_open()

    def save(self, *args, **kwargs):
        self._assert_cycle_open()
        return super().save(*args, **kwargs)


class PayrollResultLine(models.Model):
    """سطر نتيجة: عنصر واحد بقيمته ولقطة احتسابه."""

    result = models.ForeignKey(PayrollResult, on_delete=models.PROTECT, related_name="lines")
    component = models.ForeignKey(PayrollComponent, null=True, blank=True, on_delete=models.PROTECT)
    code_snapshot = models.CharField("كود العنصر", max_length=64)
    name_snapshot = models.CharField("اسم العنصر", max_length=160)
    kind_snapshot = models.CharField(
        "النوع",
        max_length=20,
        choices=PayrollComponent.Kind.choices,
    )
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    display_only = models.BooleanField("سطر عرض فقط", default=False)
    disciplinary = models.ForeignKey(
        "EmployeeDisciplinary",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="payroll_lines",
        verbose_name="مصدره جزاء",
    )
    calculation_snapshot = models.JSONField("لقطة الاحتساب", default=dict, blank=True)

    class Meta:
        ordering = ("id",)

    def save(self, *args, **kwargs):
        """سطور النتيجة تتبع حارس نتيجتها (لا تعديل بعد الترحيل/الصرف)."""
        if self.result_id is not None:
            self.result._assert_cycle_open()
        return super().save(*args, **kwargs)


class PayrollPosting(models.Model):
    """ترحيل دورة لفرع: القيد + مستند الصرف المرتبط به."""

    cycle = models.ForeignKey(PayrollCycle, on_delete=models.PROTECT, related_name="postings")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="payroll_postings")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        related_name="payroll_posting",
    )
    payment_journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_payment_posting",
    )
    payment_treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_posting",
    )
    # عكس الصرف (حركة خزينة عكسية) — يُحفظ كأثر تدقيق، بلا حذف.
    payment_reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_payment_reversal",
    )
    is_current = models.BooleanField("الترحيل الحالي", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("cycle", "branch"),
                condition=Q(is_current=True),
                name="uq_hr_payroll_posting_current_cycle_branch",
            )
        ]


class PayrollCyclePayment(models.Model):
    """دفعة صرف على دورة مرتبات — دفعات متعددة على نفس الدورة.

    قرار أحمد ٢٨/١٢/٢٠٢٦: الصرف الجزئي فعلي، ولكل دفعة تاريخها. الدفعة
    الواحدة حركة خزينة واحدة على التزام المرتبات (2200)، والعكس يبقى
    أثرًا محفوظًا لا حذفًا. الدورة تبقى «مرحّلة» حتى تغطي الدفعات صافيها
    فتصير «تم الصرف».
    """

    cycle = models.ForeignKey(PayrollCycle, on_delete=models.PROTECT, related_name="payments")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.PROTECT, related_name="payroll_cycle_payments"
    )
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    payment_date = models.DateField("تاريخ الصرف")
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, related_name="payroll_cycle_payment"
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry", on_delete=models.PROTECT, related_name="payroll_cycle_payment"
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_cycle_payment_reversal",
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("payment_date", "id")
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="ck_hr_payroll_cycle_payment_amount")]

    def clean(self):
        super().clean()
        if self.amount <= 0:
            raise ValidationError({"amount": "مبلغ الدفعة يجب أن يكون أكبر من صفر."})


class PayrollLiabilitySettlement(CompanyScopedModel):
    """تسوية التزام مرتبات: سداد جزء من مستحقات المرتبات من الخزينة."""

    class Status(models.TextChoices):
        POSTED = "posted", "مرحّلة"
        REVERSED = "reversed", "معكوسة"

    cycle = models.ForeignKey(
        PayrollCycle,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="liability_settlements",
    )
    # حساب الالتزام المسدَّد: 2200 (صافي الموظفين) افتراضيًا للصفوف القديمة،
    # و2110/2210 لسداد الجهة. الفصل يمنع احتساب سداد الضريبة على أنه صرف
    # صافي، ويجعل تقرير التأمينات والضريبة يقرأ سدادهما وحده.
    liability_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_liability_settlements",
        verbose_name="حساب الالتزام المسدَّد",
    )
    treasury_account = models.ForeignKey("treasury.TreasuryAccount", on_delete=models.PROTECT)
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    settlement_date = models.DateField("تاريخ التسوية")
    description = models.CharField("البيان", max_length=300, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.POSTED,
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_liability_settlement",
    )
    # عكس التسوية (حركة خزينة عكسية) — يُحفظ كأثر تدقيق، بلا حذف.
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_liability_settlement_reversal",
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-settlement_date",)

    def clean(self):
        super().clean()
        if self.amount <= 0:
            raise ValidationError({"amount": "مبلغ التسوية يجب أن يكون أكبر من صفر."})
        if self.treasury_account_id and self.treasury_account.company_id != self.company_id:
            raise ValidationError({"treasury_account": "حساب الخزينة يجب أن يتبع نفس الشركة."})
        if self.cycle_id and self.cycle.company_id != self.company_id:
            raise ValidationError({"cycle": "الدورة يجب أن تتبع نفس الشركة."})


class InsuranceAuthority(CompanyScopedModel):
    """جهة التأمينات الاجتماعية التي يُسدَّد لها المستحق (مصلحة التأمينات…).

    الجهة كانت تُكتب نصًا حرًا في حركات الخزينة، والنص الحر يسقط أي حارس
    سقف بصمت (صيغة مختلفة = جهة أخرى)، ولا يُقرأ منه متبقٍّ ولا شهر. جدول
    جهات لكل شركة وربط FK يجعل السداد والمتبقي يُقرآن من مصدر واحد.
    """

    name = models.CharField("اسم الجهة", max_length=150)
    code = models.CharField("الكود", max_length=30, blank=True)
    is_default = models.BooleanField("الافتراضية", default=False)
    is_active = models.BooleanField("نشطة", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "جهة تأمينات"
        verbose_name_plural = "جهات التأمينات"
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} — {self.company.name}"


class InsuranceSettlement(CompanyScopedModel):
    """مستند سداد تأمينات الموظفين للجهة عن شهر.

    الالتزام يتكوّن على ٢٢١٠ من سطور ``INS-EMP``/``INS-EMPR`` عند ترحيل
    دورة المرتبات، ولا مستند يقفله فيبقى الرصيد مفتوحًا حتى قيد يدوي.
    المستند يجمع حصتي الموظف وصاحب العمل لشهر من دورات المرتبات المرحّلة،
    ويسدّد من خزينة/بنك مختار: **مدين ٢٢١٠ / دائن الخزينة**، فينقص رصيد
    الالتزام ورصيد الخزينة معًا.

    السداد يمرّ على مسار سداد مستحق الجهة القائم (``settle_entity_liability``)
    لا على مسار جديد: سقف الالتزام وفحص الفرع وقيد الخزينة والعكس تبقى في
    مكان واحد، وهذا المستند يضيف الشهر والجهة ولقطة الحصتين ومنع تكرار
    سداد الشهر نفسه. الإلغاء يعكس ولا يحذف، ويبقى الصف موسومًا بالسبب.

    الفترة شهرية (مفتاح ``YYYY-MM``)، ومستند الفترة واحد لكل جهة: تكراره
    كان يسمح بسداد التأمينات نفسها مرتين في شهر واحد.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة (لم يُسدد)"
        PARTIAL = "PARTIAL", "مسدد جزئيًا"
        PAID = "PAID", "مسدد بالكامل"
        CANCELLED = "CANCELLED", "ملغي"

    authority = models.ForeignKey(
        InsuranceAuthority,
        on_delete=models.PROTECT,
        verbose_name="الجهة",
        related_name="settlements",
    )
    period_key = models.CharField("مفتاح الشهر", max_length=7)
    period_start = models.DateField("بداية الشهر")
    period_end = models.DateField("نهاية الشهر")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    # لقطة حصتي الشهر وقت الإنشاء — تُقرأ بعد شهور كما كانت لا كما صارت الدورة.
    total_employee = models.DecimalField("حصة الموظف", max_digits=15, decimal_places=2, default=Decimal("0"))
    total_employer = models.DecimalField("حصة صاحب العمل", max_digits=15, decimal_places=2, default=Decimal("0"))
    total_amount = models.DecimalField("إجمالي المستحق", max_digits=15, decimal_places=2, default=Decimal("0"))
    amount_paid = models.DecimalField("المسدَّد", max_digits=15, decimal_places=2, default=Decimal("0"))
    # آخر خزينة/حركة/قيد سُدّد بها — للعرض السريع في السجل؛ كل الدفعات في payments.
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="insurance_settlements",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="آخر حركة خزينة",
        related_name="insurance_settlements",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="آخر قيد",
        related_name="insurance_settlements",
    )
    notes = models.CharField("ملاحظات", max_length=300, blank=True)
    settled_at = models.DateTimeField("وقت تمام السداد", null=True, blank=True)
    cancelled_at = models.DateTimeField("وقت الإلغاء", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="ألغاه",
        related_name="cancelled_insurance_settlements",
    )
    cancel_reason = models.CharField("سبب الإلغاء", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="insurance_settlements_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مستند سداد تأمينات"
        verbose_name_plural = "مستندات سداد التأمينات"
        unique_together = [("company", "authority", "period_key")]
        ordering = ["-period_end", "-pk"]

    def __str__(self):
        return f"تأمينات {self.period_key} — {self.authority.name} ({self.get_status_display()})"

    @property
    def remaining_amount(self) -> Decimal:
        remaining = (self.total_amount or Decimal("0")) - (self.amount_paid or Decimal("0"))
        return remaining if remaining > 0 else Decimal("0")

    @property
    def unpaid_difference(self) -> Decimal:
        """الفرق «غير المورَّد» للجهة: مستحق الشهر ناقص ما سُدّد منه."""
        return self.remaining_amount


class InsuranceSettlementPayment(models.Model):
    """دفعة على مستند سداد التأمينات: مدين ٢٢١٠ / دائن الخزينة.

    الدفعة تُلغى ولا تُحذف: قيدها يُعكس بقيد عكسي، والصف يبقى موسومًا
    بالسبب ومَن ألغاه، ويعود المتبقي على المستند بقدر ما أُلغي.
    """

    settlement = models.ForeignKey(
        InsuranceSettlement,
        on_delete=models.PROTECT,
        verbose_name="المستند",
        related_name="payments",
    )
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    payment_date = models.DateField("تاريخ السداد")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="insurance_settlement_payments",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="insurance_settlement_payment",
    )
    # صف سداد مستحق الجهة الذي أنشأته الدفعة — هو القيد نفسه، لا نسخة ثانية منه.
    liability_settlement = models.OneToOneField(
        PayrollLiabilitySettlement,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سداد مستحق الجهة",
        related_name="insurance_settlement_payment",
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="insurance_settlement_payment_reversal",
    )
    cancelled_at = models.DateTimeField("وقت الإلغاء", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="ألغاها",
        related_name="cancelled_insurance_settlement_payments",
    )
    cancel_reason = models.CharField("سبب الإلغاء", max_length=300, blank=True)
    note = models.CharField("ملاحظة", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="insurance_settlement_payments_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة سداد تأمينات"
        verbose_name_plural = "دفعات سداد التأمينات"
        ordering = ["pk"]


class LeavePolicy(models.Model):
    """إصدار مؤرخ من سياسة الإجازات السنوية للشركة — أساس رصيد الإجازات.

    السياسة **مؤرخة**: لكل تعديل إصدار بتاريخ سريان، والحساب يقرأ الإصدار
    الساري في التاريخ الذي يحسبه. رفع الاستحقاق ٢١→٣٠ كان يعدّل الصف
    الوحيد فيعيد حساب السنوات الماضية بالرقم الجديد (مرحّل ٨٠ ← ١٢٥).
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="leave_policy_versions",
    )
    effective_from = models.DateField("سارية من")
    annual_days = models.DecimalField("الاستحقاق السنوي (سنوية)", max_digits=8, decimal_places=2, default=21)
    sick_days = models.DecimalField("الاستحقاق السنوي (مرضية)", max_digits=8, decimal_places=2, default=7)
    emergency_days = models.DecimalField("الاستحقاق السنوي (عارضة)", max_digits=8, decimal_places=2, default=6)
    # سقف ترحيل الإجازة السنوية غير المستهلكة للسنة التالية (M-057).
    # **الافتراضي صفر = لا ترحيل**: تفعيل الترحيل قرار صريح من الإعداد،
    # وإلا استفاقت شركة قائمة على أرصدة متراكمة من سنة التعيين بلا سند.
    # فارغ (null) = بلا سقف، ويُختار صراحةً.
    carryover_max_days = models.DecimalField(
        "سقف ترحيل الإجازة السنوية",
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        default=Decimal("0"),
        help_text="أقصى أيام تُرحَّل للسنة التالية. صفر = لا ترحيل، وفارغ = بلا سقف.",
    )
    # أول سنة يبدأ منها الترحيل (M-057): لا لفّ من سنة التعيين — موظف قديم
    # كان هيصحى على مئات الأيام يوم تفعيل الميزة.
    carryover_start_year = models.PositiveIntegerField(
        "أول سنة يُرحَّل منها الرصيد",
        null=True,
        blank=True,
        help_text="الترحيل يبدأ من هذه السنة ولا يلفّ لما قبلها. فارغ = لا ترحيل.",
    )
    # HR-14: هل سقف الترحيل يمسّ **المستحق عند نهاية الخدمة** كذلك؟
    # مقفول افتراضيًا: السقف سياسة استخدام (منع تكديس الإجازات) لا إسقاط
    # لحق مكتسب، والبدل يُدفع عن الاستحقاق الكامل عبر سنوات الخدمة.
    # يُفعَّل صراحةً فقط حيث يسمح قانون البلد بذلك.
    # HR-19 (بند ١٦): سقف الإجازة المرضية = الاستحقاق السنوي `sick_days`
    # نفسه، ويُطبَّق عند الاعتماد. المفتاح يسمح لشركة عندها استحقاق مفتوح
    # (بلا حد) تقفله بدل ما تتعطّل؛ والافتراضي مفعّل لأن ده اللي قررته
    # الشركة في سياستها.
    enforce_sick_cap = models.BooleanField("تطبيق سقف الإجازة المرضية", default=True)
    cap_applies_to_settlement = models.BooleanField(
        "سقف الترحيل يمسّ بدل نهاية الخدمة",
        default=False,
        help_text="مقفول افتراضيًا: السقف للاستخدام فقط، والبدل يُدفع عن الاستحقاق الكامل.",
    )
    # M-053: تصاعد الاستحقاق السنوي مع الخدمة — قانون العمل ١٢/٢٠٠٣ م٤٧:
    # ٢١ يومًا، وتصبح ٣٠ بعد إتمام ١٠ سنوات خدمة أو بلوغ سن الخمسين.
    # الرقم كان ثابتًا ٢١ لكل الموظفين فلا يتصاعد أبدًا. العتبة صفر = بلا
    # تصاعد (سلوك ما قبل الإصلاح لمن يريده).
    long_service_years = models.PositiveSmallIntegerField(
        "سنوات الخدمة لاستحقاق الإجازة الأعلى",
        default=10,
        help_text="بعد إتمام هذه السنوات يصبح الاستحقاق السنوي «الاستحقاق بعد سنوات الخدمة». صفر = بلا تصاعد.",
    )
    long_service_annual_days = models.DecimalField(
        "الاستحقاق السنوي بعد سنوات الخدمة",
        max_digits=8,
        decimal_places=2,
        default=Decimal("30"),
        help_text="الاستحقاق السنوي (سنوية) بعد إتمام سنوات الخدمة أو بلوغ سن الخمسين.",
    )
    long_service_age = models.PositiveSmallIntegerField(
        "سن التصاعد (سنة)",
        default=50,
        help_text="بلوغ هذا السن يرفع الاستحقاق السنوي أيضًا. صفر = بلا تصاعد بالسن.",
    )
    # HR-19أ (قرار ٢٠ ديسمبر ٢٠٢٦): أجر الإجازة المرضية — قانون العمل
    # المصري: ٧٥٪ لأول ٩٠ يومًا، و٨٥٪ للـ٩٠ التالية، وبعدها بلا أجر.
    # إعداد على مستوى الشركة (قابل للتغيير)؛ صفر في الأيام = بلا سقف للشريحة.
    sick_paid_days_first = models.PositiveSmallIntegerField("أيام المرضية بأجر الشريحة الأولى", default=90)
    # إجازات-7: النسبة بلا سقف كانت تقبل 150٪ فيصير استقطاع المرضية
    # سالبًا ويزيد الصافي فوق الأجر. النسبة أجرٌ من الأجر: 0–100 حصرًا.
    sick_first_rate = models.DecimalField(
        "نسبة أجر الشريحة الأولى (٪)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("75"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    sick_paid_days_second = models.PositiveSmallIntegerField("أيام المرضية بأجر الشريحة الثانية", default=90)
    sick_second_rate = models.DecimalField(
        "نسبة أجر الشريحة الثانية (٪)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("85"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )

    class Meta:
        verbose_name = "سياسة إجازات"
        verbose_name_plural = "سياسات الإجازات"
        ordering = ("-effective_from",)
        constraints = [
            models.UniqueConstraint(fields=("company", "effective_from"), name="uq_leave_policy_version"),
            models.CheckConstraint(
                condition=Q(sick_first_rate__gte=0, sick_first_rate__lte=100),
                name="ck_leave_policy_sick_first_rate_range",
            ),
            models.CheckConstraint(
                condition=Q(sick_second_rate__gte=0, sick_second_rate__lte=100),
                name="ck_leave_policy_sick_second_rate_range",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        for field in ("sick_first_rate", "sick_second_rate"):
            value = getattr(self, field)
            if value is not None and not (Decimal("0") <= Decimal(str(value)) <= Decimal("100")):
                errors[field] = "نسبة أجر الإجازة المرضية يجب أن تكون بين 0 و100٪."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"سياسة إجازات {self.company.name}"


class EmployeeBonus(models.Model):
    """مكافأة موظف — سجل فقط (لا ترحّل قيدًا ولا تدخل المرتب تلقائيًا)؛
    الصرف يتم من المرتبات أو الخزينة بقرار منفصل."""

    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        verbose_name="الموظف",
        related_name="bonuses",
    )
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=2)
    bonus_date = models.DateField("التاريخ")
    reason = models.CharField("السبب", max_length=300)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّلها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مكافأة موظف"
        verbose_name_plural = "مكافآت الموظفين"
        ordering = ["-bonus_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_hr_bonus_amount_positive"),
        ]

    def __str__(self):
        return f"مكافأة {self.employee.full_name_ar} — {self.amount}"


class DeductionRule(CompanyScopedModel):
    """قاعدة استقطاع: تعريف نوع الاستقطاع فوق بند مرتب من نوع «استقطاع».

    ليست بندًا جديدًا ولا نسخة ثانية من PayrollComponent: البند نفسه يبقى في
    شاشة بنود المرتب، والقاعدة هنا تحدد كيف يُحتسب ولمن يُطبَّق ومن مصدره.
    تلقائي إجباري ثلاثة فقط (تأمينات حصة العامل · ضريبة · قسط سلفة) وتُعلَّم
    `is_system` فلا تُحذف ولا تتغير طريقتها. الغياب والتأخير يدويان دائمًا:
    الحضور ليس مصدر خصم تلقائي (قرار أحمد، ٢٤ ديسمبر ٢٠٢٦).
    """

    class Source(models.TextChoices):
        AUTO = "auto", "تلقائي"
        MANUAL = "manual", "يدوي"

    class Method(models.TextChoices):
        FIXED = "fixed", "مبلغ ثابت"
        PERCENT_BASIC = "percent_basic", "نسبة من الأساسي"
        HOURS_RATE = "hours_rate", "ساعات × أجر الساعة"
        LOAN_INSTALLMENT = "loan_installment", "قسط من جدول السلف"
        SYSTEM = "system", "محسوب تلقائيًا من القواعد"

    component = models.ForeignKey(
        PayrollComponent,
        on_delete=models.PROTECT,
        related_name="deduction_rules",
        verbose_name="بند الاستقطاع",
    )
    name_ar = models.CharField("الاسم في القواعد", max_length=160, blank=True, default="")
    source = models.CharField("المصدر", max_length=10, choices=Source.choices, default=Source.MANUAL)
    method = models.CharField("طريقة الحساب", max_length=24, choices=Method.choices, default=Method.FIXED)
    # القيمة تُقرأ مع طريقة الحساب: مبلغ ثابت (جنيه) أو نسبة من الأساسي (%).
    # طرق «ساعات × أجر الساعة» و«قسط سلفة» و«محسوب تلقائيًا» لا قيمة لها هنا:
    # الأولى تأتي من الحضور، والثانية من جدول السلف، والثالثة من القواعد.
    value = models.DecimalField("القيمة", max_digits=18, decimal_places=4, null=True, blank=True)
    is_system = models.BooleanField("قاعدة نظامية (لا تُحذف)", default=False)
    # محاور تحديد من يُطبَّق عليه — فارغ = بلا تضييق.
    insured_only = models.BooleanField("للمؤمَّن عليهم فقط", default=False)
    contract_type = models.CharField("نوع العقد", max_length=16, blank=True, default="")
    department = models.ForeignKey(
        "hr.Department", null=True, blank=True, on_delete=models.PROTECT, related_name="deduction_rules"
    )
    grade = models.ForeignKey(
        "hr.JobGrade", null=True, blank=True, on_delete=models.PROTECT, related_name="deduction_rules"
    )
    position = models.ForeignKey(
        "hr.JobPosition", null=True, blank=True, on_delete=models.PROTECT, related_name="deduction_rules"
    )
    branch = models.ForeignKey(
        "core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="deduction_rules"
    )
    is_active = models.BooleanField("نشطة", default=True)

    class Meta:
        verbose_name = "قاعدة استقطاع"
        verbose_name_plural = "قواعد الاستقطاع"
        ordering = ("component__code", "pk")
        constraints = [models.UniqueConstraint(fields=("company", "component"), name="uq_hr_deduction_rule_component")]

    def clean(self):
        super().clean()
        if self.component_id and self.component.company_id != self.company_id:
            raise ValidationError("بند الاستقطاع يتبع شركة أخرى.")
        if self.component_id and self.component.kind != PayrollComponent.Kind.DEDUCTION:
            raise ValidationError({"component": "قاعدة الاستقطاع تُبنى على بند من نوع «استقطاع موظف» فقط."})
        if self.is_system and self.source != self.Source.AUTO:
            raise ValidationError({"source": "القاعدة النظامية تلقائية بالضرورة."})
        needs_value = self.method in (self.Method.FIXED, self.Method.PERCENT_BASIC)
        if needs_value and (self.value is None or self.value <= 0):
            raise ValidationError({"value": "أدخل قيمة أكبر من صفر لطريقة الحساب المختارة."})
        if not needs_value and self.value is not None:
            raise ValidationError(
                {
                    "value": "هذه الطريقة لا تأخذ قيمة يدوية: الساعات من الحضور، والقسط من جدول السلف، والتلقائي من القواعد."
                }
            )
        for field in ("department", "grade", "position", "branch"):
            value = getattr(self, f"{field}_id")
            if not value:
                continue
            related = getattr(self, field)
            if getattr(related, "company_id", self.company_id) != self.company_id:
                raise ValidationError({field: "المحور المختار يتبع شركة أخرى."})

    def __str__(self):
        return f"{self.name_ar or self.component.name_ar} ({self.get_source_display()})"


class EmployeeDisciplinary(models.Model):
    """جزاء / إجراء تأديبي على موظف — سجل فقط (لا خصم تلقائي من المرتب؛
    الخصم المالي يُسجَّل كمكوّن خصم في المرتبات عند الحاجة)."""

    class Action(models.TextChoices):
        WARNING = "warning", "إنذار"
        DEDUCTION = "deduction", "خصم من الراتب"
        SUSPENSION = "suspension", "إيقاف عن العمل"
        TERMINATION = "termination", "فصل"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        verbose_name="الموظف",
        related_name="disciplinary_actions",
    )
    action = models.CharField("الإجراء", max_length=16, choices=Action.choices)
    action_date = models.DateField("التاريخ")
    description = models.TextField("الوصف")
    deduction_amount = models.DecimalField(
        "مبلغ الخصم (إن وُجد)", max_digits=18, decimal_places=2, null=True, blank=True
    )
    # خصم الجزاء ينزل استقطاعًا في مرتب شهره تلقائيًا (قرار أحمد، ٢٤ ديسمبر
    # ٢٠٢٦). لو المستخدم حذف السطر من شاشة المرتب، تُسجّل الدورة هنا فلا
    # يعود السطر في إعادة الاحتساب — الحذف قرار محفوظ لا يتلاشى.
    dismissed_cycle = models.ForeignKey(
        "PayrollCycle",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="dismissed_disciplinary_actions",
        verbose_name="أُلغيت من دورة",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّلها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إجراء تأديبي"
        verbose_name_plural = "الإجراءات التأديبية"
        ordering = ["-action_date", "-id"]

    def __str__(self):
        return f"{self.get_action_display()} — {self.employee.full_name_ar}"


# ---------------------------------------------------------------------------
# فجوات HR (5–11): التوظيف، الزيادات الجماعية، تسوية نهاية الخدمة المسجلة،
# دورات المكافآت، مهمات العمل، أفراد الأسرة/التأمين/المزايا.
# كل حركة مالية هنا صريحة بخطوة مستقلة — لا ترحيل ولا صرف تلقائي أبدًا.
# ---------------------------------------------------------------------------


class RecruitmentRequest(CompanyScopedModel):
    """طلب توظيف: مسودة ← معتمد ← مفتوح ← تم الشغل / ملغي."""

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        APPROVED = "approved", "معتمد"
        OPEN = "open", "مفتوح للترشيح"
        FILLED = "filled", "تم شغل الوظيفة"
        CANCELLED = "cancelled", "ملغي"

    title = models.CharField("عنوان الطلب", max_length=200)
    position = models.ForeignKey(
        JobPosition, null=True, blank=True, on_delete=models.PROTECT, related_name="recruitment_requests"
    )
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="recruitment_requests"
    )
    headcount = models.PositiveIntegerField("العدد المطلوب", default=1)
    justification = models.TextField("المبرر", blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="recruitment_requests_made",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="recruitment_requests_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [models.CheckConstraint(condition=Q(headcount__gt=0), name="ck_hr_recruit_headcount")]

    def clean(self):
        super().clean()
        for field in ("position", "department"):
            value = getattr(self, field, None)
            if value and value.company_id != self.company_id:
                raise ValidationError({field: "يجب أن يتبع نفس الشركة."})
        if self.headcount <= 0:
            raise ValidationError({"headcount": "العدد المطلوب يجب أن يكون أكبر من صفر."})

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"


class RecruitmentCandidate(models.Model):
    """مرشح لوظيفة: تقدّم ← مقابلة ← عرض ← تم التعيين / مرفوض."""

    class Status(models.TextChoices):
        APPLIED = "applied", "تقدّم"
        INTERVIEW = "interview", "في المقابلات"
        OFFER = "offer", "صدر له عرض"
        HIRED = "hired", "تم تعيينه"
        REJECTED = "rejected", "مرفوض"

    request = models.ForeignKey(RecruitmentRequest, on_delete=models.PROTECT, related_name="candidates")
    full_name = models.CharField("الاسم", max_length=180)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    phone = models.CharField("الهاتف", max_length=40, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.APPLIED)
    notes = models.TextField("ملاحظات", blank=True)
    employee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="recruitment_candidates"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.full_name} ({self.get_status_display()})"


class RecruitmentInterview(models.Model):
    """مقابلة مرشح: موعد + تقييم + نتيجة."""

    class Result(models.TextChoices):
        PENDING = "pending", "لم تُقيَّم بعد"
        PASSED = "passed", "اجتاز"
        FAILED = "failed", "لم يجتز"

    candidate = models.ForeignKey(RecruitmentCandidate, on_delete=models.PROTECT, related_name="interviews")
    scheduled_at = models.DateTimeField("موعد المقابلة")
    interviewer_name = models.CharField("المقابِل", max_length=160, blank=True)
    location = models.CharField("المكان", max_length=200, blank=True)
    evaluation = models.TextField("التقييم", blank=True)
    score = models.DecimalField("الدرجة (من 100)", max_digits=6, decimal_places=2, null=True, blank=True)
    result = models.CharField("النتيجة", max_length=12, choices=Result.choices, default=Result.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("scheduled_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(score__isnull=True) | (Q(score__gte=0) & Q(score__lte=100)),
                name="ck_hr_interview_score",
            )
        ]

    def clean(self):
        super().clean()
        if self.score is not None and not (0 <= self.score <= 100):
            raise ValidationError({"score": "الدرجة يجب أن تكون بين صفر و100."})


class RecruitmentOffer(models.Model):
    """عرض عمل لمرشح — قبوله يحوّل المرشح إلى موظف فعلي."""

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        SENT = "sent", "أُرسل للمرشح"
        ACCEPTED = "accepted", "قبله المرشح"
        DECLINED = "declined", "رفضه المرشح"

    candidate = models.ForeignKey(RecruitmentCandidate, on_delete=models.PROTECT, related_name="offers")
    salary = models.DecimalField("الراتب الأساسي المعروض", max_digits=18, decimal_places=4)
    start_date = models.DateField("تاريخ بدء العمل")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="recruitment_offers")
    contract_type = models.CharField(
        "نوع العقد", max_length=16, choices=Employee.ContractType.choices, default=Employee.ContractType.PERMANENT
    )
    expires_on = models.DateField("صالح حتى", null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    employee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="recruitment_offers"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [models.CheckConstraint(condition=Q(salary__gte=0), name="ck_hr_offer_salary")]

    def clean(self):
        super().clean()
        if self.salary < 0:
            raise ValidationError({"salary": "الراتب المعروض لا يمكن أن يكون سالبًا."})
        if self.candidate_id and self.branch_id and self.branch.company_id != self.candidate.request.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.expires_on and self.expires_on < self.start_date:
            raise ValidationError({"expires_on": "انتهاء صلاحية العرض يسبق تاريخ بدء العمل."})


class SalaryIncreaseDecision(CompanyScopedModel):
    """قرار زيادة راتب جماعية: نسبة أو مبلغ ثابت، بنطاق ونوع عقد ومستبعدين وشهر سريان.

    مسودة ← معتمد ← مُطبَّق (مرة واحدة فقط). التطبيق يكتب سجل راتب مؤرخ
    بسريان أول شهر السريان — فلا يظهر في مرتبات الشهور السابقة.
    """

    class ApplyMode(models.TextChoices):
        MERGE_BASIC = "merge_basic", "تضم على الأساسي"
        STANDALONE = "standalone", "بند مستقل"

    class IncreaseType(models.TextChoices):
        PERCENT = "percent", "نسبة مئوية من الأساسي"
        FIXED = "fixed", "مبلغ ثابت"

    class Scope(models.TextChoices):
        ALL = "all", "كل الموظفين"
        DEPARTMENT = "department", "إدارة محددة"
        LIST = "list", "قائمة موظفين"

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        APPROVED = "approved", "معتمد"
        APPLIED = "applied", "مُطبَّق"
        CANCELLED = "cancelled", "ملغي"
        REVERSED = "reversed", "معكوس"

    class LimitType(models.TextChoices):
        """نوع الحد الأدنى/الأقصى للزيادة: مبلغ أو نسبة من أساسي كل موظف."""

        FIXED = "fixed", "مبلغ"
        PERCENT = "percent", "نسبة من الأساسي"

    title = models.CharField("عنوان القرار", max_length=200)
    increase_type = models.CharField("نوع الزيادة", max_length=10, choices=IncreaseType.choices)
    value = models.DecimalField("القيمة (نسبة % أو مبلغ)", max_digits=18, decimal_places=4)
    # حدود الزيادة (قرار أحمد ٢٨/١٢): اختيارية، وتُطبَّق لكل موظف على حدة —
    # النسبة تُحسب من أساسيه هو. فاضية = بلا أي قيد (السلوك القديم).
    min_value = models.DecimalField("الحد الأدنى", max_digits=18, decimal_places=4, null=True, blank=True)
    min_type = models.CharField("نوع الحد الأدنى", max_length=10, choices=LimitType.choices, default=LimitType.FIXED)
    max_value = models.DecimalField("الحد الأقصى", max_digits=18, decimal_places=4, null=True, blank=True)
    max_type = models.CharField("نوع الحد الأقصى", max_length=10, choices=LimitType.choices, default=LimitType.FIXED)
    # قيمة لكل موظف لوحده (قرار أحمد ٢٨/١٢/٢٠٢٦): {"<employee_id>": {"type": "...", "value": "..."}}.
    # فاضي = كل الموظفين على نوع الزيادة وقيمتها أعلاه (قرارات قديمة تعمل كما هي).
    employee_values = models.JSONField("قيم الزيادة لكل موظف", default=dict, blank=True)
    scope = models.CharField("النطاق", max_length=12, choices=Scope.choices, default=Scope.ALL)
    apply_mode = models.CharField(
        "طريقة التطبيق",
        max_length=12,
        choices=ApplyMode.choices,
        default=ApplyMode.MERGE_BASIC,
    )
    component_name = models.CharField(
        "اسم البند المستقل",
        max_length=160,
        blank=True,
        default="",
        help_text="مطلوب فقط عند اختيار بند مستقل.",
    )
    grade = models.ForeignKey(
        JobGrade,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="salary_increase_decisions",
    )
    position = models.ForeignKey(
        JobPosition,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="salary_increase_decisions",
    )
    branch = models.ForeignKey(
        "core.Branch",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="salary_increase_decisions",
    )
    # نوع العقد الذي يقتصر عليه القرار: فلتر داخل النطاق المختار، والحساب
    # يجرى لموظفي هذا النوع فقط. حقل نصي بلا choices لأن الأنواع تخص البلد
    # (hr/tax_packs.py) لا الموديل: شركة سعودية بلا تعريف لأنواع العقود
    # لا ترى الفلتر ولا تُقبل فيها أنواع مصرية. فاضي = كل الأنواع، وهي
    # حالة القرارات المحفوظة قبل ربط النطاق بنوع العقد فتبقى تعمل كما هي.
    contract_type = models.CharField("نوع العقد", max_length=16, blank=True)
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="salary_increase_decisions"
    )
    employees = models.ManyToManyField(Employee, blank=True, related_name="salary_increase_decisions")
    excluded_employees = models.ManyToManyField(Employee, blank=True, related_name="salary_increase_exclusions")
    effective_year = models.PositiveIntegerField("سنة السريان")
    effective_month = models.PositiveSmallIntegerField("شهر السريان")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="salary_increases_created",
        verbose_name="المنشئ",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="salary_increases_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="salary_increases_applied",
    )
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(condition=Q(value__gt=0), name="ck_hr_increase_value"),
            models.CheckConstraint(
                condition=Q(effective_month__gte=1) & Q(effective_month__lte=12), name="ck_hr_increase_month"
            ),
        ]

    @property
    def effective_date(self):
        return date(self.effective_year, self.effective_month, 1)

    def clean(self):
        super().clean()
        if self.value <= 0:
            raise ValidationError({"value": "قيمة الزيادة يجب أن تكون أكبر من صفر."})
        # الحدود اختيارية: فاضية = بلا قيد. والتحقق لما تُملأ فقط.
        if self.min_value is not None and self.min_value < 0:
            raise ValidationError({"min_value": "الحد الأدنى لا يكون سالبًا."})
        if self.max_value is not None and self.max_value <= 0:
            raise ValidationError({"max_value": "الحد الأقصى يجب أن يكون أكبر من صفر."})
        # المقارنة ممكنة فقط لو الحدان من نفس النوع (مبلغ/مبلغ أو نسبة/نسبة)؛
        # المختلط يُقارن لكل موظف على أساسيه وقت المعاينة/التطبيق.
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_type == self.max_type
            and self.min_value > self.max_value
        ):
            raise ValidationError({"max_value": "الحد الأقصى أقل من الحد الأدنى — راجع القيمتين."})
        if not (1 <= self.effective_month <= 12):
            raise ValidationError({"effective_month": "شهر السريان يجب أن يكون بين 1 و12."})
        if self.scope == self.Scope.DEPARTMENT and not self.department_id:
            raise ValidationError({"department": "اختر الإدارة لنطاق «إدارة محددة»."})
        if self.department_id and self.department.company_id != self.company_id:
            raise ValidationError({"department": "الإدارة يجب أن تتبع نفس الشركة."})
        if self.contract_type:
            entry = contract_type_entry(self.company.country, self.contract_type)
            if entry is None:
                raise ValidationError({"contract_type": "نوع العقد غير معرّف لبلد الشركة."})
            if entry.get("manual") and self.scope != self.Scope.LIST:
                raise ValidationError({"contract_type": "نوع العقد «أخرى» يُحدَّد فيه الموظفون يدويًا (قائمة موظفين)."})


class SalaryIncreaseLine(models.Model):
    """سطر تطبيق قرار زيادة: لقطة الراتب قبل/بعد لكل موظف — أثر تدقيق."""

    decision = models.ForeignKey(SalaryIncreaseDecision, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="salary_increase_lines")
    # نوع عقد الموظف وقت التطبيق: القرار يبقى موثقًا بالنوع الذي حُسب عليه
    # حتى لو تغيّر نوع عقد الموظف بعدين.
    contract_type = models.CharField("نوع العقد وقت التطبيق", max_length=16, blank=True)
    previous_salary = models.DecimalField("الراتب قبل الزيادة", max_digits=18, decimal_places=4)
    new_salary = models.DecimalField("الراتب بعد الزيادة", max_digits=18, decimal_places=4)
    history = models.ForeignKey(
        EmployeeSalaryHistory, null=True, blank=True, on_delete=models.PROTECT, related_name="increase_lines"
    )

    class Meta:
        ordering = EMPLOYEE_ORDER
        constraints = [models.UniqueConstraint(fields=("decision", "employee"), name="uq_hr_increase_line")]


class SalaryIncreaseSkip(models.Model):
    """موظف داخل نطاق قرار الزيادة لم يُطبَّق عليه لتعارض في سريان الراتب.

    التعارض لا يوقف القرار كله (قرار أحمد ٢٤/١٢/٢٠٢٦): المتعارض يُستثنى
    ويُمضى الباقي، والاسم والسبب يُحفظان هنا حتى لا يسقط أحد بصمت — القرار
    يبقى موثقًا بمن شمله ومن استُثني ولية. الاسم والكود لقطة وقت التطبيق
    لأن الموظف قد يُعاد ترميزه أو يتغيّر اسمه بعدين.
    """

    decision = models.ForeignKey(SalaryIncreaseDecision, on_delete=models.CASCADE, related_name="skips")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="salary_increase_skips")
    code = models.CharField("كود الموظف وقت التطبيق", max_length=30)
    name = models.CharField("اسم الموظف وقت التطبيق", max_length=200)
    reason = models.CharField("سبب الاستثناء", max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("code",)
        constraints = [models.UniqueConstraint(fields=("decision", "employee"), name="uq_hr_increase_skip")]


class EndOfServiceSettlement(CompanyScopedModel):
    """تسوية نهاية خدمة مسجلة: لقطات كاملة، ترحيل صريح، ثم صرف صريح.

    الإنشاء مسودة فقط — لا ترحيل ولا صرف تلقائي أبدًا. الترحيل:
    مدين مصروف نهاية الخدمة (الإجمالي) / دائن سلف الموظفين (خصم السلف)
    / دائن 2200 مستحقات المرتبات (الصافي). الصرف من الخزينة خطوة لاحقة.
    """

    class Reason(models.TextChoices):
        RESIGNATION = "resignation", "استقالة"
        RETIREMENT = "retirement", "إحالة للمعاش"
        TERMINATION = "termination", "إنهاء خدمة"
        CONTRACT_END = "contract_end", "انتهاء عقد"
        # السعودية م80: فصل مشروع لسبب تأديبي — لا مكافأة نهاية خدمة.
        DISMISSAL_ART80 = "dismissal_art80", "فصل وفق المادة 80 (بلا مكافأة)"

    class Article85Basis(models.TextChoices):
        """أسباب المادة 85 السعودية: استقالة بلا إشعار تبقى بالمكافأة الكاملة."""

        EMPLOYER_BREACH = "employer_breach", "إخلال صاحب العمل بالتزاماته"
        MARRIAGE = "marriage", "زواج العاملة خلال ٦ أشهر من العقد"
        CHILDBIRTH = "childbirth", "وضع العاملة خلال ٣ أشهر من العقد"
        MILITARY = "military", "استدعاء للخدمة العسكرية"
        COURT = "court", "حكم قضائي لصالح العامل"

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        POSTED = "posted", "مرحّلة"
        PAID = "paid", "تم الصرف"
        REVERSED = "reversed", "معكوسة"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="eos_settlements")
    termination_date = models.DateField("تاريخ انتهاء الخدمة")
    reason = models.CharField("سبب الانتهاء", max_length=16, choices=Reason.choices, default=Reason.RESIGNATION)
    # م85: الاستقالة بسبب موثق تُبقي المكافأة كاملة بلا تنقيص م84.
    # فارغ = استقالة عادية تُنقص حسب مدة الخدمة.
    article_85_basis = models.CharField(
        "أساس المادة 85",
        max_length=20,
        choices=Article85Basis.choices,
        blank=True,
        help_text="يُملأ للاستقالة بسبب موثق فقط؛ يبقي المكافأة كاملة.",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    years_of_service = models.DecimalField("سنوات الخدمة", max_digits=10, decimal_places=2)
    months_due = models.DecimalField("الأشهر المستحقة", max_digits=10, decimal_places=2)
    salary_snapshot = models.DecimalField("الراتب الأساسي وقت التسوية", max_digits=18, decimal_places=4)
    eos_amount = models.DecimalField("مكافأة نهاية الخدمة", max_digits=18, decimal_places=4)
    unused_leave_days = models.DecimalField("أيام إجازة غير مستخدمة", max_digits=8, decimal_places=2, default=0)
    unused_leave_amount = models.DecimalField("بدل الإجازات النقدي", max_digits=18, decimal_places=4, default=0)
    loan_deduction = models.DecimalField("خصم السلف المستحقة", max_digits=18, decimal_places=4, default=0)
    # سلف أكبر من المستحقات: يُخصم ما تغطيه المستحقات فقط، والباقي يبقى
    # مديونية صريحة على الموظف.
    loan_carryover = models.DecimalField("مديونية سلف باقية بعد المقاصة", max_digits=18, decimal_places=4, default=0)
    net_amount = models.DecimalField("الصافي المستحق للموظف", max_digits=18, decimal_places=4)
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="eos_settlements"
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="eos_settlement"
    )
    reversal_journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="eos_settlement_reversal",
    )
    payment_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="eos_settlement_payment",
    )
    payment_reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="eos_settlement_payment_reversal",
    )
    # لقطات لعكس الترحيل بأمانة (إعادة حالة الموظف والسلف كما كانت).
    previous_employee_status = models.CharField(max_length=16, blank=True)
    previous_employment_status = models.CharField(max_length=24, blank=True)
    # لقطتا التاريخين قبل الترحيل: العكس يعيدهما كما كانا (قد يكونان
    # مسجلين من قبل) بدل تصفيرهما.
    previous_termination_date = models.DateField(null=True, blank=True)
    previous_pension_date = models.DateField(null=True, blank=True)
    loan_allocation = models.JSONField("توزيع خصم السلف", default=list, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="eos_settlements_created",
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="eos_settlements_posted"
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-termination_date",)
        constraints = [
            models.UniqueConstraint(
                fields=("employee",),
                condition=~Q(status="reversed"),
                name="uq_hr_eos_employee_active",
            )
        ]

    def clean(self):
        super().clean()
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError({"employee": "الموظف يجب أن يتبع نفس الشركة."})
        if self.expense_account_id and self.expense_account.company_id != self.company_id:
            raise ValidationError({"expense_account": "الحساب يجب أن يتبع نفس الشركة."})
        if self.termination_date and self.employee_id and self.termination_date < self.employee.hire_date:
            raise ValidationError({"termination_date": "تاريخ انتهاء الخدمة يسبق تاريخ التعيين."})


class PublicHoliday(CompanyScopedModel):
    """عطلة رسمية: تاريخ · اسم · مدفوعة/لا (قرار أحمد ٢٨/١٢/٢٠٢٦).

    الجدول مرجع بدل الاعتماد على سجل الحضور: العطلة تُعلن قبل الشهر،
    والحضور يسجّل ما حدث فعلًا. «مدفوعة» تعني أن من حضرها يستحق بدل
    العطلات؛ غير المدفوعة لا تدخل الحساب.
    """

    date = models.DateField("التاريخ")
    name_ar = models.CharField("اسم العطلة", max_length=160)
    is_paid = models.BooleanField("مدفوعة", default=True, help_text="المدفوعة فقط تدخل بدل العطلات لمن حضرها.")
    notes = models.CharField("ملاحظات", max_length=300, blank=True, default="")
    is_active = models.BooleanField("نشطة", default=True)

    class Meta:
        ordering = ("-date", "pk")
        constraints = [
            models.UniqueConstraint(fields=("company", "date", "name_ar"), name="uq_hr_public_holiday"),
        ]
        indexes = [models.Index(fields=("company", "date"), name="hr_public_holiday_date_idx")]

    def __str__(self):
        return f"{self.date} — {self.name_ar}"


class HolidayAllowanceRun(CompanyScopedModel):
    """دورة بدل عطلات: مسودة ← معتمدة ← مُدرجة في دورة مرتب.

    بدل العطلات = أجر اليوم × ٢ × عدد أيام العطلات **المدفوعة** التي حضرها
    الموظف فعلًا (سجل حضور بحالة «حضور» على تاريخ عطلة). أجر اليوم من
    الأساسي الساري في نهاية الفترة ÷ مقسم مجموعة القواعد (٣٠ افتراضيًا).
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        APPROVED = "approved", "معتمدة — بانتظار دورة مرتبات"
        INCLUDED = "included", "أُدرجت في المرتبات"
        CANCELLED = "cancelled", "ملغاة"

    title = models.CharField("عنوان الدورة", max_length=200)
    component = models.ForeignKey(PayrollComponent, on_delete=models.PROTECT, related_name="holiday_allowance_runs")
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    payroll_cycle = models.ForeignKey(
        PayrollCycle, null=True, blank=True, on_delete=models.PROTECT, related_name="holiday_allowance_runs"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="holiday_allowance_runs_created",
        verbose_name="المنشئ",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="holiday_allowance_runs_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(period_end__gte=models.F("period_start")),
                name="ck_hr_holiday_run_period",
            )
        ]

    def clean(self):
        super().clean()
        if self.period_end and self.period_start and self.period_end < self.period_start:
            raise ValidationError({"period_end": "نهاية الفترة تسبق بدايتها."})
        if self.component_id:
            if self.component.company_id != self.company_id:
                raise ValidationError({"component": "عنصر المرتب يجب أن يتبع نفس الشركة."})
            if self.component.kind != PayrollComponent.Kind.EARNING:
                raise ValidationError({"component": "عنصر بدل العطلات يجب أن يكون عنصر استحقاق."})

    def __str__(self):
        return f"{self.title} ({self.period_start} → {self.period_end})"


class HolidayAllowanceLine(models.Model):
    """سطر بدل عطلات لموظف: أيام العطلات التي حضرها · أجر اليوم · المستحق."""

    run = models.ForeignKey(HolidayAllowanceRun, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="holiday_allowance_lines")
    holiday_days = models.PositiveIntegerField("أيام العطلات التي حضرها", default=0)
    # اللقطات: الكشف يطبع ما ضُرب فعلًا، فلا تغيّره زيادة راتب لاحقة.
    basic_salary_snapshot = models.DecimalField(
        "الأساسي وقت الدورة", max_digits=18, decimal_places=4, null=True, blank=True
    )
    daily_rate = models.DecimalField("أجر اليوم وقت الدورة", max_digits=18, decimal_places=4, null=True, blank=True)
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    included_cycle = models.ForeignKey(
        PayrollCycle, null=True, blank=True, on_delete=models.PROTECT, related_name="holiday_allowance_lines"
    )
    included_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = EMPLOYEE_ORDER
        constraints = [
            models.UniqueConstraint(fields=("run", "employee"), name="uq_hr_holiday_allowance_line"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_hr_holiday_allowance_line_amount"),
        ]

    def clean(self):
        super().clean()
        if self.amount <= 0:
            raise ValidationError({"amount": "مستحق بدل العطلات يجب أن يكون أكبر من صفر."})


class BonusRun(CompanyScopedModel):
    """دورة مكافآت مربوطة بالمرتبات: مسودة ← معتمدة ← مُدرجة في دورة مرتب.

    المعتمدة تُسحب تلقائيًا في أول احتساب دورة مرتبات يشمل الموظف،
    وكل سطر يُدرج مرة واحدة فقط (قفل على الدورة عند الاحتساب،
    وتأكيد الإدراج عند اعتماد الدورة).
    """

    class Scope(models.TextChoices):
        ALL = "all", "كل الموظفين"
        DEPARTMENT = "department", "إدارة محددة"
        LIST = "list", "قائمة موظفين"

    class Calculation(models.TextChoices):
        FIXED = "fixed", "مبلغ ثابت لكل موظف"
        PERCENT_BASIC = "percent_basic", "نسبة من الراتب الأساسي"
        # عدد أيام × أجر اليوم (الأساسي الساري ÷ مقسم مجموعة القواعد، ٣٠ افتراضيًا).
        DAYS = "days", "عدد أيام × أجر اليوم"

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        APPROVED = "approved", "معتمدة — بانتظار دورة مرتبات"
        INCLUDED = "included", "أُدرجت في المرتبات"
        CANCELLED = "cancelled", "ملغاة"

    title = models.CharField("عنوان الدورة", max_length=200)
    component = models.ForeignKey(PayrollComponent, on_delete=models.PROTECT, related_name="bonus_runs")
    scope = models.CharField("النطاق", max_length=12, choices=Scope.choices, default=Scope.LIST)
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="bonus_runs"
    )
    employees = models.ManyToManyField(Employee, blank=True, related_name="bonus_runs")
    calculation = models.CharField(
        "طريقة الاحتساب", max_length=14, choices=Calculation.choices, default=Calculation.FIXED
    )
    value = models.DecimalField("القيمة (مبلغ أو نسبة %)", max_digits=18, decimal_places=4, default=0)
    # طريقة «عدد أيام»: أيام المكافأة على مستوى الدورة، والمبلغ = الأيام × أجر اليوم.
    days = models.PositiveIntegerField("عدد الأيام (طريقة عدد أيام)", default=0)
    # حدود المكافأة (قرار أحمد ٢٨/١٢): اختيارية، النسبة تُحسب من أساسي كل
    # موظف على حدة. فاضية = بلا قيد.
    min_value = models.DecimalField("الحد الأدنى", max_digits=18, decimal_places=4, null=True, blank=True)
    min_type = models.CharField(
        "نوع الحد الأدنى",
        max_length=10,
        choices=(("fixed", "مبلغ"), ("percent", "نسبة من الأساسي")),
        default="fixed",
    )
    max_value = models.DecimalField("الحد الأقصى", max_digits=18, decimal_places=4, null=True, blank=True)
    max_type = models.CharField(
        "نوع الحد الأقصى",
        max_length=10,
        choices=(("fixed", "مبلغ"), ("percent", "نسبة من الأساسي")),
        default="fixed",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    payroll_cycle = models.ForeignKey(
        PayrollCycle, null=True, blank=True, on_delete=models.PROTECT, related_name="bonus_runs"
    )
    # الفترة المستهدفة: المكافأة تُصرف في الدورة التي تغطيها فقط. بلا هذا
    # كانت أي دورة تُعاد حساباتها تسحب مكافأة معتمدة لشهر آخر (M-052).
    target_period_start = models.DateField("بداية الفترة المستهدفة", null=True, blank=True)
    target_period_end = models.DateField("نهاية الفترة المستهدفة", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="bonus_runs_created",
        verbose_name="المنشئ",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="bonus_runs_approved"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            # القاعدة في قاعدة البيانات لا في clean() فقط: صف بطرف واحد كان
            # بيعدّي من الـORM ثم يُتجاهل صامتًا في الاستعلام فلا تُصرف المكافأة.
            models.CheckConstraint(
                condition=(
                    models.Q(target_period_start__isnull=True, target_period_end__isnull=True)
                    | models.Q(
                        target_period_start__isnull=False,
                        target_period_end__isnull=False,
                        target_period_end__gte=models.F("target_period_start"),
                    )
                ),
                name="ck_hr_bonus_run_target_period_pair",
            )
        ]

    def clean(self):
        super().clean()
        if self.component_id:
            if self.component.company_id != self.company_id:
                raise ValidationError({"component": "عنصر المرتب يجب أن يتبع نفس الشركة."})
            if self.component.kind != PayrollComponent.Kind.EARNING:
                raise ValidationError({"component": "عنصر دورة المكافآت يجب أن يكون عنصر استحقاق."})
        if self.scope == self.Scope.DEPARTMENT and not self.department_id:
            raise ValidationError({"department": "اختر الإدارة لنطاق «إدارة محددة»."})
        if self.department_id and self.department.company_id != self.company_id:
            raise ValidationError({"department": "الإدارة يجب أن تتبع نفس الشركة."})
        if self.value < 0:
            raise ValidationError({"value": "قيمة المكافأة لا يمكن أن تكون سالبة."})
        if bool(self.target_period_start) != bool(self.target_period_end):
            raise ValidationError({"target_period_start": "الفترة المستهدفة تحتاج بداية ونهاية معًا."})
        if self.target_period_start and self.target_period_end and self.target_period_end < self.target_period_start:
            raise ValidationError({"target_period_end": "نهاية الفترة المستهدفة تسبق بدايتها."})


class BonusLine(models.Model):
    """سطر مكافأة لموظف داخل دورة — يُدرج في المرتبات مرة واحدة فقط."""

    run = models.ForeignKey(BonusRun, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="bonus_lines")
    amount = models.DecimalField("المبلغ", max_digits=18, decimal_places=4)
    # لقطة عدد الأيام وأجر اليوم لطريقة «عدد أيام»: الكشف يطبع ما ضُرب فعلًا،
    # فتغيير الأساسي بعد الاعتماد لا يغيّر ورقة وُقّعت.
    days = models.PositiveIntegerField("عدد الأيام وقت الدورة", null=True, blank=True)
    daily_rate = models.DecimalField("أجر اليوم وقت الدورة", max_digits=18, decimal_places=4, null=True, blank=True)
    # الأساسي وقت توليد السطر: كشف «نسبة من الأساسي» يطبع الأساسي الذي
    # ضُربت به النسبة، فلا يتغيّر الرقم المطبوع بعد زيادة راتب الموظف.
    basic_salary_snapshot = models.DecimalField(
        "الأساسي وقت الدورة", max_digits=18, decimal_places=4, null=True, blank=True
    )
    # قفل الاحتساب: الدورة التي سحبت السطر؛ included_at = تأكيد الاعتماد.
    included_cycle = models.ForeignKey(
        PayrollCycle, null=True, blank=True, on_delete=models.PROTECT, related_name="bonus_lines"
    )
    included_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = EMPLOYEE_ORDER
        constraints = [
            models.UniqueConstraint(fields=("run", "employee"), name="uq_hr_bonus_line"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_hr_bonus_line_amount"),
        ]

    def clean(self):
        super().clean()
        if self.amount <= 0:
            raise ValidationError({"amount": "مبلغ المكافأة يجب أن يكون أكبر من صفر."})
        if self.run_id and self.employee_id and self.employee.company_id != self.run.company_id:
            raise ValidationError({"employee": "الموظف يجب أن يتبع نفس الشركة."})


class BusinessTrip(CompanyScopedModel):
    """مهمة عمل (سفرية): بدل يومي بعملة وسعر صرف، سلفة من الخزينة،
    ثم تسوية الفعلي مقابل السلفة ورد/صرف الفرق — بلا فروق صامتة."""

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        ADVANCE_PAID = "advance_paid", "صُرفت السلفة"
        SETTLED = "settled", "سُوّيت — الفرق بانتظار الرد/الصرف"
        CLOSED = "closed", "مقفلة"
        CANCELLED = "cancelled", "ملغاة"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="business_trips")
    destination = models.CharField("الوجهة", max_length=200)
    purpose = models.CharField("الغرض", max_length=300, blank=True)
    start_date = models.DateField("من")
    end_date = models.DateField("إلى")
    daily_allowance = models.DecimalField("البدل اليومي (بعملة المهمة)", max_digits=18, decimal_places=4)
    currency = models.ForeignKey("core.Currency", on_delete=models.PROTECT, related_name="business_trips")
    exchange_rate = models.DecimalField("سعر الصرف (أساسي لكل وحدة)", max_digits=18, decimal_places=6, default=1)
    advance_amount = models.DecimalField("السلفة (بالعملة الأساسية)", max_digits=18, decimal_places=4, default=0)
    status = models.CharField("الحالة", max_length=14, choices=Status.choices, default=Status.DRAFT)
    payable_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="business_trips_payable",
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="business_trips_expense",
    )
    advance_reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversed_trip_advances",
        verbose_name="حركة عكس سلفة المهمة",
    )
    advance_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="business_trip_advance",
    )
    settlement_journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="business_trip_settlement",
    )
    difference_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="business_trip_difference",
    )
    actual_amount = models.DecimalField("الفعلي (بعملة المهمة)", max_digits=18, decimal_places=4, null=True, blank=True)
    actual_amount_base = models.DecimalField(
        "الفعلي (بالعملة الأساسية)", max_digits=18, decimal_places=4, null=True, blank=True
    )
    difference_amount = models.DecimalField(
        "الفرق (فعلي − سلفة)", max_digits=18, decimal_places=4, null=True, blank=True
    )
    settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="business_trips_settled"
    )
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-start_date",)
        constraints = [
            models.CheckConstraint(condition=Q(end_date__gte=models.F("start_date")), name="ck_hr_trip_dates"),
            models.CheckConstraint(
                condition=Q(daily_allowance__gte=0) & Q(advance_amount__gte=0) & Q(exchange_rate__gt=0),
                name="ck_hr_trip_amounts",
            ),
        ]

    @property
    def days(self):
        return (self.end_date - self.start_date).days + 1

    def clean(self):
        super().clean()
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError({"employee": "الموظف يجب أن يتبع نفس الشركة."})
        if self.end_date < self.start_date:
            raise ValidationError({"end_date": "نهاية المهمة تسبق بدايتها."})
        if self.daily_allowance < 0 or self.advance_amount < 0:
            raise ValidationError("البدل اليومي والسلفة لا يمكن أن يكونا سالبين.")
        if self.exchange_rate <= 0:
            raise ValidationError({"exchange_rate": "سعر الصرف يجب أن يكون أكبر من صفر."})
        for field in ("payable_account", "expense_account"):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})


class EmployeeFamilyMember(models.Model):
    """فرد أسرة الموظف — الرقم القومي مشفّر عند التخزين (Fernet)."""

    class Relationship(models.TextChoices):
        SPOUSE = "spouse", "زوج/زوجة"
        SON = "son", "ابن"
        DAUGHTER = "daughter", "ابنة"
        FATHER = "father", "أب"
        MOTHER = "mother", "أم"
        OTHER = "other", "أخرى"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="family_members")
    full_name = models.CharField("الاسم", max_length=180)
    relationship = models.CharField("صلة القرابة", max_length=12, choices=Relationship.choices)
    birth_date = models.DateField("تاريخ الميلاد", null=True, blank=True)
    is_dependent = models.BooleanField("معال", default=False)
    national_id = EncryptedCharField("الرقم القومي / الهوية", max_length=40, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("relationship", "full_name")


class EmployeeInsuranceEvent(models.Model):
    """حدث تأميني على الموظف مع لقطة الأجر التأميني وقت الحدث."""

    class Action(models.TextChoices):
        ENROLL = "enroll", "اشتراك / تسجيل"
        WAGE_CHANGE = "wage_change", "تعديل أجر تأميني"
        SUSPEND = "suspend", "إيقاف مؤقت"
        RESUME = "resume", "استئناف"
        TERMINATE = "terminate", "إنهاء اشتراك"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="insurance_events")
    action = models.CharField("الإجراء", max_length=14, choices=Action.choices)
    event_date = models.DateField("تاريخ الحدث")
    insurance_wage_snapshot = models.DecimalField(
        "الأجر التأميني وقت الحدث", max_digits=18, decimal_places=4, default=0
    )
    previous_wage_snapshot = models.DecimalField(
        "الأجر التأميني قبل الحدث",
        max_digits=18,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="لقطة الأجر السابق — بيها يتقسم الشهر عند منتصفه بدل تطبيق الحدث على الشهر كله.",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-event_date", "-id")

    def clean(self):
        super().clean()
        if self.insurance_wage_snapshot < 0:
            raise ValidationError({"insurance_wage_snapshot": "الأجر التأميني لا يمكن أن يكون سالبًا."})

    def save(self, *args, **kwargs):
        # كل مسار ينشئ حدثًا يسجّل الأجر السابق تلقائيًا: من غيرها لا يمكن
        # تقسيم شهر تغيّر أجره في منتصفه، لأن أجر الموظف الحالي صار الجديد.
        if self.previous_wage_snapshot is None and self.employee_id:
            self.previous_wage_snapshot = (
                Employee.objects.filter(pk=self.employee_id).values_list("insurance_wage", flat=True).first()
            )
        super().save(*args, **kwargs)


class EmployeeBenefit(models.Model):
    """ميزة للموظف (تأمين طبي/حياة/نقل...) بتكلفة شهرية وحصة موظف."""

    class BenefitType(models.TextChoices):
        MEDICAL = "medical", "تأمين طبي"
        LIFE = "life", "تأمين حياة"
        TRANSPORT = "transport", "بدل نقل"
        MEAL = "meal", "بدل وجبات"
        OTHER = "other", "أخرى"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="benefits")
    benefit_type = models.CharField("النوع", max_length=12, choices=BenefitType.choices)
    provider = models.CharField("الشركة / المقدّم", max_length=160, blank=True)
    monthly_cost = models.DecimalField("التكلفة الشهرية", max_digits=18, decimal_places=4, default=0)
    employee_share = models.DecimalField("حصة الموظف الشهرية", max_digits=18, decimal_places=4, default=0)
    start_date = models.DateField("سارية من", null=True, blank=True)
    end_date = models.DateField("سارية حتى", null=True, blank=True)
    is_active = models.BooleanField("نشطة", default=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("benefit_type",)
        constraints = [
            models.CheckConstraint(
                condition=Q(monthly_cost__gte=0) & Q(employee_share__gte=0), name="ck_hr_benefit_amounts"
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True)
                | Q(start_date__isnull=True)
                | Q(end_date__gte=models.F("start_date")),
                name="ck_hr_benefit_dates",
            ),
        ]

    def clean(self):
        super().clean()
        if self.monthly_cost < 0 or self.employee_share < 0:
            raise ValidationError("التكلفة وحصة الموظف لا يمكن أن تكونا سالبتين.")
        if self.employee_share > self.monthly_cost:
            raise ValidationError({"employee_share": "حصة الموظف تتجاوز التكلفة الشهرية الكاملة."})
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "نهاية الميزة تسبق بدايتها."})
