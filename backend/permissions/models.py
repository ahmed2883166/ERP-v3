"""نماذج الصلاحيات: الدور، الصلاحية (موديول + إجراء)، الربط بينهما، وإسناد الأدوار."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class Permission(models.Model):
    """صلاحية واحدة = موديول + إجراء (مثلاً accounting:post)."""

    class Action(models.TextChoices):
        VIEW = "view", "عرض"
        CREATE = "create", "إنشاء"
        EDIT = "edit", "تعديل"
        DELETE = "delete", "حذف"
        POST = "post", "ترحيل"
        REVERSE = "reverse", "عكس"
        APPROVE = "approve", "اعتماد"
        # اعتماد فوق حد المدير: خصم يتجاوز الحد الأعلى في سياسة الخصم لا
        # يعتمده إلا حامل هذه الصلاحية — فصل سلطة الاعتماد العادي عن
        # الاعتماد الكبير.
        APPROVE_HIGH = "approve_high", "اعتماد فوق حد المدير"
        MANAGE = "manage", "إدارة"
        BRANCH_ALL = "branch_all", "كل الفروع (branch:all)"
        # إجراء مستقل لتقارير الرواتب/التأمينات: بيانات أفراد، لا تُمنح
        # مع reports:view العام.
        VIEW_PAYROLL = "view_payroll", "عرض بيانات الرواتب"
        # متوسط التكلفة وقيمة المخزون: صلاحية مستقلة عن عرض المخزون
        # نفسه (قرار 18/12) — الكميات تُعرض، والتكلفة لمن يملكها.
        VIEW_COST = "view_cost", "عرض التكلفة والقيمة"
        # النسخ الاحتياطي ثلاث صلاحيات منفصلة (قرار 16/12): رؤية الشاشة
        # والقائمة (view)، تحميل نسخة (download)، استعادة نسخة (restore).
        DOWNLOAD = "download", "تحميل نسخة"
        RESTORE = "restore", "استعادة نسخة"
        # فتح إقرار قيمة مضافة أُقفل مقابل رصيد دائن (OFFSET): إلغاء قرار
        # محاسبي سبق الإقرار عنه — صلاحية مستقلة لا تُمنح مع tax:manage.
        VAT_REOPEN_OFFSET = "vat_reopen_offset", "فتح إقرار مقاصة"

    module = models.ForeignKey(
        "modules.Module",
        on_delete=models.CASCADE,
        verbose_name="الموديول",
        related_name="permissions",
    )
    # 32 لا 16: "vat_reopen_offset" ١٧ حرفًا — الحقل كان ١٦ فضاق عن
    # إجراء شرعي طويل. القيمة المحفوظة نص حر، والاختيارات تُفحص في النماذج.
    action = models.CharField("الإجراء", max_length=32, choices=Action.choices)

    class Meta:
        verbose_name = "صلاحية"
        verbose_name_plural = "الصلاحيات"
        unique_together = [("module", "action")]
        ordering = ["module__code", "action"]

    def __str__(self):
        return f"{self.module.code}:{self.action}"

    @property
    def code(self) -> str:
        return f"{self.module.code}:{self.action}"

    @property
    def name_ar(self) -> str:
        return f"{self.module.name_ar} — {self.get_action_display()}"


class Role(models.Model):
    """دور داخل شركة (افتراضي أو مخصص)."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="roles",
    )
    code = models.CharField("الكود", max_length=32)
    name_ar = models.CharField("الاسم", max_length=64)
    description = models.TextField("الوصف", blank=True)
    is_default = models.BooleanField("دور افتراضي من النظام", default=False)

    class Meta:
        verbose_name = "دور"
        verbose_name_plural = "الأدوار"
        unique_together = [("company", "code")]
        ordering = ["company", "code"]

    def __str__(self):
        return f"{self.company.name} — {self.name_ar}"

    def delete(self, *args, **kwargs):
        """حارس المصدر: لا يُحذف دور مسند لمستخدمين من أي مسار.

        الحذف يُسقط الإسنادات (CASCADE) ويرجع المستخدمين إلى حقل
        User.role القديم — أوسع في حالات كثيرة. الحارس في الخدمة يترجمه
        الـAPI إلى 403 برسالة واضحة؛ وهذا هنا يغلق بقية المسارات.
        """
        from .services import assert_role_unassigned

        assert_role_unassigned(self)
        return super().delete(*args, **kwargs)


