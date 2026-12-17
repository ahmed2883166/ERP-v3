"""مركز التكلفة على المستندات التشغيلية — بند ٨٧ (تقرير ١٦ ديسمبر).

مركز التكلفة بُعد تحليلي على سطور حسابات المصروف (6xxx) فقط، و`post_journal`
يرفضه على غيرها ويحفظه على سطر القيد. الناقص كان أن المستندات التشغيلية
نفسها لا تحمل الحقل، فلا يوجد ما يُمرَّر.

القاعدة المعتمدة (مراجعة ميوز على #229): الإلزام **إعداد على مستوى الشركة**
`Company.require_cost_center_on_expense` مطفّي افتراضيًا — لا إجبار لمجرد أن
الشركة أنشأت مراكز نشطة، فذلك يكسر عمل شركات تستخدم المراكز اختياريًا.
عند تفعيله: مركز التكلفة مطلوب على مستندات المصروف، مع وراثة مركز المشروع
إذا لم يختر المستخدم مركزًا.

والتحقق من المركز نفسه (شركة/نشاط/حساب تحليلي) يسبق أي إنشاء بيانات، برسالة
واضحة بدل رسالة `post_journal` المتأخرة.
"""

from accounting.models import ChartOfAccount
from cost_centers.models import CostCenter


def require_cost_center(company) -> bool:
    """هل الشركة تُلزم بمركز تكلفة على مستندات المصروف؟ (إعداد، مطفّي افتراضيًا)"""
    return bool(getattr(company, "require_cost_center_on_expense", False))


def cost_centers_in_use(company) -> bool:
    """هل للشركة مراكز تكلفة نشطة؟ (معلومة للواجهة، وليست أساس الإلزام)"""
    if company is None:
        return False
    return CostCenter.objects.filter(company=company, is_active=True).exists()


def is_analytical_expense_account(account) -> bool:
    """نفس نطاق التقرير التحليلي: مصروفات 6xxx.

    تقبل كائن حساب أو كودًا نصيًا — الخدمة تحتاج الفحص قبل إنشاء الحساب.
    """
    if account is None:
        return False
    code = str(getattr(account, "code", account))
    if not code.startswith("6"):
        return False
    kind = getattr(account, "kind", None)
    if kind is None:  # كود بلا كائن: 6xxx مصروف تحليلي بالتعريف
        return True
    return kind == ChartOfAccount.Kind.EXPENSE


def assert_expense_cost_center(company, account, cost_center, *, label="هذا المستند") -> None:
    """يتحقق من مركز التكلفة على سطر مصروف تشغيلي.

    الترتيب مقصود: التحقق من المركز أولًا (شركة/نشاط/حساب تحليلي) برسالة
    دقيقة، ثم قاعدة الإلزام. يرفع ValueError (تحوّله الواجهة إلى 400).
    """
    if cost_center is not None:
        if getattr(cost_center, "company_id", None) != getattr(company, "pk", None):
            raise ValueError("مركز التكلفة لا ينتمي إلى هذه الشركة.")
        if not getattr(cost_center, "is_active", True):
            raise ValueError(
                f"{label}: مركز التكلفة {getattr(cost_center, 'code', '')} معطّل — "
                "لا يُرحَّل عليه قيد جديد. اختر مركزًا نشطًا."
            )
        if not is_analytical_expense_account(account):
            code = getattr(account, "code", account)
            raise ValueError(
                f"{label}: مركز التكلفة يُسند إلى سطور حسابات المصروفات التحليلية (6xxx) فقط — "
                f"الحساب {code} ليس من حسابات المصروفات."
            )
        return
    if require_cost_center(company) and is_analytical_expense_account(account):
        code = getattr(account, "code", account)
        raise ValueError(
            f"{label}: مركز التكلفة مطلوب — الشركة تُلزم بمركز تكلفة على مستندات المصروف، "
            f"والحساب {code} حساب مصروف تحليلي."
        )
