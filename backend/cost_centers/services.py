"""مركز التكلفة على المستندات التشغيلية — بند ٨٧ (تقرير ١٦ ديسمبر).

مركز التكلفة بُعد تحليلي على سطور حسابات المصروف (6xxx) فقط، و`post_journal`
يرفضه على غيرها ويحفظه على سطر القيد. الناقص كان أن المستندات التشغيلية
نفسها لا تحمل الحقل، فلا يوجد ما يُمرَّر.

القاعدة المعتمدة (قرار المالك):
- الحقل **اختياري** على المستند.
- يصبح **مطلوبًا** عندما تكون الشركة تعمل بمراكز تكلفة نشطة **و** كان حساب
  المصروف حسابًا تحليليًا (6xxx).
- تمرير مركز على حساب غير تحليلي يبقى مرفوضًا في `post_journal` كما هو.
- لا إلزام على مسارات الترحيل القائمة: من لا يستخدم المراكز لا يتغير عليه شيء.
"""

from accounting.models import ChartOfAccount
from cost_centers.models import CostCenter


def cost_centers_in_use(company) -> bool:
    """هل الشركة تعمل بمراكز تكلفة نشطة؟ (أساس قاعدة الإلزام)"""
    if company is None:
        return False
    return CostCenter.objects.filter(company=company, is_active=True).exists()


def is_analytical_expense_account(account) -> bool:
    """نفس نطاق التقرير التحليلي: مصروفات 6xxx."""
    return (
        account is not None
        and getattr(account, "kind", None) == ChartOfAccount.Kind.EXPENSE
        and str(getattr(account, "code", "")).startswith("6")
    )


def assert_expense_cost_center(company, account, cost_center, *, label="هذا المستند") -> None:
    """يتحقق من مركز التكلفة على سطر مصروف تشغيلي.

    يرفع ValueError (تحوّله الواجهة إلى 400) في حالتين:
    - مركز من شركة أخرى.
    - مركز مطلوب ولم يُحدَّد: الشركة تعمل بمراكز نشطة والحساب تحليلي.
    """
    if cost_center is not None:
        if getattr(cost_center, "company_id", None) != getattr(company, "pk", None):
            raise ValueError("مركز التكلفة لا ينتمي إلى هذه الشركة.")
        return
    if is_analytical_expense_account(account) and cost_centers_in_use(company):
        raise ValueError(
            f"{label}: مركز التكلفة مطلوب — الشركة تعمل بمراكز تكلفة نشطة، والحساب {account.code} حساب مصروف تحليلي."
        )