class RolePermission(models.Model):
    """ربط دور بصلاحية."""

    role = models.ForeignKey(
        Role,
        on_delete=models.CASCADE,
        verbose_name="الدور",
        related_name="role_permissions",
    )
    permission = models.ForeignKey(
        Permission,
        on_delete=models.CASCADE,
        verbose_name="الصلاحية",
        related_name="role_permissions",
    )

    class Meta:
        verbose_name = "صلاحية دور"
        verbose_name_plural = "صلاحيات الأدوار"
        unique_together = [("role", "permission")]

    def __str__(self):
        return f"{self.role.name_ar} → {self.permission.code}"


class RolePermissionRemoval(models.Model):
    """أثر إزالة صريحة لصلاحية من دور.

    البذر التلقائي لدور «admin» بعد كل migrate يضيف الصلاحيات التي لم
    يحصل عليها قط (موديول/إجراء جديد)، ولا يجوز أن يعيد صلاحية أزالها
    المالك بيده — وهذا الصف هو الفرق بين «لم تُمنح بعد» و«مُنحت ثم
    أُزيلت».
    """

    role = models.ForeignKey(
        Role,
        on_delete=models.CASCADE,
        verbose_name="الدور",
        related_name="permission_removals",
    )
    permission = models.ForeignKey(
        Permission,
        on_delete=models.CASCADE,
        verbose_name="الصلاحية",
        related_name="role_removals",
    )
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أزالها",
        related_name="role_permission_removals",
    )
    removed_at = models.DateTimeField("وقت الإزالة", auto_now_add=True)

    class Meta:
        verbose_name = "إزالة صلاحية من دور"
        verbose_name_plural = "إزالات صلاحيات الأدوار"
        unique_together = [("role", "permission")]

    def __str__(self):
        return f"{self.role.name_ar} ✕ {self.permission.code}"


class UserRole(models.Model):
    """إسناد دور لمستخدم — داخل شركة (وفرع اختياري)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المستخدم",
        related_name="user_roles",
    )
    role = models.ForeignKey(
        Role,
        on_delete=models.CASCADE,
        verbose_name="الدور",
        related_name="user_roles",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="user_roles",
    )
    branch = models.ForeignKey(
        "core.Branch",
        # RESTRICT لا SET_NULL: إفراغ فرع الإسناد يحوّله إسنادًا عامًا
        # على الشركة كلها (انظر _role_ids_for_scope)، فيصير مدير الفرع
        # بدوره شغّالًا في كل الفروع بصمت. حذف الفرع يبقى مسموحًا حين
        # تُحذف إسناداته معه في نفس العملية (حذف الشركة)، لا وحده.
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="user_roles",
    )
    assigned_at = models.DateTimeField("تاريخ الإسناد", auto_now_add=True)

    class Meta:
        verbose_name = "إسناد دور"
        verbose_name_plural = "إسنادات الأدوار"
        # التفرّد بالفرع: إسناد الدور نفسه لفرع آخر إسناد مستقل، فلا
        # يبتلع get_or_create الفرع الجديد بلا أي خطأ. والفرع NULL
        # (إسناد عام للشركة) له قيده المستقل، لأن NULL لا يساوي NULL
        # في قيد عادي فكان يسمح بإسنادات عامة مكررة.
        constraints = [
            models.UniqueConstraint(
                fields=["user", "role", "company", "branch"],
                condition=Q(branch__isnull=False),
                name="uniq_user_role_company_branch",
            ),
            models.UniqueConstraint(
                fields=["user", "role", "company"],
                condition=Q(branch__isnull=True),
                name="uniq_user_role_company_nobranch",
            ),
        ]

    def __str__(self):
        return f"{self.user.username} — {self.role.name_ar} ({self.company.name})"

    def delete(self, *args, **kwargs):
        """حارس المصدر: لا يُحذف آخر إسناد دور لمستخدم.

        الحذف العادي يُمرَّر عبر الخدمة في الـAPI برسالة 403 واضحة؛
        وهذا يغلق بقية المسارات (لوحة الإدارة، أي استدعاء مباشر)، فلا
        يعود المستخدم إلى صلاحيات حقل User.role القديمة بصمت.
        """
        from .services import assert_not_last_assignment

        assert_not_last_assignment(self)
        return super().delete(*args, **kwargs)

    def clean(self):
        """حدود الشركة: الدور والمستخدم والفرع من شركة الإسناد نفسها."""
        super().clean()
        errors = {}
        if self.role_id and self.company_id and self.role.company_id != self.company_id:
            errors["role"] = "الدور من شركة أخرى — لا يُسند داخل هذه الشركة."
        if self.user_id and self.company_id and self.user.company_id != self.company_id:
            errors["user"] = "المستخدم من شركة أخرى — لا يُسند له دور داخل هذه الشركة."
        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            errors["branch"] = "الفرع من شركة أخرى — لا يُسند داخل هذه الشركة."
        if errors:
            raise ValidationError(errors)
