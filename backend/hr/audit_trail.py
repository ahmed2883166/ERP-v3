"""تدقيق مستندات الموارد البشرية — إنشاء وتعديل وحذف بلقطة قبل وبعد.

واجهات HR كانت تُسجّل الحضور والإجازات ودورة المرتبات فقط؛ بقية
المستندات (إدارات، درجات ووظائف، موظفون وعقودهم ومكوناتهم، سلف،
مكافآت وجزاءات، ترقيات ومقابلات، قرارات زيادة، دورات مكافآت، مهام
عمل، أسرة/تأمين/مزايا، تسويات نهاية الخدمة، جداول ضريبية وقواعد
مرتبات) كانت تُنشأ وتُعدَّل وتُحذف بلا أي أثر في سجل التدقيق.

هذا الملف يوحّد الأثر:

- نوع المستند يُعلن في الواجهة (`audit_resource_type`).
- الحقول المتتبعة تُشتق من حقول النموذج نفسها (`hr_audit_fields`)،
  مع استثناء الأسرار المشفّرة (الرقم القومي والحساب البنكي) وأعمدة
  التتبُّع الزمني والفاعل التي لا معنى لها في «قديم ← جديد».
- الفرع يُقرأ من مسار المستند المعلن في الواجهة
  (`audit_branch_path`، مثل "employee__branch")، فلا يسقط حدث سجل
  موظف على فرع الفاعل بدل فرع الموظف.
"""

from audit.mixins import AuditLogMixin

# حقول لا تدخل اللقطة: أسرار مشفّرة، وأعمدة تتبُّع زمني/فاعل.
_SKIP_FIELDS = {
    "id",
    "created_at",
    "updated_at",
    "created_by",
    "updated_by",
    "approved_by",
    "applied_by",
    "entered_by",
    "requested_by",
    "national_id",
    "bank_account",
    "iban",
}

# حقول ملفات: مسار الملف لا قيمة تدقيقية له في «قديم ← جديد».
_SKIP_FIELD_TYPES = {"FileField", "ImageField"}

# مستندات HR على مستوى الشركة (بلا فرع): دورة المرتبات وعناصرها وقواعدها
# والجداول الضريبية وقرارات الزيادة ودورات المكافآت. أحداثها تُسجَّل بلا
# فرع (لا حقل فرع في مستندها)، فكانت تُعرض لكل مستخدم محدود بفرع — ورواتب
# الشركة كلها في تفاصيلها. مستخدم الفرع لا يراها؛ يراها صاحب كل الفروع.
HR_COMPANY_WIDE_RESOURCES = (
    "payroll_cycle",
    "payroll_component",
    "payroll_rule_set",
    "tax_table_version",
    "salary_increase_decision",
    "bonus_run",
)


def hr_audit_fields(model):
    """الحقول المتتبعة لموديل HR: كل الحقول الفعلية عدا الأسرار والتتبُّع."""
    names = []
    for field in model._meta.concrete_fields:
        if field.name in _SKIP_FIELDS:
            continue
        if field.get_internal_type() in _SKIP_FIELD_TYPES:
            continue
        names.append(field.name)
    return tuple(names)


class HrAuditMixin(AuditLogMixin):
    """تدقيق CRUD موحّد لمستندات HR.

    الاستخدام:

        class XViewSet(HrAuditMixin, ..., viewsets.ModelViewSet):
            audit_resource_type = "x"
            audit_fields = hr_audit_fields(X)
            audit_branch_path = "employee__branch"   # لسجل تابع لموظف

    أي perform_create / perform_update مكتوب في الواجهة يجب أن يستدعي
    super() أو يسجّل الحدث بنفسه عبر log_audit — وإلا ضاع الأثر.
    """

    audit_branch_path = ""

    def audit_branch(self, instance):
        """فرع الحدث من مسار المستند المعلن، وإلا حقل الفرع المباشر."""
        path = self.audit_branch_path
        if not path:
            return getattr(instance, "branch", None)
        value = instance
        for part in path.split("__"):
            value = getattr(value, part, None)
            if value is None:
                return None
        return value

    def audit_label(self, instance):
        """وسم بشري للمستند: العنوان/الاسم/الرقم/السبب، وإلا نص المستند."""
        for name in (self.audit_label_field, "title", "name", "number", "reason", "destination", "code"):
            if not name:
                continue
            value = getattr(instance, name, "")
            if value:
                return str(value)[:120]
        return str(instance)[:120]
