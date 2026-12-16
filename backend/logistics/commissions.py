"""أنواع العمولات: حساب المبلغ وترحيل القيد على الحساب المختار في النوع.

القاعدة المحاسبية (كل نوع له اتجاه وطبيعة):
- على العميل: العمولة تُضاف لفاتورة الشركة ← مدين ذمة العميل / دائن حساب النوع.
- على صاحب العربية: تُخصم من مستحقه ← مدين مستحق صاحب العربية / دائن حساب النوع.
- على المكتب: نتحملها نحن ← مدين حساب التكلفة / دائن حساب النوع.

الطرف المدين يأتي من المستند (ذمة العميل أو مستحق صاحب العربية أو التكلفة)
فيرسله المستدعي، والدائن هو حساب النوع نفسه؛ فالحساب المختار في شاشة
«أنواع العمولات» هو ما يظهر في القيد فعلًا. الطبيعة تحكم نوع الحساب
المسموح: «إيراد ليّا» حساب إيرادات، و«التزام عليّا» حساب خصوم أو مصروفات.
كل تركيبة (اتجاه × طبيعة) مسموحة ما دام القيد يخرج متوازنًا ومفهومًا؛
والاتجاه بيان مَن يتحمل المبلغ، لا حكم على الحساب.

لا ينشئ هذا الملف أي حساب في دليل الحسابات: الحساب الناقص يوقف العملية
برسالة تسمّي النوع والحساب المطلوب.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from accounting.models import ChartOfAccount
from accounting.services import post_journal

ZERO = Decimal("0")
CENT = Decimal("0.01")

# أنواع الحسابات المقبولة لكل طبيعة: الإيراد لا يُقيَّد إلا على حساب إيراد،
# والالتزام على حساب خصوم أو مصروف (التزام على المكتب يستهلك حساب تكلفة
# مدينًا ويُقيَّد دائنًا على حساب الالتزام).
NATURE_KINDS = {
    "REVENUE": (ChartOfAccount.Kind.REVENUE,),
    "LIABILITY": (ChartOfAccount.Kind.LIABILITY, ChartOfAccount.Kind.EXPENSE),
}

# الحساب المقابل الذي يحتاجه كل اتجاه في القيد.
DIRECTION_COUNTERPART = {
    "CUSTOMER": "ذمة العميل (مدين)",
    "OWNER": "مستحق صاحب العربية (مدين)",
    "OFFICE": "حساب تكلفة/مصروف المكتب (مدين)",
}


def money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def validate_commission_type(commission_type):
    """يفحص اكتمال النوع واتساقه — يرفع ValueError برسالة عربية واضحة."""
    if commission_type is None:
        raise ValueError("نوع العمولة مطلوب.")
    if commission_type.account_id is None or commission_type.account is None:
        raise ValueError(
            f"نوع العمولة «{commission_type.name}» بلا حساب من دليل الحسابات — "
            "اختر حسابه قبل الحفظ أو الترحيل؛ البرنامج لا ينشئ حسابات بنفسه."
        )
    account = commission_type.account
    company_id = commission_type.company_id
    if company_id is not None and account.company_id != company_id:
        raise ValueError(f"حساب نوع العمولة «{commission_type.name}» لا يتبع نفس الشركة.")
    allowed = NATURE_KINDS.get(commission_type.nature, ())
    if allowed and account.kind not in allowed:
        raise ValueError(
            f"حساب نوع العمولة «{commission_type.name}» من نوع «{account.get_kind_display()}» "
            f"ولا يصلح لطبيعة «{commission_type.get_nature_display()}» — "
            "اختر حساب إيرادات للإيراد، أو حساب خصوم/مصروفات للالتزام."
        )
    if commission_type.calc_method == "PERCENT":
        rate = Decimal(str(commission_type.rate or 0))
        if rate <= 0 or rate > 100:
            raise ValueError(f"نسبة نوع العمولة «{commission_type.name}» يجب أن تكون أكبر من صفر وحتى 100%.")
    elif commission_type.calc_method == "FIXED":
        if Decimal(str(commission_type.amount or 0)) <= 0:
            raise ValueError(f"مبلغ نوع العمولة «{commission_type.name}» المقطوع يجب أن يكون أكبر من صفر.")
    else:
        raise ValueError(f"طريقة حساب نوع العمولة «{commission_type.name}» غير معروفة.")
    return commission_type


def commission_amount(commission_type, base_amount) -> Decimal:
    """مبلغ العمولة: نسبة من سعر الشحنة، أو المبلغ المقطوع كما هو."""
    validate_commission_type(commission_type)
    if commission_type.calc_method == "PERCENT":
        base = Decimal(str(base_amount or 0))
        if base < 0:
            raise ValueError("سعر الشحنة لا يمكن أن يكون سالبًا.")
        return money(base * Decimal(str(commission_type.rate)) / Decimal("100"))
    return money(commission_type.amount)


def commission_effect(commission_type, amount) -> dict:
    """أثر العمولة على مستند الشحنة: ما يُضاف للعميل، وما يُخصم من صاحب
    العربية، وما نتحمله نحن — مفتاح واحد منها فقط يحمل المبلغ."""
    effect = {"CUSTOMER": ZERO, "OWNER": ZERO, "OFFICE": ZERO}
    if amount:
        effect[commission_type.direction] = money(amount)
    return effect


def commission_lines(commission_type, amount, *, counterpart_account) -> list:
    """سطور قيد عمولة واحدة: مدين الطرف المقابل / دائن حساب النوع."""
    amount = money(amount)
    if amount <= 0:
        return []
    return [
        {"account": counterpart_account, "debit": amount},
        {"account": commission_type.account, "credit": amount},
    ]


def commission_totals(applications) -> dict:
    """إجماليات أنواع العمولات على مستند: لكل اتجاه، ولكل طبيعة.

    applications: قائمة أزواج (نوع العمولة، سعر الأساس المحسوب عليه).
    """
    totals = {"CUSTOMER": ZERO, "OWNER": ZERO, "OFFICE": ZERO, "REVENUE": ZERO, "LIABILITY": ZERO}
    for commission_type, base_amount in applications:
        amount = commission_amount(commission_type, base_amount)
        if amount <= 0:
            continue
        totals[commission_type.direction] += amount
        totals[commission_type.nature] += amount
    return {key: money(value) for key, value in totals.items()}


@transaction.atomic
def post_commission_entry(
    *,
    company,
    entry_date,
    description,
    applications,
    counterpart_accounts,
    branch=None,
    actor=None,
    source_type="",
    source_id="",
):
    """ترحيل قيد عمولات مستند واحد على حسابات أنواعها.

    applications: قائمة أزواج (نوع العمولة، سعر الأساس المحسوب عليه).
    counterpart_accounts: قاموس مفتاحه الاتجاه (CUSTOMER/OWNER/OFFICE) وقيمته
    الحساب المدين المقابل لذلك الاتجاه — يُطلب فقط ما تستخدمه الأنواع المطبقة.

    لا يُنشأ أي حساب هنا: نوع بلا حساب، أو حساب من شركة أخرى، أو اتجاه بلا
    حساب مقابل، يوقف الترحيل قبل كتابة أي قيد برسالة تسمّي الناقص.
    """
    totals = {"CUSTOMER": ZERO, "OWNER": ZERO, "OFFICE": ZERO}
    lines = []
    for commission_type, base_amount in applications:
        validate_commission_type(commission_type)
        if commission_type.company_id != company.pk:
            raise ValueError(f"نوع العمولة «{commission_type.name}» لا يتبع شركة المستند.")
        amount = commission_amount(commission_type, base_amount)
        if amount <= 0:
            continue
        counterpart = counterpart_accounts.get(commission_type.direction)
        if counterpart is None:
            label = DIRECTION_COUNTERPART.get(commission_type.direction, "الطرف المقابل")
            raise ValueError(
                f"عمولة «{commission_type.name}» ({commission_type.get_direction_display()}): حدّد {label} قبل الترحيل."
            )
        if counterpart.company_id != company.pk:
            raise ValueError(f"حساب الطرف المقابل لعمولة «{commission_type.name}» لا يتبع نفس الشركة.")
        if counterpart.pk == commission_type.account_id:
            raise ValueError(
                f"عمولة «{commission_type.name}»: الطرف المقابل هو نفسه حساب العمولة "
                f"({commission_type.account.code} — {commission_type.account.name_ar})، "
                "فيُدين الحساب ويُدان بنفسه ولا ينتج قيد — اختر حساب طرف مقابل مختلفًا."
            )
        lines.extend(commission_lines(commission_type, amount, counterpart_account=counterpart))
        totals[commission_type.direction] += amount
    if not lines:
        return None
    # تجميع السطور على نفس الحساب حتى يبقى القيد مقروءًا ولو تكرر الحساب.
    merged = {}
    for line in lines:
        account = line["account"]
        key = (account.pk, "debit" in line)
        if key in merged:
            merged[key]["debit" if "debit" in line else "credit"] += line.get("debit") or line.get("credit")
        else:
            merged[key] = dict(line)
    return post_journal(
        company=company,
        entry_date=entry_date,
        description=description,
        lines=list(merged.values()),
        source_type=source_type or "logistics_commissions",
        source_id=source_id,
        created_by=actor,
        branch=branch,
    )
