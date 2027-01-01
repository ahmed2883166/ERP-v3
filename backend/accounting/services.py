"""خدمات المحاسبة — نقطة الترحيل الوحيدة في النظام.

كل مستند تجاري (فاتورة، قبض، صرف...) يرحّل قيده من هنا عبر post_journal،
فلا يوجد أي إنشاء مباشر لقيود مرحّلة خارج هذه الخدمة.
"""

import calendar
import logging
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Branch, Company, Currency, FiscalYear, Period

from audit.services import log_action
from core.cache_utils import bump_company_cache_version
from core.confirmations import budget_overrun_confirmed, coerce_confirm_flag, negative_treasury_confirmed
from core.posting_dates import assert_not_future
from core.clock import today as clock_today
from core.services import next_number
from cost_centers.models import CostCenter

from .models import ChartOfAccount, JournalEntry, JournalLine
from core.dates_ar import fmt_date_ar

ZERO = Decimal("0")
CENT = Decimal("0.01")
# أقصى فرق تقريب مسموح عند تحويل العملات الأجنبية (قرشان).
FX_DUST = Decimal("0.05")
# خانات سعر الصرف كما في العمود (JournalEntry.exchange_rate).
RATE_PLACES = Decimal("0.000001")


def money(value) -> Decimal:
    """سياسة التقريب النقدي الموحدة: نصف لأعلى (HALF_UP) لخانتين."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _to_cents(value: Decimal) -> Decimal:
    return money(value)


# الحالات الداخلة في الأرصدة: المرحّل والمعكوس معًا.
# القيد المعكوس يبقى في التاريخ، وقيد العكس يلغيه (المحصلة صفر)؛
# المسودة وحدها تُستبعد. هذا هو الاتفاق الوحيد لحساب كل الأرصدة
# (ميزان المراجعة، القوائم المالية، التدفقات النقدية، أرصدة الالتزامات):
# الحالة REVERSED علامة حالة وعرض فقط، وليست استبعادًا من المجاميع —
# استبعاد الأصل مع احتساب قيد العكس كان يقلب أثره سالبًا مضاعفًا (−2×).
EFFECTIVE_STATUSES = (JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED)

# قيود نظامية تاريخها داخل فترة إقرار مقدَّم بطبيعتها ولا تغيّر
# أرقام الإقرار: تسويته نفسها، الإقفال، السنة المالية، الافتتاحي،
# وإعادة التقييم. ما عداها يُمنع داخل فترة مقدَّمة (انظر post_journal).
# مصادر قيود فاتورة البيع ومرتجعها: مركز التكلفة يُقبل على سطورها
# الإيرادية (4xxx) والتكلفية (5xxx) لقياس الهامش لكل مركز.
SALES_COST_CENTER_SOURCES = ("sales_invoice", "sales_return")

FILED_PERIOD_EXEMPT_SOURCES = frozenset(
    {
        # نقل رصيد قبض غير مصنّف من 1990 إلى 2190 (M-015): إعادة تصنيف
        # داخل الميزانية لا تمسّ أرقام إقرار القيمة المضافة.
        "m015_reclass",
        "vat_settlement",
        "vat_adjustment",
        # تسوية خصم المنبع تخرج ما خُصم على فواتير الشراء (2130) ولا تمسّ
        # أرقام إقرار القيمة المضافة، فلا يمنعها تاريخها داخل فترة إقرار مقدَّم.
        "wht_settlement",
        "closing",
        "fiscal_year",
        "opening_entry",
        "revaluation",
        # إعادة تقييم الخزينة/البنك تُرحَّل بمصدر fx_revaluation لا revaluation،
        # فكانت تُحجب داخل فترة مقدَّمة رغم أنها تصحيح تقييم لا حركة تغيّر
        # أرقام الإقرار — نفس نية إعفاء revaluation.
        "fx_revaluation",
        # إعادة تقييم الفواتير المفتوحة (عملاء/موردون) بمصدر
        # fx_invoice_revaluation تُحرّك 1100/2000 مقابل 4720/5720 ولا تمسّ
        # 2100 ولا أي رقم في الإقرار، فكان حجبها داخل فترة مقدَّمة يمنع
        # إقفال فروق العملة غير المحققة عن شهر سبق تقديم إقراره — نفس
        # نية إعفاء fx_revaluation تمامًا.
        "fx_invoice_revaluation",
    }
)


# مصادر يجوز عكسها من شاشة القيود لأن لا مستند تشغيليًا خلفها
# ينفصل عن الأستاذ: القيد اليدوي (بلا مصدر)، الافتتاحي العام
# (تصحيحه الموثق عكسه ثم إعادة إدخاله)، وإهلاك الأصل (مجمعه
# مشتق من القيود المرحّلة فيعود بصفر ويُعاد تشغيله). ما عداها
# قيود مستندات: عكسها من اليومية يترك الفاتورة/المخزون/الضريبة
# على حالها (CF-02) فيُرفض ويُوجَّه المستخدم لشاشة المستند —
# إلا ما يزامنه reverse_journal نفسه بعلاقة صريحة أدناه.
JOURNAL_SCREEN_REVERSIBLE_SOURCES = frozenset({"", "opening_entry", "asset_depreciation"})


def journal_screen_reversal_allowed(entry) -> bool:
    """هل يجوز عكس القيد من شاشة القيود مباشرة؟

    مسارات المستندات الداخلية تستدعي reverse_journal بنفسها بعد
    تحديث مستندها ومخزونها، فلا تتأثر بهذا الفحص؛ هو لبوابة
    الواجهة العامة فقط. العلاقات المزامَنة داخل reverse_journal
    (تحويل خزينة/اعتراف دفعة/استبعاد أصل/مطالبة تأمين) تبقى قابلة
    للعكس من الشاشة، أما قيدا الإيصال والدفعة فلهما مسار مستند يزامن
    المستند نفسه فيُرفضان هنا — وكذلك استهلاك دفعة المورد المقدمة:
    عكسه من اليومية يعكس القيد الأساسي وحده ويترك فرق العملة المحقق
    وإعادة التصنيف المرتبطين به، فيُعكس من شاشة الاستهلاك أو من عكس
    الفاتورة وكلاهما يمر على reverse_supplier_advance_consumption.
    """
    root = entry
    while root.reversal_of_id is not None:
        root = root.reversal_of
    if root.source_type in JOURNAL_SCREEN_REVERSIBLE_SOURCES:
        return True
    # قيد مستند خزينة (إيصال تحصيل أو دفعة مورّد): عكسه من اليومية
    # يردّ الخزينة ويترك المستند قائمًا، فعكسه من شاشته ليمرّ على
    # reverse_customer_receipt / reverse_supplier_payment ويصبغ
    # المستند REVERSED (وقيد العكس) في معاملة واحدة.
    doc_txn = getattr(root, "treasury_transaction", None)
    if doc_txn is not None:
        if (
            getattr(doc_txn, "customer_receipt", None) is not None
            or getattr(doc_txn, "supplier_payment", None) is not None
        ):
            return False
        # حركة خزينة تخص مستندًا آخر (صرف عهدة، مرتجع تسوية عهدة، تسوية
        # أو تمويل صندوق نثريات، مستند عملة أجنبية): عكس قيدها من اليومية
        # يردّ النقد ويعكس القيد ويترك المستند قائمًا، فيُعكس المستند
        # بعدها فيردّ المبلغ مرة ثانية. تُعكس من شاشة المستند وحدها.
        # الحارس الأوسع (كل مستند يملك الحركة: مطعم، مقاولات، مرتبات…)
        # لبوابة شاشة اليومية وحدها؛ reverse_journal الداخلي يبقى على
        # القائمة الضيقة لأن المستندات تستدعيه لعكس حركاتها.
        from treasury.services import treasury_transaction_owner_screen

        if treasury_transaction_owner_screen(doc_txn) is not None:
            return False
    return bool(
        getattr(root, "treasury_transaction", None) is not None
        or getattr(root, "treasury_transfer", None) is not None
        or getattr(root, "advance_recognition", None) is not None
        or root.asset_disposals.exists()
        or root.asset_insurance_collections.exists()
        or root.asset_insurance_entitlements.exists()
    )


def branch_line_q(branch):
    """نطاق فرع واحد لسطور القيود: فرع السطر إن وُجد وإلا فرع القيد.

    التحويل بين فرعين قيد واحد بسطرين على فرعين، فتصفية التقارير
    بفرع القيد وحده كانت تُسند التحويل كله لفرع المرسِل وتخفي نصيب
    المستقبِل. السطور القديمة بلا فرع سطر تتبع فرع قيدها كما كانت.
    """
    pk = getattr(branch, "pk", branch)
    return Q(branch_id=pk) | Q(branch__isnull=True, entry__branch_id=pk)


class NegativeTreasuryConfirmationRequired(Exception):
    """تحذير: الترحيل يُنزل رصيد خزينة تحت الصفر ويحتاج تأكيدًا صريحًا.

    ليس ValueError عمدًا: كثير من الواجهات تلتقط ValueError وتحوّله
    إلى رد 400 نصي، فيضيع كود التحذير المنظم. هذا الاستثناء يصل إلى
    معالج الاستثناءات الموحد فيُرجع 409 بكود
    ``negative_treasury_confirmation_required`` وقائمة الحسابات
    المتأثرة وأرصدتها قبل الترحيل وبعده، فتطلب الواجهة تأكيد
    المستخدم وتعيد الطلب نفسه مع علم التأكيد. بلا تأكيد لا يُرحَّل
    شيء (الاستثناء داخل معاملة ذرية فيتراجع كل شيء).
    """

    code = "negative_treasury_confirmation_required"

    def __init__(self, warnings):
        self.warnings = warnings
        parts = []
        for w in warnings:
            if isinstance(w, dict):
                parts.append(
                    f"حساب «{w['account_name']}» ({w['account_code']}) رصيده "
                    f"{w['current_balance']} وسيصبح {w['resulting_balance']}"
                )
            else:
                # (كود السبب، الرسالة) — بوابات الرد النقدي في المبيعات:
                # لا حساب متأثر بعد، السبب هو ما يهم المستخدم.
                parts.append(str(w[1]))
        if all(not isinstance(w, dict) for w in warnings):
            # بوابات الرد النقدي: السبب ليس رصيد الخزينة، بل ما حُصّل على
            # الفاتورة. نص «سيُنزل رصيد الخزينة تحت الصفر» كان يضلّل
            # المستخدم وخزينته مموّلة.
            super().__init__("تأكيد مطلوب: " + "؛ ".join(parts) + " هل تريد المتابعة؟")
        else:
            super().__init__(
                "تحذير: هذا الترحيل سيُنزل رصيد الخزينة تحت الصفر — " + "؛ ".join(parts) + ". هل أنت متأكد؟"
            )

    def __reduce__(self):
        # قابلية التسلسل (مشغّل اختبارات متوازٍ/عمليات فرعية).
        return (self.__class__, (self.warnings,))


class BudgetOverrunConfirmationRequired(Exception):
    """تحذير إلزامي: مصروف يتجاوز سطر الموازنة المعتمد لشهره.

    ليس منعًا نهائيًا ولا مرورًا صامتًا: بلا تأكيد صريح يتوقف
    الترحيل برد 409، وبالتأكيد يُرحَّل ويُسجَّل المؤكِّد في التدقيق
    ويُشعَر مديرو الشركة (المدير المالي) بالبريد إن وُجد.
    """

    code = "budget_overrun_confirmation_required"

    def __init__(self, warnings):
        self.warnings = warnings
        parts = [
            f"حساب «{w['account_name']}» ({w['account_code']}) موازنة شهره "
            f"{w['budget_amount']} والفعلي قبله {w['actual_before']} "
            f"وسيصبح {w['actual_after']}"
            for w in warnings
        ]
        super().__init__("تحذير: هذا المصروف يتجاوز الموازنة المعتمدة — " + "؛ ".join(parts) + ". هل أنت متأكد؟")

    def __reduce__(self):
        return (self.__class__, (self.warnings,))


class BudgetOverrunConfirmationForbidden(Exception):
    """تأكيد تجاوز الموازنة بلا صلاحية `budgets:override` (بند ١٦٥).

    التأكيد فعل صلاحية لا مجرد علم في الطلب: المستخدم يرى التحذير ثم يؤكده
    — لكن من لا يملك `budgets:override` لا يتخطى سقف الموازنة بإرسال
    `confirm_budget_overrun=true` أو الترويسة. التحذير للمستخدم، والتخطي
    لصلاحية (نفس مبدأ اعتماد المستندات).
    """

    code = "budget_overrun_confirmation_forbidden"

    def __init__(self, warnings):
        self.warnings = warnings
        super().__init__("تخطي تحذير تجاوز الموازنة يحتاج صلاحية «تجاوز الموازنة» — اطلبها من مدير الشركة.")


def _budget_confirm_authorized(company, user) -> bool:
    """هل يملك المستخدم صلاحية تخطي تحذير تجاوز الموازنة؟

    المشرف العام يملك كل شيء (نفس قاعدة `user_has_permission`)، وبلا
    مستخدم (مسار نظامي) لا صلاحية تُفحص — فيُرفض التأكيد القادم من طلب
    بلا فاعل معروف.
    """
    from permissions.services import user_has_permission

    if user is None or not getattr(user, "pk", None):
        return False
    return user_has_permission(user, company, "budgets", "override")


def effective_journal_lines(company=None):
    """سطور القيود الداخلة في الأرصدة (مرحّلة + معكوسة)."""
    qs = JournalLine.objects.filter(entry__status__in=EFFECTIVE_STATUSES)
    if company is not None:
        qs = qs.filter(entry__company=company)
    return qs


def journal_entry_is_effective(entry) -> bool:
    """قيد فعّال محاسبيًا: غائب (بيانات قديمة بلا رابط) أو مرحّل.

    قيد معكوس ألغاه قيد العكس فلا أثر له — فالتحصيل/الدفعة المرتبطة
    به لا تُخصم من المستحق ولا من الكشف ولا من الأعمار (اتفاق
    effective lines نفسه، كما في _cumulative_invoice_difference).
    """
    return entry is None or entry.status == JournalEntry.Status.POSTED


def treasury_journal_is_effective(txn) -> bool:
    """حركة خزينة فعّالة محاسبيًا: بلا حركة/بلا قيد، أو قيدها مرحّل."""
    if txn is None:
        return True
    return journal_entry_is_effective(txn.journal_entry)


def effective_linked_journal_q(journal_path: str):
    """Q لمطابقة سجلٍّ قيده المرتبط فعّال: القيد غائب أو مرحّل.

    journal_path مثال: "treasury_transaction__journal_entry" للإيصال،
    أو "receipt__treasury_transaction__journal_entry" للتخصيص.
    """
    from django.db.models import Q

    parent_path = journal_path.rsplit("__", 1)[0]
    return (
        Q(**{f"{parent_path}__isnull": True})
        | Q(**{f"{journal_path}__isnull": True})
        | Q(**{f"{journal_path}__status": JournalEntry.Status.POSTED})
    )


def journal_reversal_flips(entry_ids) -> dict:
    """قلبات سلسلة العكس لكل قيد: {entry_id: [(تاريخ العكس، الاتجاه)]}.

    العكس الأول اتجاهه −1 (يُلغي أثر القيد من تاريخه)، وعكس العكس +1
    (يعيده)، وهكذا. القيد الأصلي يبقى في تاريخه: التقارير التاريخية
    تحتاج أن تعرف متى كان المستند فعّالًا ومتى انقلب، لا أن تحذفه من
    كل الفترات (كشف فبراير بعد عكس دفعة في مارس يظل يظهر الدفعة).
    """
    from accounting.models import JournalEntry

    flips = {jid: [] for jid in entry_ids if jid}
    root_of = {jid: jid for jid in flips}
    frontier = list(flips)
    sign = -1
    while frontier:
        children = list(
            JournalEntry.objects.filter(reversal_of_id__in=frontier).values_list("id", "reversal_of_id", "entry_date")
        )
        frontier = []
        for child_id, parent_id, entry_date in children:
            root = root_of[parent_id]
            root_of[child_id] = root
            flips[root].append((entry_date, sign))
            frontier.append(child_id)
        sign = -sign
    return flips


def entry_active_as_of(entry_id, flips, as_of_date, entry_status=None) -> bool:
    """هل القيد فعّال في تاريخ معيّن؟ (القلبات المؤرخة حتى التاريخ فقط).

    قيد بلا رابط فعّال دائمًا، وقيد عُكس لاحقًا كان فعّالًا قبل تاريخ
    العكس، وقيد عُكس ثم أُعيد (عكس العكس) عاد فعّالًا من تاريخ الإعادة.
    العكس في يوم الحركة نفسه يلغيها من ذلك اليوم (القلبة تُحتسب عند
    تاريخها لا بعده).

    entry_status: حالة القيد. قيد حالته REVERSED بلا قيد عكس مسجَّل
    (بيانات قديمة/عكس خارج المسار) لا يُعرف تاريخ عكسه، فيُعامل
    كملغًى من تاريخ حركته نفسه — وهو سلوك الفلتر القديم، فلا يظهر
    خصمًا في أعمار اليوم.
    """
    if entry_id is None:
        return True
    net = 1
    recorded = False
    for flip_date, sign in flips.get(entry_id, []):
        recorded = True
        if flip_date <= as_of_date:
            net += sign
    if not recorded and entry_status == JournalEntry.Status.REVERSED:
        return False
    return net > 0


# دليل الحسابات الافتراضي لكل شركة جديدة: (الكود، الاسم، النوع)
DEFAULT_CHART = [
    ("1000", "النقدية بالصندوق", ChartOfAccount.Kind.ASSET),
    ("1010", "البنك", ChartOfAccount.Kind.ASSET),
    ("1100", "العملاء — ذمم مدينة", ChartOfAccount.Kind.ASSET),
    ("1200", "المخزون", ChartOfAccount.Kind.ASSET),
    # أعمال تحت التنفيذ: خامة صُرفت لأمر شغل خدمة لم يُنجز بعد — أصل
    # متداول لا مصروف، وإلا تحمّلت قائمة الدخل تكلفة عمل لم يُسلَّم.
    ("1240", "أعمال تحت التنفيذ", ChartOfAccount.Kind.ASSET),
    # هامش الاعتماد المستندي: نقد محجوز لدى البنك لصالح اعتماد مفتوح.
    # أصل متداول لا مصروف — يُقفل عند التصفية أو يُرد عند الإلغاء.
    ("1260", "هامش اعتماد مستندي", ChartOfAccount.Kind.ASSET),
    ("1300", "مصروفات مدفوعة مقدمًا", ChartOfAccount.Kind.ASSET),
    ("2000", "الموردون — ذمم دائنة", ChartOfAccount.Kind.LIABILITY),
    ("2100", "ضريبة مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2105", "شيكات صادرة مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("3000", "رأس المال", ChartOfAccount.Kind.EQUITY),
    ("3100", "رصيد افتتاحي", ChartOfAccount.Kind.EQUITY),
    ("3200", "أرباح مرحلة", ChartOfAccount.Kind.EQUITY),
    ("3210", "احتياطي إعادة تقييم", ChartOfAccount.Kind.EQUITY),
    ("4000", "إيرادات المبيعات", ChartOfAccount.Kind.REVENUE),
    ("4100", "إيرادات الخدمات", ChartOfAccount.Kind.REVENUE),
    ("4200", "إيرادات أخرى", ChartOfAccount.Kind.REVENUE),
    # فائدة تقسيط البيع (بند ٥٣): إيراد تمويل مستقل عن إيراد البيع — يُثبت
    # عند تحصيل كل قسط، لا مع الفاتورة.
    ("4230", "إيرادات فوائد التقسيط", ChartOfAccount.Kind.REVENUE),
    # تعجيل سداد أقساط العربيات: الخصم يُقيَّد مدينًا على حساب مقابل
    # للإيراد (لا يُخصم من إيراد البيع ولا يُترك في 4230)، والغرامة
    # إيراد مستقل حتى يُرى أثر السياسة وحده في قائمة الدخل.
    ("4235", "خصم تعجيل سداد التقسيط", ChartOfAccount.Kind.REVENUE),
    ("4240", "إيرادات غرامات تعجيل السداد", ChartOfAccount.Kind.REVENUE),
    ("5000", "تكلفة البضاعة المباعة", ChartOfAccount.Kind.EXPENSE),
    ("5100", "فروقات التكلفة المعيارية", ChartOfAccount.Kind.EXPENSE),
    ("5200", "فروقات جرد المخزون", ChartOfAccount.Kind.EXPENSE),
    # شطب دواء صُرف للمريض ثم أُلغيت فاتورته: تُنقل تكلفته من 5000
    # (تكلفة البضاعة المباعة) إلى خسارة مسماة بدل أن تبقى بلا تفسير.
    ("5700", "شطب أدوية مصروفة", ChartOfAccount.Kind.EXPENSE),
    # فروقات جرد النقدية (صناديق النثريات): حساب مستقل بدل تحميل
    # العجز على 5200 فروقات جرد المخزون — عجز النقد ليس فرق مخزون.
    ("5790", "فروقات جرد النقدية (عجز/زيادة)", ChartOfAccount.Kind.EXPENSE),
    ("6000", "مصروفات عمومية وإدارية", ChartOfAccount.Kind.EXPENSE),
    # رسوم البنوك والعمولات: حساب مستقل عن المصروفات العمومية حتى يرى
    # صاحب الشركة كام يدفع للبنوك في السنة (رقم بيتفاوض عليه).
    ("6010", "مصروفات بنكية وعمولات", ChartOfAccount.Kind.EXPENSE),
    ("6100", "مصروفات النقل والشحن", ChartOfAccount.Kind.EXPENSE),
    # مصروفات شحنة التصدير (شحن دولي/ميناء/تأمين): مصروف بيع وقت التسليم،
    # لا تكلفة مخزون — البضاعة خرجت لعميل لا للحيازة.
    ("6110", "مصروفات التصدير والشحن الخارجي", ChartOfAccount.Kind.EXPENSE),
    # حسابات الموارد البشرية والمرتبات (النواة).
    ("1150", "سلف الموظفين", ChartOfAccount.Kind.ASSET),
    # عجز العهدة المحمَّل على الموظف: مديونية عليه لا مصروف، ومستقل عن
    # سلف الموظفين حتى لا يختلط رصيد السلف برصيد العجز في كشف واحد.
    ("1155", "عجز عهدة محمَّل على الموظف", ChartOfAccount.Kind.ASSET),
    # HR-17: مديونية صافي المرتب السالب — تُنشأ مع الدليل لا عند الطلب.
    ("1157", "ذمم الموظفين — صافي مرتب سالب", ChartOfAccount.Kind.ASSET),
    ("1160", "عهد الموظفين", ChartOfAccount.Kind.ASSET),
    ("2110", "ضريبة كسب العمل المستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2190", "قبض غير مصنّف", ChartOfAccount.Kind.LIABILITY),
    ("2200", "مستحقات المرتبات", ChartOfAccount.Kind.LIABILITY),
    ("2210", "اشتراكات تأمينات اجتماعية مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2120", "مصروفات مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2125", "مخصص الإجازات", ChartOfAccount.Kind.LIABILITY),
    ("6200", "مصروفات المرتبات والأجور", ChartOfAccount.Kind.EXPENSE),
    ("6210", "حصة صاحب العمل في التأمينات الاجتماعية", ChartOfAccount.Kind.EXPENSE),
    ("6215", "مصروف مخصص الإجازات", ChartOfAccount.Kind.EXPENSE),
    # حسابات المقاولات.
    ("1310", "محجوز ضمان مستخلصات — مدين", ChartOfAccount.Kind.ASSET),
    ("2300", "محجوز ضمان مقاولي الباطن", ChartOfAccount.Kind.LIABILITY),
    ("4300", "إيرادات عقود المقاولات", ChartOfAccount.Kind.REVENUE),
    ("6300", "تكاليف المشاريع", ChartOfAccount.Kind.EXPENSE),
    # حسابات الأصول الثابتة (المرحلة 5).
    ("1400", "الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    ("1410", "مجمع إهلاك الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    ("6400", "مصروف إهلاك الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    ("4210", "أرباح استبعاد الأصول الثابتة", ChartOfAccount.Kind.REVENUE),
    ("6401", "خسائر استبعاد الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    # حسابات القطاع الطبي (المرحلة 6).
    # ب31 (بند ٤٧): الاسم الحيادي بدل «ذمم شركات التأمين» — الحساب موجود في
    # دليل كل شركة (تجزئة ومطعم وخارجي كذلك)، واسم نشاط التأمين عليه كان
    # يوحي بذمة لا تخصّها. مطالبات التأمين تُقيَّد عليه كما هي.
    ("1120", "مدينون متنوعون (مطالبات)", ChartOfAccount.Kind.ASSET),
    # أوراق قبض: شيكات في الدرج لم تدخل البنك بعد (بند ٣٦). حساب مستقل عن
    # ذمم شركات التأمين حتى لا يختلط رصيد الشيكات برصيد المطالبات.
    ("1125", "أوراق قبض — شيكات تحت التحصيل", ChartOfAccount.Kind.ASSET),
    # شيكات برسم التحصيل (بند أحمد — العرف المحاسبي): الشيك الوارد بعد
    # إيداعه في البنك وقبل تحصيله. حساب مستقل عن أوراق القبض (1125) وعن
    # ذمم العملاء (1100): الورقة خرجت من الدرج ولم تدخل النقد.
    ("1130", "شيكات برسم التحصيل", ChartOfAccount.Kind.ASSET),
    ("4310", "إيرادات الخدمات الطبية", ChartOfAccount.Kind.REVENUE),
    # بند الباقة المنتهية: الاعتراف بمتبقي باقة انتهت صلاحيتها إيرادًا يُعرض
    # في حساب مستقل حتى يُقرأ منفصلًا في قائمة الدخل ولا يختلط بإيراد الخدمة.
    ("4315", "إيرادات باقات منتهية", ChartOfAccount.Kind.REVENUE),
    # بند ٥١: مخصص مطالبات التأمين المشكوك في تحصيلها. التزام تقديري
    # يقابل 1120 في الميزانية، فالمطالبة المرفوضة نهائيًا تُخصم منه بقيد
    # صريح بدل شطب صامت يخفي الخسارة. ومصروف تكوينه في 6490 — آخر شريط
    # 64xx وبرة تسلسل الإهلاك (6400/6401)، فيبقى 6405 و6415 حرين لحسابات
    # إهلاك فرعية تنشئها الشركات.
    ("2150", "مخصص مطالبات التأمين المشكوك في تحصيلها", ChartOfAccount.Kind.LIABILITY),
    ("6490", "مصروف مخصص مطالبات مشكوك في تحصيلها", ChartOfAccount.Kind.EXPENSE),
    # إيرادات مقدمة من المرضى (بند ٥١): باقات مدفوعة قبل تقديم الخدمة
    # وسلف المرضى. حساب مستقل عن 2140 حتى لا يختلط رصيد المرضى برصيد
    # عملاء المبيعات، فمطابقة 2140 مع دفتر سلف العملاء تبقى نظيفة.
    ("2145", "إيرادات مقدمة من المرضى", ChartOfAccount.Kind.LIABILITY),
    # حسابات العملات الأجنبية وخصم المنبع (الحزمة أ — النواة المحاسبية).
    ("1140", "ضريبة خصم منبع مدينة", ChartOfAccount.Kind.ASSET),
    ("2130", "ضريبة خصم منبع مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2140", "إيرادات مقدمة من العملاء", ChartOfAccount.Kind.LIABILITY),
    ("4710", "أرباح فروق عملة", ChartOfAccount.Kind.REVENUE),
    # فروق غير محققة (تقييم أرصدة العملات في الخزينة) — حساب مستقل عن
    # المحقق حتى لا يختلط ربح تحويل فعلي بإعادة تقييم.
    ("4720", "أرباح فروق عملة غير محققة", ChartOfAccount.Kind.REVENUE),
    ("5710", "خسائر فروق عملة", ChartOfAccount.Kind.EXPENSE),
    ("5720", "خسائر فروق عملة غير محققة", ChartOfAccount.Kind.EXPENSE),
    # بضاعة مسلّمة لم تُفوتر بعد (الحزمة ب — أذونات التسليم).
    ("1210", "بضاعة مسلّمة لم تُفوتر", ChartOfAccount.Kind.ASSET),
    # حسابات وساطة النقل: عهد سائقين، دفعات/مطالبات أصحاب عربيات،
    # وتأمين/ادخار محتجَز مستحق لصاحب العربية (التزام لا إيراد).
    ("1170", "عهد السائقين", ChartOfAccount.Kind.ASSET),
    ("1180", "دفعات ومطالبات أصحاب العربيات", ChartOfAccount.Kind.ASSET),
    ("1190", "دفعات مقدمة للموردين", ChartOfAccount.Kind.ASSET),
    ("1220", "تكلفة نقل مؤجلة — بوالص مسلمة لم تُفوتر", ChartOfAccount.Kind.ASSET),
    ("1230", "ذمم غير مفوترة — بوالص مسلمة", ChartOfAccount.Kind.ASSET),
    ("2320", "تأمين أصحاب العربيات المحتجَز", ChartOfAccount.Kind.LIABILITY),
    # ادخار صاحب العربية التزام مستقل عن التأمين (T-07): الخلط في حساب
    # واحد كان يجعل رصيد التأمين في التقرير مجموع الاثنين.
    ("2321", "ادخار أصحاب العربيات المحتجَز", ChartOfAccount.Kind.LIABILITY),
    ("5300", "مصروفات خدمات مشتراة", ChartOfAccount.Kind.EXPENSE),
    ("4010", "إيرادات نقل غير مفوترة", ChartOfAccount.Kind.REVENUE),
    # إيداع خزينة بلا مصدر محدد: كان يُرحَّل افتراضيًا على 4200 «إيرادات
    # أخرى» فيتضخم الإيراد والربح بقبض ليس إيرادًا (تحويل بين خزائن أو
    # إيداع مالك). الحساب الوسيط يجعل الحركة محايدة للربح حتى تُصنَّف.
    ("1990", "إيداعات وتحويلات خزينة غير مصنفة", ChartOfAccount.Kind.ASSET),
]


# الحسابات الرقابية: حسابات الدليل التي يقابلها دفتر فرعي أو سجل مستندات
# (ذمم العملاء والموردين، المخزون، الخزائن، الأصول، الضرائب، عهد وأرصدة
# أصحاب العربيات). رصيدها يجب أن يطابق دفتره الفرعي، فأي قيد يدوي عليها
# يُربك المطابقة. السياسة المعتمدة: لا يُمنع القيد (تصحيح مكتوب قد يكون
# مشروعًا) لكنه لا يمرّ صامتًا — يُسجَّل تحذير في سجل التدقيق باسم الحساب
# والمبلغ والبيان، فيبقى الفرق قابلًا للتفسير عند المطابقة.
# بند ٣٦: حساب أوراق القبض الافتراضي — مستقل عن ذمم شركات التأمين (1120)
# حتى لا يختلط رصيد الشيكات في الدرج برصيد المطالبات التأمينية.
NOTES_RECEIVABLE_CODE = "1125"

CONTROL_ACCOUNT_CODES = {
    "1000": "الصندوق — مطابقة النقدية",
    "1010": "البنك — مطابقة كشف البنك",
    "1020": "صندوق النثريات",
    "1100": "العملاء — دفتر الذمم المدينة",
    "1120": "مدينون متنوعون (مطالبات)",
    "1140": "ضريبة خصم منبع مدينة",
    "1150": "سلف الموظفين",
    "1155": "عجز عهدة محمَّل على الموظف",
    "1160": "عهد الموظفين",
    "1170": "عهد السائقين",
    "1180": "دفعات ومطالبات أصحاب العربيات",
    "1190": "دفعات مقدمة للموردين",
    "1200": "المخزون — حركات المخزن",
    "1210": "بضاعة مسلّمة لم تُفوتر",
    "1220": "تكلفة نقل مؤجلة — بوالص مسلمة",
    "1230": "ذمم غير مفوترة — بوالص مسلمة",
    "1400": "الأصول الثابتة — سجل الأصول",
    "1410": "مجمع إهلاك الأصول الثابتة",
    "1900": "جاري بين الفروع",
    "2000": "الموردون — دفتر الذمم الدائنة",
    "2020": "بضاعة مستلمة لم تُفوتر (GRNI)",
    "2100": "ضريبة القيمة المضافة — الإقرار",
    "2110": "ضريبة كسب العمل المستحقة",
    "2130": "ضريبة خصم منبع مستحقة",
    "2190": "قبض غير مصنّف",
    "2200": "مستحقات المرتبات",
    "2210": "اشتراكات تأمينات اجتماعية مستحقة",
    "2300": "محجوز ضمان مقاولي الباطن",
    "2320": "تأمين أصحاب العربيات المحتجَز",
    "2321": "ادخار أصحاب العربيات المحتجَز",
}

# نوع الحساب المتوقع لكل كود في الدليل الافتراضي. يُستخدم للتحقق أن الحساب
# الموجود في دليل الشركة هو فعلًا الحساب المقصود، لا كود أُعيد استخدامه
# لطبيعة أخرى في دليل مخصص.
_DEFAULT_CHART_KINDS = {code: kind for code, _name, kind in DEFAULT_CHART}


def control_account_reason(account) -> str | None:
    """سبب اعتبار حساب الشركة رقابيًا، أو None إن لم يكن رقابيًا.

    الحكم من حقل control_role على حساب الشركة نفسه، لا من الكود: دليل افتراضي
    يأخذه عند الإنشاء، ودليل مخصص يضبطه المشغّل على أي حساب يريد. فحساب يحمل
    كودًا رقابيًا لمعنى مختلف لا يُعدّ رقابيًا، وحساب بدور رقابي بكود مختلف
    يُفحص كما يجب.
    """
    role = (getattr(account, "control_role", "") or "").strip()
    if not role:
        return None
    return CONTROL_ACCOUNT_CODES.get(role, role)


LEAVE_PROVISION_DEFAULT_CODES = {
    "leave_provision_account": "2125",
    "leave_provision_expense_account": "6215",
}


def seed_missing_chart_accounts(company: Company, existing_codes: set[str]):
    """Add only missing template accounts, without changing accounting settings."""
    from .statement_class import derive_statement_class as _derive
    from countries.services import chart_for_seed

    to_create = [
        ChartOfAccount(
            company=company,
            code=code,
            name_ar=name,
            kind=kind,
            # الحسابات الرقابية تأخذ دورها من الدليل الافتراضي؛ الشركة تستطيع
            # تغييره أو ضبطه على حسابات أخرى بدليلها المخصص.
            control_role=code if code in CONTROL_ACCOUNT_CODES else "",
            # تصنيف القوائم يُبذر مع الحساب: حساب جديد بلا تصنيف كان يظهر
            # في قسم «بنود تحتاج تصنيف» في الميزانية، فشركة جديدة تُفتح على
            # ميزانية بلا تقسيم. القاعدة نفسها التي تملأ بها الهجرة الحسابات
            # القائمة (0026) ونفس الدالة، فلا يختلف حساب جديد عن قديم.
            statement_class=_derive(kind, [name], [code])[0],
        )
        for code, name, kind in chart_for_seed(company.country)
        if code not in existing_codes
    ]
    ChartOfAccount.objects.bulk_create(to_create)


def seed_default_chart(company: Company):
    """إنشاء دليل الحسابات الافتراضي للشركة (إن لم يكن موجودًا)."""
    existing = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
    seed_missing_chart_accounts(company, existing)
    # بند ٣٦: ربط أوراق القبض جاهزًا من إنشاء الشركة. قبل هذا كان الشيك
    # الوارد المؤجل يُرفض على شركة جديدة حتى يُربط الحساب يدويًا من
    # «ربط الحسابات المحاسبية»، وشيك التأمين كان يُقيَّد على «ذمم شركات
    # التأمين» (1120) نفسه. الربط الافتراضي 1125 (أوراق قبض) لا يمسّ
    # ربطًا اختاره المستخدم: يُكتب فقط إن كان الحقل فارغًا.
    # نفس مسار accounting_settings() بدل تكرار get_or_create محليًا.
    settings_row = accounting_settings(company)
    if settings_row.notes_receivable_account_id is None:
        notes_account = ChartOfAccount.objects.filter(company=company, code=NOTES_RECEIVABLE_CODE).first()
        if notes_account is not None:
            settings_row.notes_receivable_account = notes_account
            settings_row.save(update_fields=["notes_receivable_account"])
    # الربط الافتراضي عند بذر الدليل: ضريبة المدخلات (2100) والخصم من المنبع
    # (2130) — أول شهادة باطن بضريبة أو أول تسوية خصم منبع في شركة جديدة كانت
    # تُرفض «الحساب غير مربوط» — واحتجازات تسوية صاحب العربية (خصم المنبع ١٪،
    # والتأمين، والادخار) مربوطة بحساباتها القياسية. الربط صريح لا كود محفور
    # في خدمة التسوية، فلا تُحاسَب شركة على حساب لم تختره، ويُكتب الحقل فقط
    # إن كان فارغًا فلا يُلمس ربط اختاره المستخدم.
    # **خارج `if not existing` بقصد**: شركة قائمة دليلها مكتمل وفيه حقول
    # فارغة تتعبّى هي كذلك — إعادة البذر هي مسارها الوحيد للربط التلقائي.
    default_links = {
        "input_vat_account": INPUT_VAT_CODE,
        "withholding_tax_account": WHT_PAYABLE_CODE,
        # بند ورقة القرار ٣: أول تسوية عملة أو أول فائدة بنكية في شركة جديدة
        # كانت تقف «الحساب غير مربوط». الفروق المحققة (4710/5710) منفصلة عن
        # غير المحققة (4720/5720) عمدًا، والدخل البنكي على 4200 «إيرادات أخرى».
        "realized_fx_gain_account": "4710",
        "realized_fx_loss_account": "5710",
        # غير المحققة منفصلة عن المحققة: إعادة التقييم تقيّد هنا، والنقل
        # إلى 4710/5710 يحدث عند السداد. بلا ربط كان كل مسار يستدعي الكود
        # أو يُنشئه في شجرة العميل.
        "unrealized_fx_gain_account": "4720",
        "unrealized_fx_loss_account": "5720",
        "bank_income_account": "4200",
        "owner_wht_account": "2130",
        "owner_insurance_account": "2320",
        "owner_savings_account": "2321",
    }
    linked_fields = []
    for field, code in default_links.items():
        if getattr(settings_row, f"{field}_id") is not None:
            continue
        default_account = ChartOfAccount.objects.filter(company=company, code=code).first()
        if default_account is not None:
            setattr(settings_row, field, default_account)
            linked_fields.append(field)
    if linked_fields:
        settings_row.save(update_fields=linked_fields)
    # اربط حسابات مخصصات الإجازة وهامش الاعتماد عند إنشاء الدليل أول مرة فقط؛
    # لا تغيّر ربط الدليل القائم. حقول مستقلة تمامًا عن الخريطة أعلاه.
    if not existing:
        defaults = {**LEAVE_PROVISION_DEFAULT_CODES, "lc_margin_account": "1260"}
        accounts = {
            account.code: account
            for account in ChartOfAccount.objects.filter(company=company, code__in=defaults.values())
        }
        updated = []
        for field, code in defaults.items():
            if getattr(settings_row, f"{field}_id") is None:
                setattr(settings_row, field, accounts[code])
                updated.append(field)
        if updated:
            settings_row.save(update_fields=updated)
    # خريطة الزكاة تُبذر بعد الدليل: لا تُبذر إلا إذا كان الدليل مطابقًا
    # تمامًا للدليل الافتراضي (راجع integrations.services.seed_zakat_roles)،
    # فلا تُخمّن دورًا لحساب في دليل مخصص.
    try:
        from integrations.services import seed_zakat_roles
    except ImportError:  # pragma: no cover — يحدث فقط في تهيئة جزئية
        return ChartOfAccount.objects.filter(company=company)
    seed_zakat_roles(company)
    return ChartOfAccount.objects.filter(company=company)


def get_account(company: Company, code: str) -> ChartOfAccount:
    """حساب بالكود — يرفع خطأ واضحًا إن لم يوجد."""
    try:
        return ChartOfAccount.objects.get(company=company, code=code)
    except ChartOfAccount.DoesNotExist as exc:
        raise ValueError(f"الحساب {code} غير موجود في دليل حسابات الشركة.") from exc


# أسماء الحسابات التي قد تُنشأ عند الحاجة (لشركات أُنشئت قبل إضافتها للدليل).
_KNOWN_ACCOUNTS = {
    "1020": ("صندوق النثريات", ChartOfAccount.Kind.ASSET),
    "1990": ("إيداعات وتحويلات خزينة غير مصنفة", ChartOfAccount.Kind.ASSET),
    # حساب جاري بين الفروع: الطرف المقابل لنقل المخزون بين فرعين —
    # بدونه تنقص أصول الفرع المرسل بلا التزام مقابل فتصير ميزانية
    # الفرع غير متوازنة (والشركة متوازنة لأن القيد على 1200 وحده).
    "1900": ("حساب جاري بين الفروع", ChartOfAccount.Kind.ASSET),
    "2020": ("بضاعة مستلمة لم تُفوتر", ChartOfAccount.Kind.LIABILITY),
    # بند 44: الشيك الصادر المؤجل يُدان به المورد ويُقيَّد الوسيط حتى التحصيل.
    "2105": ("شيكات صادرة مستحقة", ChartOfAccount.Kind.LIABILITY),
    "5100": ("فروقات التكلفة المعيارية", ChartOfAccount.Kind.EXPENSE),
    "5200": ("فروقات جرد المخزون", ChartOfAccount.Kind.EXPENSE),
    "5700": ("شطب أدوية مصروفة", ChartOfAccount.Kind.EXPENSE),
    # فروق التسوية اليدوية في إقرار القيمة المضافة: التسوية ليست
    # قيدًا في الدفاتر، فحساب 2100 يُقفل بالمبلغ الدفتري فقط والفرق
    # اليدوي يُرحّل هنا بدل أن يبقى بقية دائمة في 2100.
    "5990": ("فروقات تسوية ضريبية", ChartOfAccount.Kind.EXPENSE),
    # فروق العملة غير المحققة (إعادة تقييم أرصدة العملات): حسابان منفصلان
    # عن 4710/5710 المحققين — الفرق غير المحقق يزول بالسداد أو بتغير
    # السعر، والمحقق يثبت عند السداد، وخلطهما يجعل الربح غير المحقق يبدو
    # محققًا في قائمة الدخل.
    "4720": ("أرباح فروق عملة غير محققة", ChartOfAccount.Kind.REVENUE),
    "5720": ("خسائر فروق عملة غير محققة", ChartOfAccount.Kind.EXPENSE),
    "5790": ("فروقات جرد النقدية (عجز/زيادة)", ChartOfAccount.Kind.EXPENSE),
    "1150": ("سلف الموظفين", ChartOfAccount.Kind.ASSET),
    "1155": ("عجز عهدة محمَّل على الموظف", ChartOfAccount.Kind.ASSET),
    # رسوم جمركية عابرة: أصل يُدين وقت البيان ويُصفَّر عند الاستلام بالمبلغ
    # المرحّل فعلًا — حتى لا تظهر الرسوم مصروفًا في قائمة الدخل قبل الاستلام.
    # رسوم جمركية عابرة: كود مستقل (1235) لا 1230 — و1230 في الدليل
    # الافتراضي «ذمم غير مفوترة — بوالص مسلمة» (حساب رقابي)، فاستخدامه
    # عابرًا للجمارك كان يخلط رسومًا بأصل آخر ويسمّي الحساب باسم لا يخصه.
    "1235": ("رسوم جمركية عابرة (أصل)", ChartOfAccount.Kind.ASSET),
    # حصة التأمينات التي يتحملها الموظف في شهر بلا أجر (أو في أيام لم
    # يعملها): التزام كامل للمصلحة (2210) ومقابله مديونية عليه لا مصروف.
    "1156": ("مديونية تأمينات الموظف", ChartOfAccount.Kind.ASSET),
    # HR-17: صافي مرتب سالب = مديونية على الموظف (أصل)، لا التزام سالب.
    "1157": ("ذمم الموظفين — صافي مرتب سالب", ChartOfAccount.Kind.ASSET),
    "1160": ("عهد الموظفين", ChartOfAccount.Kind.ASSET),
    "2110": ("ضريبة كسب العمل المستحقة", ChartOfAccount.Kind.LIABILITY),
    "2120": ("مصروفات مستحقة", ChartOfAccount.Kind.LIABILITY),
    "2125": ("مخصص الإجازات", ChartOfAccount.Kind.LIABILITY),
    "2190": ("قبض غير مصنّف", ChartOfAccount.Kind.LIABILITY),
    "2200": ("مستحقات المرتبات", ChartOfAccount.Kind.LIABILITY),
    "2210": ("اشتراكات تأمينات اجتماعية مستحقة", ChartOfAccount.Kind.LIABILITY),
    "6200": ("مصروفات المرتبات والأجور", ChartOfAccount.Kind.EXPENSE),
    "6210": ("حصة صاحب العمل في التأمينات الاجتماعية", ChartOfAccount.Kind.EXPENSE),
    "6215": ("مصروف مخصص الإجازات", ChartOfAccount.Kind.EXPENSE),
    "6220": ("مصروف الزكاة", ChartOfAccount.Kind.EXPENSE),
    "2220": ("زكاة مستحقة", ChartOfAccount.Kind.LIABILITY),
    "1310": ("محجوز ضمان مستخلصات — مدين", ChartOfAccount.Kind.ASSET),
    "2300": ("محجوز ضمان مقاولي الباطن", ChartOfAccount.Kind.LIABILITY),
    "4300": ("إيرادات عقود المقاولات", ChartOfAccount.Kind.REVENUE),
    "6300": ("تكاليف المشاريع", ChartOfAccount.Kind.EXPENSE),
    "1400": ("الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    "1410": ("مجمع إهلاك الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    "6400": ("مصروف إهلاك الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    "4210": ("أرباح استبعاد الأصول الثابتة", ChartOfAccount.Kind.REVENUE),
    "6401": ("خسائر استبعاد الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    "1420": ("ذمم تعويضات تأمين الأصول", ChartOfAccount.Kind.ASSET),
    "4220": ("تعويضات تأمين الأصول", ChartOfAccount.Kind.REVENUE),
    "1120": ("مدينون متنوعون (مطالبات)", ChartOfAccount.Kind.ASSET),
    "1125": ("أوراق قبض — شيكات تحت التحصيل", ChartOfAccount.Kind.ASSET),
    "1130": ("شيكات برسم التحصيل", ChartOfAccount.Kind.ASSET),
    "4310": ("إيرادات الخدمات الطبية", ChartOfAccount.Kind.REVENUE),
    "4315": ("إيرادات باقات منتهية", ChartOfAccount.Kind.REVENUE),
    "4230": ("إيرادات فوائد التقسيط", ChartOfAccount.Kind.REVENUE),
    "4235": ("خصم تعجيل سداد التقسيط", ChartOfAccount.Kind.REVENUE),
    "4240": ("إيرادات غرامات تعجيل السداد", ChartOfAccount.Kind.REVENUE),
    "3200": ("أرباح مرحلة", ChartOfAccount.Kind.EQUITY),
    "3210": ("احتياطي إعادة تقييم", ChartOfAccount.Kind.EQUITY),
    "1140": ("ضريبة خصم منبع مدينة", ChartOfAccount.Kind.ASSET),
    "2130": ("ضريبة خصم منبع مستحقة", ChartOfAccount.Kind.LIABILITY),
    "2140": ("إيرادات مقدمة من العملاء", ChartOfAccount.Kind.LIABILITY),
    "2145": ("إيرادات مقدمة من المرضى", ChartOfAccount.Kind.LIABILITY),
    "2150": ("مخصص مطالبات التأمين المشكوك في تحصيلها", ChartOfAccount.Kind.LIABILITY),
    "6490": ("مصروف مخصص مطالبات مشكوك في تحصيلها", ChartOfAccount.Kind.EXPENSE),
    "4710": ("أرباح فروق عملة", ChartOfAccount.Kind.REVENUE),
    "5710": ("خسائر فروق عملة", ChartOfAccount.Kind.EXPENSE),
    "1210": ("بضاعة مسلّمة لم تُفوتر", ChartOfAccount.Kind.ASSET),
    "1170": ("عهد السائقين", ChartOfAccount.Kind.ASSET),
    "1180": ("دفعات ومطالبات أصحاب العربيات", ChartOfAccount.Kind.ASSET),
    "1190": ("دفعات مقدمة للموردين", ChartOfAccount.Kind.ASSET),
    "1220": ("تكلفة نقل مؤجلة — بوالص مسلمة لم تُفوتر", ChartOfAccount.Kind.ASSET),
    "1240": ("أعمال تحت التنفيذ", ChartOfAccount.Kind.ASSET),
    "2320": ("تأمين أصحاب العربيات المحتجَز", ChartOfAccount.Kind.LIABILITY),
    "2321": ("ادخار أصحاب العربيات المحتجَز", ChartOfAccount.Kind.LIABILITY),
    # خدمات مشتراة من موردين (بنود منتج خدمة في فاتورة الشراء): مصروف
    # مباشر — لا تدخل المخزون ولا طبقات التكلفة.
    "5300": ("مصروفات خدمات مشتراة", ChartOfAccount.Kind.EXPENSE),
}


def get_or_create_account(company: Company, code: str) -> ChartOfAccount:
    """حساب بالكود — يُنشأ بالاسم الافتراضي إن كان من الحسابات المعروفة
    ولم يوجد بعد (لشركات أُنشئت قبل إضافته للدليل الافتراضي)."""
    try:
        return ChartOfAccount.objects.get(company=company, code=code)
    except ChartOfAccount.DoesNotExist:
        pass
    known = _KNOWN_ACCOUNTS.get(code)
    if known is None:
        raise ValueError(f"الحساب {code} غير موجود في دليل حسابات الشركة.")
    name_ar, kind = known
    account, _ = ChartOfAccount.objects.get_or_create(
        company=company,
        code=code,
        # control_role مثل المزروع: بدونه الحساب المنشأ عند الطلب لا يُسجّل
        # تحذير الحساب الرقابي عند القيد اليدوي عليه (مراجعة 0054).
        defaults={
            "name_ar": name_ar,
            "kind": kind,
            "control_role": code if code in CONTROL_ACCOUNT_CODES else "",
        },
    )
    return account


# أسماء الربطات المحاسبية كما تظهر في الرسائل والواجهة.
# حسابا الضريبة الافتراضيان — يُربطان عند بذر الدليل إن كان الحقل فارغًا.
INPUT_VAT_CODE = "2100"
WHT_PAYABLE_CODE = "2130"
# أكواد قياسية لأدوار لها ربط في إعدادات المحاسبة — تُستخدم كسقوط أخير
# فقط، وفي بذر الربط الافتراضي عند تفعيل النشاط.
ACCRUED_EXPENSE_CODE = "2120"
CUSTOMER_ADVANCE_CODE = "2140"
INSURANCE_PAYABLE_CODE = "2210"
INSURANCE_RECEIVABLE_CODE = "1120"
INVENTORY_CODE = "1200"
PRICE_VARIANCE_CODE = "5100"
GENERAL_EXPENSE_CODE = "6000"
BANK_FEES_CODE = "6010"
DEFAULT_REVENUE_CODE = "4000"
UNREALIZED_FX_GAIN_CODE = "4720"
UNREALIZED_FX_LOSS_CODE = "5720"
PAYROLL_EXPENSE_CODE = "6200"
PAYROLL_PAYABLE_CODE = "2200"
PAYROLL_TAX_PAYABLE_CODE = "2110"
EMPLOYEE_LOAN_CODE = "1150"
OPENING_EQUITY_CODE = "3100"
CASH_COUNT_VARIANCE_CODE = "5790"
STOCK_COUNT_VARIANCE_CODE = "5200"
PROJECT_COST_CODE = "6300"
EMPLOYEE_CUSTODY_CODE = "1160"
DRIVER_CUSTODY_CODE = "1170"
OWNER_ADVANCE_CODE = "1180"
MEDICAL_REVENUE_CODE = "4310"
EXPIRED_PACKAGE_REVENUE_CODE = "4315"
UNCLASSIFIED_RECEIPT_CODE = "2190"
# «إيداعات في الطريق» — أصل بطبيعته، لا يُقيَّد دائنًا في قيد جديد.
DEPOSITS_IN_TRANSIT_CODE = "1990"
PETTY_CASH_CODE = "1020"
INTER_BRANCH_CLEARING_CODE = "1900"
WIP_CODE = "1240"
DELIVERED_NOT_INVOICED_CODE = "1210"
RETENTION_RECEIVABLE_CODE = "1310"
RETENTION_PAYABLE_CODE = "2300"
WHT_RECEIVABLE_CODE = "1140"
RETAINED_EARNINGS_CODE = "3200"
SERVICES_REVENUE_CODE = "4100"
PURCHASED_SERVICES_CODE = "5300"
ZAKAT_PAYABLE_CODE = "2220"
TAX_SETTLEMENT_DIFFERENCE_CODE = "5990"
CONTRACT_REVENUE_CODE = "4300"
ZAKAT_EXPENSE_CODE = "6220"
EMPLOYER_INSURANCE_EXPENSE_CODE = "6210"
EMPLOYEE_INSURANCE_RECEIVABLE_CODE = "1156"
MEDICINE_WRITEOFF_CODE = "5700"
DEFERRED_TRANSPORT_COST_CODE = "1220"
BANK_INCOME_CODE = "4200"
OWNER_INSURANCE_CODE = "2320"
OWNER_SAVINGS_CODE = "2321"
TRANSPORT_COST_CODE = "6100"
EXPORT_COST_CODE = "6110"

ACCOUNT_SETTING_LABELS = {
    "unbilled_revenue_account": "الإيراد غير المفوتر",
    "unbilled_receivable_account": "الذمم غير المفوترة",
    "transport_cost_account": "تكلفة النقل",
    "expired_package_revenue_account": "إيرادات الباقات المنتهية",
    "cheques_under_collection_account": "شيكات برسم التحصيل",
    "owner_payable_account": "مستحق صاحب العربية",
    "owner_wht_account": "خصم منبع أصحاب العربيات",
    "owner_insurance_account": "تأمين أصحاب العربيات المحتجَز",
    "owner_savings_account": "ادخار أصحاب العربيات المحتجَز",
    "accrued_expense_account": "المصروفات المستحقة",
    "lc_margin_account": "هامش الاعتماد المستندي",
    "export_cost_account": "مصروفات التصدير",
    "trip_expense_account": "مصروفات الرحلات",
    "realized_fx_gain_account": "أرباح فروق عملة محققة",
    "realized_fx_loss_account": "خسائر فروق عملة محققة",
    "bank_income_account": "إيرادات/فروق بنكية",
    "input_vat_account": "ضريبة القيمة المضافة على المدخلات",
    "customer_advance_account": "الدفعات المقدمة من العملاء",
    "insurance_payable_account": "اشتراكات التأمينات الاجتماعية المستحقة",
    "insurance_receivable_account": "ذمم شركات التأمين (مطالبات)",
    "inventory_account": "المخزون الافتراضي",
    "price_variance_account": "فروق سعر/تكلفة الشراء",
    "general_expense_account": "المصروفات العمومية والإدارية",
    "bank_fees_account": "المصروفات البنكية والعمولات",
    "default_revenue_account": "إيراد المبيعات الافتراضي",
    "payroll_expense_account": "مصروف المرتبات",
    "payroll_payable_account": "صافي المرتبات المستحقة",
    "payroll_tax_payable_account": "ضريبة كسب العمل المستحقة",
    "employee_loan_receivable_account": "سلف الموظفين",
    "opening_equity_account": "الرصيد الافتتاحي (حقوق ملكية)",
    "cash_count_variance_account": "فروق جرد النقدية",
    "stock_count_variance_account": "فروق جرد المخزون",
    "project_cost_account": "تكاليف المشاريع",
    "employee_custody_account": "عهد الموظفين",
    "driver_custody_account": "عهد السائقين",
    "owner_advance_account": "دفعات ومطالبات أصحاب العربيات",
    "medical_revenue_account": "إيرادات الخدمات الطبية",
    "unclassified_receipt_account": "القبض غير المصنّف",
    "deposits_in_transit_account": "إيداعات في الطريق",
    "petty_cash_account": "صندوق النثريات",
    "inter_branch_clearing_account": "جارٍ بين الفروع",
    "work_in_progress_account": "أعمال تحت التنفيذ",
    "delivered_not_invoiced_account": "بضاعة مسلّمة لم تُفوتر",
    "retention_receivable_account": "محجوز ضمان مستخلصات — مدين",
    "retention_payable_account": "محجوز ضمان مقاولي الباطن",
    "wht_receivable_account": "ضريبة خصم منبع مدينة",
    "retained_earnings_account": "أرباح مرحلة",
    "services_revenue_account": "إيرادات الخدمات",
    "purchased_services_account": "خدمات مشتراة",
    "zakat_payable_account": "زكاة مستحقة",
    "tax_settlement_difference_account": "فروقات تسوية ضريبية",
    "contract_revenue_account": "إيرادات عقود المقاولات",
    "zakat_expense_account": "مصروف الزكاة",
    "employer_insurance_expense_account": "حصة صاحب العمل في التأمينات",
    "employee_insurance_receivable_account": "مديونية تأمينات الموظف",
    "medicine_writeoff_account": "شطب أدوية مصروفة",
    "deferred_transport_cost_account": "تكلفة نقل مؤجلة",
    "withholding_tax_account": "الخصم من المنبع",
    "eos_provision_account": "مخصص نهاية الخدمة",
    "eos_provision_expense_account": "مصروف مخصص نهاية الخدمة",
    "leave_provision_account": "مخصص الإجازات (الالتزام)",
    "leave_provision_expense_account": "مصروف مخصص الإجازات (تقديري)",
    "notes_receivable_account": "أوراق قبض",
    "medical_claims_provision_account": "مخصص مطالبات التأمين",
    "customer_control_account": "حساب العملاء الرقابي",
    "supplier_control_account": "حساب الموردين الرقابي",
    "unrealized_fx_gain_account": "أرباح فروق عملة غير محققة",
    "unrealized_fx_loss_account": "خسائر فروق عملة غير محققة",
}

# الكودان القياسيان لحسابي المراقبة — يُستخدمان فقط عند غياب الربط، فلا
# تتغير شركة قائمة. كل استدعاء في الخدمات يمر بدالة التحقق أدناه.
CUSTOMER_CONTROL_CODE = "1100"
SUPPLIER_CONTROL_CODE = "2000"


def accounting_settings(company: Company):
    """إعدادات المحاسبة للشركة (تُنشأ فارغة عند أول طلب، بلا أي ربط)."""
    from .models import AccountingSettings

    settings_row, _ = AccountingSettings.objects.get_or_create(company=company)
    return settings_row


def linked_account_code(company: Company, field: str, fallback: str) -> str:
    """كود الحساب المربوط لدور، أو الكود القياسي إن لم يُربط.

    للقراءات فقط (تقارير وحركات): الترحيل يرفض عند غياب الربط، أما التقرير
    فلا يُسقط نفسه — يقرأ الكود القياسي كما كان. والحقل الغائب (شركة على
    نسخة أقدم) يرجع الكود القياسي بدل استثناء.
    """
    account = getattr(accounting_settings(company), field, None)
    if account is not None and account.company_id == company.pk and account.is_active:
        return account.code
    return fallback


def linked_account(company: Company, field: str) -> ChartOfAccount:
    """الحساب المربوط لهذه الشركة، أو خطأ يسمّي الربط الناقص وطريق إصلاحه.

    لا إنشاء تلقائي ولا تعديل على شجرة الحسابات: الحساب يأتي من ربط
    صريح في إعدادات المحاسبة، وغيابه يوقف العملية.
    """
    label = ACCOUNT_SETTING_LABELS.get(field, field)
    account = getattr(accounting_settings(company), field, None)
    if account is None:
        raise ValueError(
            f"حساب «{label}» غير مربوط لهذه الشركة — اربطه من دليل الحسابات ← ربط الحسابات المحاسبية قبل ترحيل العملية."
        )
    if account.company_id != company.pk:
        raise ValueError(f"الحساب المربوط لـ«{label}» يتبع شركة أخرى — صحّح الربط من إعدادات المحاسبة.")
    if not account.is_active:
        raise ValueError(f"الحساب المربوط لـ«{label}» ({account.code}) غير نشط — فعّله أو اربط حسابًا آخر.")
    return account


def _control_account(company: Company, field: str, fallback_code: str) -> ChartOfAccount:
    """حساب المراقبة من ربط الشركة، وإلا الكود القياسي — بلا إنشاء ولا تعديل.

    الربط يسبق الكود دائمًا. الربط غير الصالح (حساب شركة أخرى، أو حساب
    محذوف) يُرفض برسالة تسمّي الربط؛ ولا يُسقط صامتًا إلى 1100/2000 لأن
    السقوط الصامت يقيّد ذممًا على حساب لا يقصده المشغّل.
    """
    label = ACCOUNT_SETTING_LABELS.get(field, field)
    account = getattr(accounting_settings(company), field, None)
    if account is None:
        return get_account(company, fallback_code)
    if account.company_id != company.pk:
        raise ValueError(f"حساب «{label}» مربوط بحساب يتبع شركة أخرى — صحّح الربط من إعدادات المحاسبة.")
    if not account.is_active:
        raise ValueError(f"حساب «{label}» المربوط ({account.code}) غير نشط — فعّله أو اربط حسابًا آخر.")
    return account


def _control_account_or_create(company: Company, field: str, fallback_code: str) -> ChartOfAccount:
    """حساب المراقبة من الربط، وإلا الكود القياسي **يُنشأ إن غاب عن الدليل**.

    لمسارات الإنشاء والتجهيز فقط (تجهيز الشركة، حسابات المرتبات): كانت
    تُنشئ الحساب عند الحاجة قبل إضافة الربط، والرفض هنا يوقف إنشاء شركة على
    دليل قديم لم يعرف الحساب. الترحيل يبقى على `_control_account` الصارم:
    الربط غير الصالح مرفوض في الحالتين.

    للحسابات التي لم تكن في كل الأدلة القياسية (6210/1156 مثلًا) وكانت
    مواقعها القديمة تُنشئها عند الحاجة: الرفض هنا يوقف إنشاء الشركة وترحيل
    المرتبات على دليل لا يحتويها، وهو أسوأ من إنشاء الحساب القياسي.
    """
    label = ACCOUNT_SETTING_LABELS.get(field, field)
    account = getattr(accounting_settings(company), field, None)
    if account is None:
        return get_or_create_account(company, fallback_code)
    if account.company_id != company.pk:
        raise ValueError(f"حساب «{label}» مربوط بحساب يتبع شركة أخرى — صحّح الربط من إعدادات المحاسبة.")
    if not account.is_active:
        raise ValueError(f"حساب «{label}» المربوط ({account.code}) غير نشط — فعّله أو اربط حسابًا آخر.")
    return account


def customer_control_account(company: Company) -> ChartOfAccount:
    """حساب العملاء الرقابي: الربط إن وُجد، وإلا 1100."""
    return _control_account(company, "customer_control_account", CUSTOMER_CONTROL_CODE)


def supplier_control_account(company: Company) -> ChartOfAccount:
    """حساب الموردين الرقابي: الربط إن وُجد، وإلا 2000."""
    return _control_account(company, "supplier_control_account", SUPPLIER_CONTROL_CODE)


def vat_account(company: Company) -> ChartOfAccount:
    """حساب ضريبة القيمة المضافة (٢١٠٠): الربط إن وُجد، وإلا الكود القياسي.

    حساب واحد للمدخلات والمخرجات في هذا الدليل: ضريبة الفواتير مدينة عند
    الشراء ودائنة عند البيع، وإقرار الضريبة يقرأ صافي حركته. فالربط واحد
    لكل من يُقيّد الضريبة ومن يقرأها — الإقرار والتقارير والترحيل — وإلا
    رحّلت الشركة ضريبتها على حساب مربوط وقرأ الإقرار ٢١٠٠ فلم يرَ شيئًا.
    """
    return _control_account(company, "input_vat_account", INPUT_VAT_CODE)


def input_vat_account(company: Company) -> ChartOfAccount:
    """اسم قديم لحساب الضريبة نفسه — يبقى للتوافق مع مسارات المشتريات."""
    return vat_account(company)


def withholding_tax_account(company: Company) -> ChartOfAccount:
    """حساب الخصم من المنبع: الربط إن وُجد، وإلا الكود القياسي 2130."""
    return _control_account(company, "withholding_tax_account", WHT_PAYABLE_CODE)


def accrued_expense_account(company: Company) -> ChartOfAccount:
    """حساب المصروفات المستحقة: الربط إن وُجد، وإلا الكود القياسي 2120.

    مستحقات الرحلات والمطالبات تُقيَّد هنا، فشركة ربطت «المصروفات المستحقة»
    على حساب فرعي من شجرتها لا تُقيَّد التزاماتها على 2120 الجذر.
    """
    return _control_account(company, "accrued_expense_account", ACCRUED_EXPENSE_CODE)


def customer_advance_account(company: Company) -> ChartOfAccount:
    """حساب الدفعات المقدمة من العملاء: الربط إن وُجد، وإلا الكود القياسي 2140.

    مرتجع المبيعات وسلف المقاولات والشيك المؤجل تقبض رصيد العميل هنا.
    كان الطلب بالكود مباشرة (أو بإنشائه إن غاب) — وشركة بدليل مختلف كانت
    تلقى 2140 مزروعًا في شجرتها بلا أن تطلبه.
    """
    return _control_account(company, "customer_advance_account", CUSTOMER_ADVANCE_CODE)


def insurance_payable_account(company: Company) -> ChartOfAccount:
    """اشتراكات التأمينات المستحقة: الربط إن وُجد، وإلا الكود القياسي 2210.

    مسار واحد للحساب في الترحيل والتسوية والتقارير: ترحيل المرتب يقيّد
    الالتزام عليه، والسداد يقيس سقفه من حركته، وإقرار الجهة يقرأ رصيده.
    لو قيّد الترحيل على حساب مربوط وقرأت التسوية 2210 لظهر المستحق صفرًا.
    """
    return _control_account(company, "insurance_payable_account", INSURANCE_PAYABLE_CODE)


def insurance_payable_account_for_seeding(company: Company) -> ChartOfAccount:
    """تأمينات مستحقة لمسار التجهيز: الربط إن وُجد، وإلا 2210 يُنشأ إن غاب."""
    return _control_account_or_create(company, "insurance_payable_account", INSURANCE_PAYABLE_CODE)


def insurance_receivable_account(company: Company) -> ChartOfAccount:
    """ذمم شركات التأمين (مطالبات): الربط إن وُجد، وإلا الكود القياسي 1120.

    الفاتورة الطبية تقيّد حصة التأمين هنا، والتحصيل يقفلها، ورصيدها أساس
    مخصص المطالبات. لو قيّدت الفاتورة على حساب مربوط وقرأ التحصيل 1120
    لظهر المستحق صفرًا ورفض التحصيل.
    """
    return _control_account(company, "insurance_receivable_account", INSURANCE_RECEIVABLE_CODE)


def inventory_account(company: Company) -> ChartOfAccount:
    """حساب المخزون الافتراضي: الربط إن وُجد، وإلا الكود القياسي 1200.

    حل حساب الصنف يسبقه دائمًا (منتج > فئة)، فهو سقوط أخير لبند بلا صنف
    أو تحويل بلا بنود مسعّرة. ولو كان محفورًا لذهب بند كهذا إلى 1200 في
    شجرة لا تعرف 1200، أو إلى حساب آخر يحمل الكود نفسه بمعنى مختلف.
    """
    return _control_account(company, "inventory_account", INVENTORY_CODE)


def price_variance_account(company: Company) -> ChartOfAccount:
    """فروق سعر/تكلفة الشراء: الربط إن وُجد، وإلا الكود القياسي 5100.

    يُستخدم في فرق سعر الفاتورة عن تكلفة الاستلام، والفرق المعياري في
    طريقة STD، والضريبة غير القابلة للاسترداد التي لم تجد مخزونًا تُطبَّق
    عليه. كود محفور هنا يضع الفرق على حساب في شجرة لا تعرفه أو على حساب
    آخر يحمل الرقم نفسه بمعنى مختلف.
    """
    return _control_account(company, "price_variance_account", PRICE_VARIANCE_CODE)


def general_expense_account(company: Company) -> ChartOfAccount:
    """المصروفات العمومية والإدارية: الربط إن وُجد، وإلا الكود 6000."""
    return _control_account(company, "general_expense_account", GENERAL_EXPENSE_CODE)


def bank_fees_account(company: Company) -> ChartOfAccount:
    """المصروفات البنكية والعمولات: الربط إن وُجد، وإلا الكود 6010."""
    return _control_account(company, "bank_fees_account", BANK_FEES_CODE)


def default_revenue_account(company: Company) -> ChartOfAccount:
    """إيراد المبيعات الافتراضي: الربط إن وُجد، وإلا الكود 4000.

    سقوط أخير لصنف/خدمة بلا حساب إيراد — حساب الصنف أو فئته يسبقه دائمًا.
    """
    return _control_account(company, "default_revenue_account", DEFAULT_REVENUE_CODE)


def unrealized_fx_gain_account(company: Company) -> ChartOfAccount:
    """أرباح فروق العملة غير المحققة: الربط إن وُجد، وإلا الكود 4720."""
    return _control_account(company, "unrealized_fx_gain_account", UNREALIZED_FX_GAIN_CODE)


def unrealized_fx_loss_account(company: Company) -> ChartOfAccount:
    """خسائر فروق العملة غير المحققة: الربط إن وُجد، وإلا الكود 5720."""
    return _control_account(company, "unrealized_fx_loss_account", UNREALIZED_FX_LOSS_CODE)


def payroll_expense_account(company: Company) -> ChartOfAccount:
    """مصروف المرتبات: الربط إن وُجد، وإلا الكود القياسي 6200."""
    return _control_account(company, "payroll_expense_account", PAYROLL_EXPENSE_CODE)


def payroll_expense_account_for_seeding(company: Company) -> ChartOfAccount:
    """مصروف المرتبات لمسار التجهيز: الربط إن وُجد، وإلا 6200 يُنشأ إن غاب."""
    return _control_account_or_create(company, "payroll_expense_account", PAYROLL_EXPENSE_CODE)


def payroll_payable_account_for_seeding(company: Company) -> ChartOfAccount:
    """صافي المرتبات المستحقة لمسار التجهيز: الربط إن وُجد، وإلا 2200 يُنشأ."""
    return _control_account_or_create(company, "payroll_payable_account", PAYROLL_PAYABLE_CODE)


def payroll_tax_payable_account_for_seeding(company: Company) -> ChartOfAccount:
    """ضريبة كسب العمل لمسار التجهيز: الربط إن وُجد، وإلا 2110 يُنشأ."""
    return _control_account_or_create(company, "payroll_tax_payable_account", PAYROLL_TAX_PAYABLE_CODE)


def employee_loan_receivable_account_for_seeding(company: Company) -> ChartOfAccount:
    """سلف الموظفين لمسار التجهيز: الربط إن وُجد، وإلا 1150 يُنشأ."""
    return _control_account_or_create(company, "employee_loan_receivable_account", EMPLOYEE_LOAN_CODE)


def payroll_payable_account(company: Company) -> ChartOfAccount:
    """صافي المرتبات المستحقة للموظفين: الربط إن وُجد، وإلا 2200.

    الترحيل يقيّد الالتزام عليه، والسداد يقفل منه، وتسوية العهدة تحوّل
    الزيادة إليه — كلهم من نفس الحساب وإلا بقي الالتزام مقسومًا.
    """
    return _control_account(company, "payroll_payable_account", PAYROLL_PAYABLE_CODE)


def payroll_tax_payable_account(company: Company) -> ChartOfAccount:
    """ضريبة كسب العمل المستحقة: الربط إن وُجد، وإلا الكود القياسي 2110."""
    return _control_account(company, "payroll_tax_payable_account", PAYROLL_TAX_PAYABLE_CODE)


def employee_loan_receivable_account(company: Company) -> ChartOfAccount:
    """سلف الموظفين (أصل): الربط إن وُجد، وإلا الكود القياسي 1150."""
    return _control_account(company, "employee_loan_receivable_account", EMPLOYEE_LOAN_CODE)


def opening_equity_account(company: Company) -> ChartOfAccount:
    """الرصيد الافتتاحي (حقوق ملكية): الربط إن وُجد، وإلا الكود القياسي 3100.

    الطرف المقابل لكل رصيد افتتاحي لعميل أو مورّد أو خزينة. كود محفور
    هنا يجعل الافتتاحي يقع على حساب في شجرة لا تعرفه، أو على حساب آخر
    يحمل الرقم نفسه، فتظهر حقوق الملكية في غير موضعها.
    """
    return _control_account(company, "opening_equity_account", OPENING_EQUITY_CODE)


def cash_count_variance_account(company: Company) -> ChartOfAccount:
    """فروق جرد النقدية (عجز/زيادة): الربط إن وُجد، وإلا الكود 5790."""
    return _control_account(company, "cash_count_variance_account", CASH_COUNT_VARIANCE_CODE)


def stock_count_variance_account(company: Company) -> ChartOfAccount:
    """فروق جرد/تلف المخزون: الربط إن وُجد، وإلا الكود 5200."""
    return _control_account(company, "stock_count_variance_account", STOCK_COUNT_VARIANCE_CODE)


def stock_count_variance_account_for_seeding(company: Company) -> ChartOfAccount:
    """فروق جرد/تلف المخزون لمسارات الإنشاء والتجهيز: الربط إن وُجد، وإلا 5200 يُنشأ.

    اتلاف/فاقد مواد المقاولات كان يستدعي ``get_or_create_account(company, "5200")``
    مباشرة، فتذهب الخسارة على 5200 في شركة ربطت الفروق على كود آخر. المسار
    ينشئ الحساب عند الحاجة (زي سلوكه القديم) لكنه يحترم الربط أولًا.
    """
    return _control_account_or_create(company, "stock_count_variance_account", STOCK_COUNT_VARIANCE_CODE)


def project_cost_account(company: Company) -> ChartOfAccount:
    """تكاليف المشاريع: الربط إن وُجد، وإلا الكود القياسي 6300.

    مصروف مباشر على مشروع مقاولات؛ ودفعة مقاول باطن بلا شهادة تفتح به
    التكلفة، وعكسها يعكس الطرف نفسه.
    """
    return _control_account(company, "project_cost_account", PROJECT_COST_CODE)


def employee_custody_account(company: Company) -> ChartOfAccount:
    """عهد الموظفين: الربط إن وُجد، وإلا الكود 1160."""
    return _control_account(company, "employee_custody_account", EMPLOYEE_CUSTODY_CODE)


def driver_custody_account(company: Company) -> ChartOfAccount:
    """عهد السائقين: الربط إن وُجد، وإلا الكود 1170."""
    return _control_account(company, "driver_custody_account", DRIVER_CUSTODY_CODE)


def owner_advance_account(company: Company) -> ChartOfAccount:
    """دفعات ومطالبات أصحاب العربيات: الربط إن وُجد، وإلا الكود 1180."""
    return _control_account(company, "owner_advance_account", OWNER_ADVANCE_CODE)


def medical_revenue_account(company: Company) -> ChartOfAccount:
    """إيراد الخدمات الطبية: الربط إن وُجد، وإلا الكود القياسي 4310."""
    return _control_account(company, "medical_revenue_account", MEDICAL_REVENUE_CODE)


def expired_package_revenue_account(company: Company) -> ChartOfAccount:
    """إيراد الباقات المنتهية: الربط إن وُجد، وإلا 4315 من الدليل أو إنشاؤه.

    بند مستقل في قائمة الدخل، لا يُخلط بإيراد الخدمة العادي. وهذا الحساب
    **ليس** في دليل كل بلد: يُنشأ عند أول باقة تنتهي في شركة طبية، ولهذا
    يبقى الإنشاء مسموحًا له وحده (حساب معروف في ``_KNOWN_ACCOUNTS``) بدل
    رفض الاعتراف بمتبقي باقة على شركة دليلها لا يعرفه.
    """
    row = accounting_settings(company)
    account = getattr(row, "expired_package_revenue_account", None)
    if account is not None:
        if account.company_id != company.pk:
            raise ValueError("حساب «إيرادات باقات منتهية» مربوط بحساب يتبع شركة أخرى — صحّح الربط.")
        if not account.is_active:
            raise ValueError(f"حساب «إيرادات باقات منتهية» المربوط ({account.code}) غير نشط — فعّله أو اربط آخر.")
        return account
    return get_or_create_account(company, EXPIRED_PACKAGE_REVENUE_CODE)


def unclassified_receipt_account(company: Company) -> ChartOfAccount:
    """القبض غير المصنّف: الربط إن وُجد، وإلا الكود القياسي 2190.

    التزام حتى يُصنَّف القبض — لا أصل، وإلا ظهرت أصول سالبة.
    """
    return _control_account(company, "unclassified_receipt_account", UNCLASSIFIED_RECEIPT_CODE)


def petty_cash_account_code(company: Company) -> str:
    """كود صندوق النثريات للشركة — قراءة بلا إنشاء (للقراءة والتقارير)."""
    return linked_account_code(company, "petty_cash_account", PETTY_CASH_CODE)


def petty_cash_account(company: Company) -> ChartOfAccount:
    """صندوق النثريات (1020): الربط إن وُجد، وإلا الكود القياسي يُنشأ عند الحاجة.

    مسار الإنشاء/التجهيز يحتفظ بسلوكه القديم (إنشاء الحساب عند غيابه) حتى
    لا تتوقف أول عملية صندوق في شركة على دليل قديم، لكنه يحترم الربط أولًا.
    """
    return _control_account_or_create(company, "petty_cash_account", PETTY_CASH_CODE)


def deposits_in_transit_account(company: Company) -> ChartOfAccount:
    """إيداعات في الطريق (1990): الربط إن وُجد، وإلا الكود القياسي.

    الحارس في `post_journal` كان يقارن الكود المحفور "1990"، فشركة بدليل
    مخصص إمّا تُفلت من الحارس (الحساب بكود آخر) أو تُرفض على حساب آخر
    يحمل الرقم نفسه.
    """
    return _control_account(company, "deposits_in_transit_account", DEPOSITS_IN_TRANSIT_CODE)


def deposits_in_transit_code(company: Company) -> str:
    """كود «إيداعات في الطريق» للشركة — قراءة بلا إنشاء ولا رفض."""
    return linked_account_code(company, "deposits_in_transit_account", DEPOSITS_IN_TRANSIT_CODE)


def unclassified_receipt_account_for_seeding(company: Company) -> ChartOfAccount:
    """القبض غير المصنّف لمسار الترحيل: الربط إن وُجد، وإلا 2190 يُنشأ إن غاب.

    2190 ليس في دليل كل بلد، ومساره القديم كان يُنشئه عند أول قبض غير مصنّف
    (اختبار `test_receipt_creates_2190_on_a_company_chart_without_it` يحمي
    ذلك). قراءة الربط تبقى صارمة في `unclassified_receipt_account`.
    """
    return _control_account_or_create(company, "unclassified_receipt_account", UNCLASSIFIED_RECEIPT_CODE)


def inter_branch_clearing_account(company: Company) -> ChartOfAccount:
    """جارٍ بين الفروع: الربط إن وُجد، وإلا 1900 من الدليل أو إنشاؤه.

    الطرف المقابل لنقل المخزون/الأصل بين فرعين: على مستوى الشركة صفر،
    وعلى مستوى كل فرع ميزانيته متوازنة. وهذا الحساب **ليس** في دليل كل
    بلد (يُنشأ عند أول تحويل بين فرعين)، فيبقى الإنشاء مسموحًا له وحده
    بدل رفض تحويل مشروع على شركة دليلها لا يعرفه.
    """
    row = accounting_settings(company)
    account = getattr(row, "inter_branch_clearing_account", None)
    if account is not None:
        if account.company_id != company.pk:
            raise ValueError("حساب «جارٍ بين الفروع» مربوط بحساب يتبع شركة أخرى — صحّح الربط.")
        if not account.is_active:
            raise ValueError(f"حساب «جارٍ بين الفروع» المربوط ({account.code}) غير نشط — فعّله أو اربط آخر.")
        return account
    return get_or_create_account(company, INTER_BRANCH_CLEARING_CODE)


def work_in_progress_account(company: Company) -> ChartOfAccount:
    """أعمال تحت التنفيذ: الربط إن وُجد، وإلا الكود القياسي 1240."""
    return _control_account(company, "work_in_progress_account", WIP_CODE)


def delivered_not_invoiced_account(company: Company) -> ChartOfAccount:
    """بضاعة مسلّمة لم تُفوتر: الربط إن وُجد، وإلا الكود القياسي 1210."""
    return _control_account(company, "delivered_not_invoiced_account", DELIVERED_NOT_INVOICED_CODE)


def retention_receivable_account(company: Company) -> ChartOfAccount:
    """محجوز ضمان مستخلصات (مدين): الربط إن وُجد، وإلا الكود 1310."""
    return _control_account(company, "retention_receivable_account", RETENTION_RECEIVABLE_CODE)


def retention_payable_account(company: Company) -> ChartOfAccount:
    """محجوز ضمان مقاولي الباطن (التزام): الربط إن وُجد، وإلا الكود 2300."""
    return _control_account(company, "retention_payable_account", RETENTION_PAYABLE_CODE)


def wht_receivable_account(company: Company) -> ChartOfAccount:
    """ضريبة خصم منبع مدينة: الربط إن وُجد، وإلا الكود القياسي 1140"""
    return _control_account(company, "wht_receivable_account", WHT_RECEIVABLE_CODE)


def retained_earnings_account(company: Company) -> ChartOfAccount:
    """أرباح مرحلة: الربط إن وُجد، وإلا الكود القياسي 3200"""
    return _control_account(company, "retained_earnings_account", RETAINED_EARNINGS_CODE)


def services_revenue_account(company: Company) -> ChartOfAccount:
    """إيرادات الخدمات: الربط إن وُجد، وإلا الكود القياسي 4100"""
    return _control_account(company, "services_revenue_account", SERVICES_REVENUE_CODE)


def purchased_services_account(company: Company) -> ChartOfAccount:
    """خدمات مشتراة: الربط إن وُجد، وإلا الكود القياسي 5300"""
    return _control_account(company, "purchased_services_account", PURCHASED_SERVICES_CODE)


def zakat_payable_account(company: Company) -> ChartOfAccount:
    """زكاة مستحقة: الربط إن وُجد، وإلا الكود القياسي 2220 **يُنشأ إن غاب**.

    2220 ليس في دليل أي حزمة بلد (الحزم فيها 2200/2210/2110)، وهو في
    `DEFAULT_CHART` و`_KNOWN_ACCOUNTS`، ومساره القديم كان
    `get_or_create_account` — فالرفض هنا يوقف اعتماد إقرار الزكاة وسداده
    على كل شركة حزمة بلدها لا تحمله. الإنشاء هو نفس سلوك توأمه 6220.
    """
    return _control_account_or_create(company, "zakat_payable_account", ZAKAT_PAYABLE_CODE)


def tax_settlement_difference_account(company: Company) -> ChartOfAccount:
    """فروقات تسوية ضريبية: الربط إن وُجد، وإلا 5990 من الدليل أو إنشاؤه.

    يُستخدم للفرق اليدوي في إقرار الضريبة بدل أن يبقى بقيةً دائمة في 2100.
    وهذا الحساب ليس في دليل كل بلد (يُنشأ عند أول إقرار فيه فرق)، فيبقى
    الإنشاء مسموحًا له وحده بدل رفض الإقرار.
    """
    row = accounting_settings(company)
    account = getattr(row, "tax_settlement_difference_account", None)
    if account is not None:
        if account.company_id != company.pk:
            raise ValueError("حساب «فروقات تسوية ضريبية» مربوط بحساب يتبع شركة أخرى — صحّح الربط.")
        if not account.is_active:
            raise ValueError(f"حساب «فروقات تسوية ضريبية» المربوط ({account.code}) غير نشط — فعّله أو اربط آخر.")
        return account
    return get_or_create_account(company, TAX_SETTLEMENT_DIFFERENCE_CODE)


def contract_revenue_account(company: Company) -> ChartOfAccount:
    """إيرادات عقود المقاولات: الربط إن وُجد، وإلا الكود القياسي 4300."""
    return _control_account_or_create(company, "contract_revenue_account", CONTRACT_REVENUE_CODE)


def zakat_expense_account(company: Company) -> ChartOfAccount:
    """مصروف الزكاة: الربط إن وُجد، وإلا الكود القياسي 6220."""
    return _control_account_or_create(company, "zakat_expense_account", ZAKAT_EXPENSE_CODE)


def employer_insurance_expense_account(company: Company) -> ChartOfAccount:
    """حصة صاحب العمل في التأمينات: الربط إن وُجد، وإلا الكود القياسي 6210."""
    return _control_account_or_create(company, "employer_insurance_expense_account", EMPLOYER_INSURANCE_EXPENSE_CODE)


def employee_insurance_receivable_account(company: Company) -> ChartOfAccount:
    """مديونية تأمينات الموظف: الربط إن وُجد، وإلا الكود القياسي 1156."""
    return _control_account_or_create(
        company, "employee_insurance_receivable_account", EMPLOYEE_INSURANCE_RECEIVABLE_CODE
    )


def medicine_writeoff_account(company: Company) -> ChartOfAccount:
    """شطب أدوية مصروفة: الربط إن وُجد، وإلا الكود القياسي 5700."""
    return _control_account_or_create(company, "medicine_writeoff_account", MEDICINE_WRITEOFF_CODE)


def deferred_transport_cost_account(company: Company) -> ChartOfAccount:
    """تكلفة نقل مؤجلة: الربط إن وُجد، وإلا الكود القياسي 1220."""
    return _control_account_or_create(company, "deferred_transport_cost_account", DEFERRED_TRANSPORT_COST_CODE)


def bank_income_account(company: Company) -> ChartOfAccount:
    """إيرادات وفروق بنكية / إيراد آخر: الربط إن وُجد، وإلا الكود 4200."""
    return _control_account(company, "bank_income_account", BANK_INCOME_CODE)


def owner_insurance_account(company: Company) -> ChartOfAccount:
    """تأمين أصحاب العربيات المحتجَز: الربط إن وُجد، وإلا الكود 2320."""
    return _control_account(company, "owner_insurance_account", OWNER_INSURANCE_CODE)


def owner_savings_account(company: Company) -> ChartOfAccount:
    """ادخار أصحاب العربيات المحتجَز: الربط إن وُجد، وإلا الكود 2321."""
    return _control_account(company, "owner_savings_account", OWNER_SAVINGS_CODE)


def transport_cost_account(company: Company) -> ChartOfAccount:
    """حساب تكلفة النقل: الربط إن وُجد، وإلا الكود القياسي 6100."""
    return _control_account(company, "transport_cost_account", TRANSPORT_COST_CODE)


def export_cost_account(company: Company) -> ChartOfAccount:
    """حساب مصروفات التصدير: الربط إن وُجد، وإلا الكود القياسي 6110."""
    return _control_account(company, "export_cost_account", EXPORT_COST_CODE)


def control_account_codes(company: Company) -> tuple[str, str]:
    """(كود حساب العملاء، كود حساب الموردين) باستعلام واحد.

    للتقارير كثيرة الاستدعاء: استعلام واحد للربطين بدل استعلام لكل كود.
    الربط غير الصالح (حساب شركة أخرى) لا يُسقط تقريرًا — يرجع الكود
    القياسي، لأن التقارير قراءة فقط والترحيل هو من يجب أن يرفض.
    """
    from .models import AccountingSettings

    row = (
        AccountingSettings.objects.filter(company=company)
        .select_related("customer_control_account", "supplier_control_account")
        .first()
    )
    customer = CUSTOMER_CONTROL_CODE
    supplier = SUPPLIER_CONTROL_CODE
    if row is not None:
        if row.customer_control_account_id and row.customer_control_account.company_id == company.pk:
            customer = row.customer_control_account.code
        if row.supplier_control_account_id and row.supplier_control_account.company_id == company.pk:
            supplier = row.supplier_control_account.code
    return customer, supplier


def control_account_code(company: Company, partner_type: str) -> str:
    """كود حساب المراقبة لنوع طرف: customer أو supplier."""
    account = customer_control_account(company) if partner_type == "customer" else supplier_control_account(company)
    return account.code


def _lock_period_rows(company, dates):
    """قفل صفوف السنوات ثم الفترات المغطية للتواريخ (بترتيب pk).

    الترتيب سنة ← فترات ← (قيد) هو ترتيب الأقفال الواحد في المشروع:
    الترحيل والعكس والإقفال وإعادة الفتح كلها تلتزمه، فلا يدور قفلان
    في اتجاهين متعاكسين فينشأ جمود. تعيد (السنوات، الفترات) المقفلة.
    """
    dates = [date.fromisoformat(value) if isinstance(value, str) else value for value in dates]
    filters = Q()
    for value in dates:
        filters |= Q(start_date__lte=value, end_date__gte=value)
    fiscal_year_ids = (
        Period.objects.filter(fiscal_year__company=company).filter(filters).values_list("fiscal_year_id", flat=True)
    )
    fiscal_years = list(FiscalYear.objects.select_for_update().filter(pk__in=fiscal_year_ids).order_by("pk"))
    periods = list(
        Period.objects.select_for_update().filter(fiscal_year__company=company).filter(filters).order_by("pk")
    )
    return fiscal_years, periods


@transaction.atomic
def _check_period_open(company: Company, entry_date):
    """التأكد أن تاريخ القيد داخل فترة مفتوحة (إن وُجدت فترات أصلًا).

    N-02: إن غطّت التاريخ أكثر من فترة (تداخل قديم) فإقفال أيٍّ منها
    أو سنتها يمنع الترحيل — لا يكفي أن تكون أول فترة مفتوحة.
    N-03/N-07: تُقفل صفوف السنوات المنطبقة ثم فتراتها (بترتيب pk،
    نفس ترتيب إقفال السنة) داخل معاملة الترحيل، فيتسلسل الترحيل مع
    الإقفال: إما يسبقه فيدخل في أرصدة الإقفال، أو ينتظره فيرى
    الإقفال ويُرفض — لا قيد يتسلل أثناء الإقفال.
    """
    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    fiscal_years, periods = _lock_period_rows(company, [entry_date])
    if not periods:
        # لا توجد فترة تغطي التاريخ: إن كانت هناك فترات أصلًا فالتاريخ خارجها.
        if Period.objects.filter(fiscal_year__company=company).exists():
            raise ValueError("لا توجد فترة محاسبية مفتوحة تغطي هذا التاريخ.")
        return
    years_by_pk = {fy.pk: fy for fy in fiscal_years}
    for period in periods:
        fiscal_year = years_by_pk[period.fiscal_year_id]
        if period.is_closed or fiscal_year.is_closed:
            closed_what = (
                f"السنة المالية «{fiscal_year.name}» مقفلة"
                if fiscal_year.is_closed
                else f"الفترة «{period.name}» مقفلة"
            )
            raise ValueError(
                f"{closed_what} — لا يمكن الترحيل بتاريخ {entry_date}. "
                "أعد فتح الفترة من صفحة السنوات المالية (صلاحية الإدارة) "
                "إن كان الإقفال غير مقصود."
            )


def _assert_reconciliation_period_not_closed(company, entry_date, prepared):
    """لا ترحيل بتاريخ يسبق مطابقة بنكية مكتملة أو يقع داخل شهرها.

    المطابقة المكتملة لقطة مصدَّقة على الشهر (رصيد الكشف، المعلّق،
    الفرق) — وفي حساب بنكي هي لقطة على **كل** ما قبلها أيضًا: رصيد
    الدفتر آخر الشهر يجمع كل قيد تاريخه ≤ نهاية الشهر. فقيد مؤرخ في
    يناير يُرحَّل بعد إكمال مطابقة فبراير يغيّر لقطة فبراير المعتمدة
    (رصيدها الدفتري المحفوظ) ولا يظهر في مطابقة مارس (لا هو معلّق مرحّل
    من فبراير ولا حركة مارس)، فيصير غير مطابق وغير مرئي. لذلك يُرفض
    الترحيل قبل نهاية أي شهر مطابقة مكتملة على أحد حسابات القيد أو داخله.
    """
    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    account_ids = {line[0].pk for line in prepared if line and line[0] is not None}
    if not account_ids:
        return
    from reconciliation.models import BankReconciliation

    recon = (
        BankReconciliation.objects.filter(
            company=company,
            status=BankReconciliation.Status.COMPLETED,
            treasury_account__account_id__in=account_ids,
        )
        .filter(Q(year__gt=entry_date.year) | Q(year=entry_date.year, month__gte=entry_date.month))
        .select_related("treasury_account")
        .order_by("year", "month")
        .first()
    )
    if recon is None:
        return
    raise ValueError(
        f"مطابقة بنكية مكتملة لحساب «{recon.treasury_account.name}» عن "
        f"{recon.year}/{recon.month:02d} — لا يمكن الترحيل بتاريخ {entry_date} قبلها أو داخلها: "
        "القيد يغيّر رصيدها الدفتري المعتمد ولا يظهر في المطابقة التالية. "
        "أعد فتح المطابقة ثم أعد إكمالها بعد الترحيل."
    )


def period_open_for(company: Company, entry_date) -> bool:
    """قراءة فقط (بلا أقفال صفوف): هل يغطي التاريخَ فترة مفتوحة؟

    نفس قاعدة ``_check_period_open`` بالضبط، لكن بلا ``select_for_update``
    — لفحص مبكر في مسار سيُستهلك فيه مخزون قبل الترحيل، فيُرفض التاريخ
    قبل أي أثر بدل استهلاك يُرجَع كله بعد ذلك. لا يُغني عن التحقق
    النهائي: ``post_journal`` يقفل الصفوف ويتحقق بنفسه داخل المعاملة.
    """
    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    periods = list(
        Period.objects.filter(
            fiscal_year__company=company,
            start_date__lte=entry_date,
            end_date__gte=entry_date,
        ).select_related("fiscal_year")
    )
    if not periods:
        # لا فترة تغطي التاريخ: مفتوح فقط إن لم تكن للشركة فترات أصلًا.
        return not Period.objects.filter(fiscal_year__company=company).exists()
    return all(not period.is_closed and not period.fiscal_year.is_closed for period in periods)


def first_open_entry_date(company: Company, preferred):
    """أول يوم مفتوح من تاريخ مفضّل: قيد لا يُرحَّل في فترة مقفلة.

    عكس فاتورة مجمعة يعيد إثبات الإيراد غير المفوتر بتاريخ قيد العكس؛ لو
    كانت فترته أُقفلت بعد ذلك، يُؤرَّخ القيد بأول يوم مفتوح — لا يُترك
    الإيراد بلا إثبات ولا يُرحَّل في فترة مقفلة. القاعدة نفسها المستخدمة
    في ``period_open_for`` (تاريخ غير مغطّى بأي فترة والشركة عندها فترات
    = مقفول).
    """
    day = preferred
    if isinstance(day, str):
        day = date.fromisoformat(day)
    for _ in range(370):
        if period_open_for(company, day):
            return day
        day += timedelta(days=1)
    raise ValueError("لا توجد فترة محاسبية مفتوحة بعد تاريخ العكس — افتح الفترة ثم أعد إثبات الإيراد غير المفوتر.")


# حسابات الخزينة في الدليل: النقدية والبنك افتراضيًا، وأي حساب مربوط
# بحساب خزينة فعلي (TreasuryAccount) للشركة.
TREASURY_ACCOUNT_CODES = ("1000", "1010")


def ledger_treasury_root(account):
    """كود جذر شجرة النقدية/البنك الذي ينتمي إليه حساب الدليل.

    يعيد "1000" (نقدية) أو "1010" (بنك) أو "" لحساب خارج الشجرتين.
    الحساب الفرعي تحت البنك بنكٌ ولو كان كوده 1015: الانتماء بالأب لا
    بالكود، وهو ما كان يُسقط الحسابات الفرعية من قوائم الخزينة.
    """
    node = account
    seen = set()
    while node is not None and node.pk not in seen:
        seen.add(node.pk)
        if node.code in TREASURY_ACCOUNT_CODES:
            return node.code
        node = node.parent
    return ""


def cash_bank_account_ids(company):
    """معرّفات حسابات الدليل داخل شجرة النقدية/البنك: الجذر وكل فروعه.

    شجرة الحسابات صغيرة (عشرات الصفوف)، فالقراءة الواحدة والمرور على
    الآباء في الذاكرة أوضح من استعلام تكراري لكل مستوى.
    """
    return tree_account_ids(company, *TREASURY_ACCOUNT_CODES)


def tree_account_ids(company, *root_codes):
    """معرّفات حسابات شجرة جذورها `root_codes` — الجذور وكل فروعها.

    الانتماء بالأب لا بالكود: حساب فرعي تحت «البنك» أو «مصروفات
    مدفوعة مقدمًا» ينتمي للشجرة ولو كان كوده مختلفًا.
    """
    codes = {code for code in root_codes if code}
    if company is None or not codes:
        return []
    rows = list(ChartOfAccount.objects.filter(company=company).values("id", "code", "parent_id"))
    code_of = {row["id"]: row["code"] for row in rows}
    parent_of = {row["id"]: row["parent_id"] for row in rows}
    found = []
    for row in rows:
        node = row["id"]
        seen = set()
        while node is not None and node not in seen:
            seen.add(node)
            if code_of.get(node) in codes:
                found.append(row["id"])
                break
            node = parent_of.get(node)
    return found


def account_in_tree(account, root_code):
    """هل الحساب نفسه أو أحد آبائه هو جذر الشجرة `root_code`؟"""
    node = account
    seen = set()
    while node is not None and node.pk not in seen:
        seen.add(node.pk)
        if node.code == root_code:
            return True
        node = node.parent
    return False


def resolve_tree_account(company, root_code, chosen=None, *, label=""):
    """الحساب المختار داخل الشجرة، أو جذرها إن لم يُختَر.

    مسار الترحيل لا يعرف الكود الحرفي وحده: المستخدم ينشئ حسابًا فرعيًا
    (مقدمات إيجار، مستحقات كهرباء) داخل الشجرة، فالمستند يحمل حسابه
    ويُرحّل عليه؛ والسجل القديم بلا حساب يبقى على الجذر كما كان.
    """
    from django.core.exceptions import ValidationError

    if chosen is not None:
        if company is not None and chosen.company_id != company.pk:
            raise ValidationError(f"{label}حساب الدليل لا ينتمي إلى هذه الشركة.")
        if not account_in_tree(chosen, root_code):
            raise ValidationError(f"{label}حساب الدليل المختار ليس داخل شجرة الحساب {root_code}.")
        return chosen
    return get_or_create_account(company, root_code)


def _negative_treasury_warnings(company, entry_date, prepared):
    """حسابات خزينة سيُنزلها هذا القيد تحت الصفر.

    الرصيد محسوب كما في تاريخ القيد (as-of entry_date) من السطور
    الفعّالة (count both: مرحّلة + معكوسة يلغيها قيد العكس)، لا
    الرصيد الحالي: قيد بتاريخ قديم صرف قبل قبض لاحق كان سالبًا في
    وقته فعلًا فيستحق التحذير، وقيد مستقبلي لا يتأثر بقيود بعده.
    يُحذَّر فقط حين يُنقص القيد الرصيد وينتهي سالبًا؛ قيد يرفع رصيدًا
    سالبًا أصلًا (قبض) لا يُحذَّر. استعلام تجميع واحد على الحسابات
    المتأثرة فقط، وفهرس (account, entry) موجود أصلًا.
    """
    from django.db.models import Sum

    from treasury.models import TreasuryAccount

    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    deltas = {}
    accounts = {}
    for account, debit, credit, *_rest in prepared:
        deltas[account.pk] = deltas.get(account.pk, ZERO) + debit - credit
        accounts[account.pk] = account
    candidate_ids = [pk for pk, delta in deltas.items() if delta < 0]
    if not candidate_ids:
        return []
    # حسابات الخزينة المتأثرة: أكواد النقدية والبنك في الدليل، وأي
    # حساب مربوط بحساب خزينة فعلي. صفوف الخزينة تُقرأ مرة واحدة مقفولة،
    # ثم تُستخدم لتحديد الحسابات ولقراءة الأرصدة الافتتاحية معًا (كانت
    # تُقرأ باستعلامين: واحد للحسابات وآخر للافتتاحيات).
    treasury_rows = list(
        TreasuryAccount.objects.select_for_update().filter(company=company, account_id__in=candidate_ids).order_by("pk")
    )
    treasury_ids = {pk for pk in candidate_ids if accounts[pk].code in TREASURY_ACCOUNT_CODES}
    treasury_ids |= {row.account_id for row in treasury_rows}
    if not treasury_ids:
        return []
    # قفل صفوف حسابات الخزينة المتأثرة قبل حساب الرصيد، ويبقى
    # القفل حتى نهاية معاملة الترحيل (إنشاء القيد وسطوره): صرفان
    # متزامنان على الخزينة نفسها (700 + 700 على رصيد 1,000) كانا
    # يقرآن الرصيد نفسه بلا قفل فيمرّان معًا بلا تأكيد رصيد سالب
    # رغم أن مجموعهما 1,400. بالقفل يتسلسلان، والثاني يحسب
    # الرصيد بعد ترحيل الأول فيُطلب التأكيد. الترتيب بالمعرّف
    # يمنع جمود قيدين يمسّان حسابين بترتيب معكوس، وقفل حساب
    # الدليل نفسه يغطي نقدية/بنكًا بلا حساب خزينة مربوط.
    list(
        ChartOfAccount.objects.select_for_update()
        .filter(company=company, pk__in=treasury_ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    balances = {
        row["account_id"]: (row["debit"] or ZERO) - (row["credit"] or ZERO)
        for row in effective_journal_lines(company)
        .filter(account_id__in=treasury_ids, entry__entry_date__lte=entry_date)
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    }
    # الافتتاحي الجديد داخل القيود (treasury_opening)؛ القديم بلا
    # قيد يُضاف من الحقل مرة واحدة فقط.
    booked = set(
        JournalEntry.objects.filter(company=company, source_type="treasury_opening").values_list("source_id", flat=True)
    )
    for treasury_account in treasury_rows:
        if str(treasury_account.pk) not in booked:
            balances[treasury_account.account_id] = (
                balances.get(treasury_account.account_id, ZERO) + treasury_account.opening_balance
            )
    warnings = []
    for pk in sorted(treasury_ids, key=lambda p: accounts[p].code):
        current = balances.get(pk, ZERO)
        resulting = current + deltas[pk]
        if resulting < 0:
            warnings.append(
                {
                    "account_code": accounts[pk].code,
                    "account_name": accounts[pk].name_ar,
                    "current_balance": current,
                    "resulting_balance": resulting,
                    "entry_date": entry_date,
                }
            )
    return warnings


def _lock_period_month(company, entry_date):
    """قفل استشاري معاملةً على (الشركة، الشهر) — مفتاح واحد في كل المسار."""
    from django.db import connection

    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [company.pk, entry_date.year * 100 + entry_date.month])


def _budget_overrun_warnings(company, entry_date, prepared, fiscal_years=None, entry_branch=None):
    """حسابات مصروف سيتجاوز بها هذا القيد سطر موازنة شهره المعتمد.

    الفعلي يُقاس على **الشهر كله** (من أوله إلى آخره) لا من أوله حتى تاريخ
    القيد: قيد مؤرَّخ رجعيًا في شهر له قيود لاحقة كان يقرأ فعليًا حتى تاريخه
    وحده فيمرّ بلا تحذير، ثم يصبح مجموع الشهر فوق الموازنة بلا أي تحذير
    (بند ١٦١). سطر الموازنة شهري، فسقفه يقابله مجموع الشهر لا جزء منه.

    حساب أب له سطر موازنة يحكم على **مجموع شجرته**: الصرف على الأبناء
    والأحفاد يدخل تحت سقفه (بند ١٦٣)، وإلا كان سطر الأب بلا معنى لأن
    القيود تُرحَّل على الحسابات الفرعية. حساب فرعي له سطره الخاص يبقى
    محكومًا بسطره أيضًا (الأخص أولًا) — الفحصان مستقلان.

    الأنواع المشمولة (بند ١٦٦): **المصروف والأصول** تلقائيًا. المصروف
    سقفه حركة الشهر، والأصل سقفه **الرصيد الختامي** (موازنة رأس المال
    هدف رصيد لا حركة: شراء ٨٠٬٠٠٠ مقابل سقف ٥٠٬٠٠٠ ليس تجاوزًا لو
    الرصيد تحت السقف). الإيراد والالتزام وحقوق الملكية خارج الحارس
    افتراضيًا، وتُفعَّل اختيارًا بسطر `guard_mode=on` (م-9): الإيراد
    حركة كالمصروف، والالتزام/الحقوق رصيد ختامي كالأصل، وكلها باتجاهها
    الطبيعي. وأساس الرقابة شهري أو تراكمي أو سنوي بسطر الموازنة (م-7).

    حساب بلا سطر موازنة لشهره لا تحذير عليه، وقيد يُنقص الرصيد
    (عكس/تسوية/استبعاد) لا تحذير عليه.
    """
    from django.db.models import Exists, OuterRef, Sum

    from budgets.models import BudgetLine
    from budgets.services import governing_budget_lines

    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    # نطاق سطر الموازنة (بند ١٥٣): فراغ = مستوى الشركة، وفرع/مركز = نطاقه.
    # لذلك تُجمع حركات القيد على أربعة مفاتيح: الحساب، (الحساب، الفرع)،
    # (الحساب، المركز)، (الحساب، الفرع، المركز) — كل مفتاح يُبنى فقط لو
    # احتاجه سطر موازنة فعلي.
    entry_branch_id = getattr(entry_branch, "pk", entry_branch)
    deltas = {}
    deltas_by_branch = {}
    deltas_by_center = {}
    deltas_by_scope = {}
    for prepared_line in prepared:
        account, debit, credit = prepared_line[0], prepared_line[1], prepared_line[2]
        # كل الطبيعات تُجمع باتجاهها الطبيعي؛ أيّها يُحرس يقرره سطر
        # الموازنة (`guard_mode`، م-9) لا نوع الحساب وحده.
        amount = debit - credit if account.kind in ("expense", "asset") else credit - debit
        line_branch = prepared_line[7] if len(prepared_line) > 7 else None
        line_center = prepared_line[4] if len(prepared_line) > 4 else None
        scope_branch_id = getattr(line_branch, "pk", line_branch) or entry_branch_id
        scope_center_id = getattr(line_center, "pk", line_center)
        deltas[account.pk] = deltas.get(account.pk, ZERO) + amount
        if scope_branch_id is not None:
            key = (account.pk, scope_branch_id)
            deltas_by_branch[key] = deltas_by_branch.get(key, ZERO) + amount
        if scope_center_id is not None:
            key = (account.pk, scope_center_id)
            deltas_by_center[key] = deltas_by_center.get(key, ZERO) + amount
        if scope_branch_id is not None and scope_center_id is not None:
            key = (account.pk, scope_branch_id, scope_center_id)
            deltas_by_scope[key] = deltas_by_scope.get(key, ZERO) + amount
    # لا يُستبعد حساب صافي حركته في القيد سالب: تسوية دائنة على حساب فرعي
    # تحت أب له موازنة تُخفّض صافي الشجرة، واستبعادها قبل الجمع كان يحسب
    # الشجرة بالحركات الموجبة وحدها فيصدر تحذير تجاوز أكبر من الحقيقي
    # (١٠٠ مصروف − ٨٠ تسوية = ٢٠، لا ١٠٠). الاستبعاد الصحيح بعد الجمع:
    # شجرة صافي حركتها ≤ صفر لا تحذير عليها (`delta <= 0` أدناه).
    if not deltas:
        return []
    if fiscal_years is None:
        fiscal_year = (
            FiscalYear.objects.filter(company=company, start_date__lte=entry_date, end_date__gte=entry_date)
            .order_by("start_date")
            .first()
        )
    else:
        # نفس اختيار الاستعلام أعلاه (الأقدم بدايةً بين السنوات المغطية)
        # لكن من قائمة قُرئت مرة واحدة في الترحيل الواحد.
        fiscal_year = next((fy for fy in fiscal_years if fy.start_date <= entry_date <= fy.end_date), None)
    if fiscal_year is None:
        return []
    month = (entry_date.year - fiscal_year.start_date.year) * 12 + entry_date.month - fiscal_year.start_date.month + 1
    if not 1 <= month <= 12:
        return []
    # سطور الموازنة كلها — لا سطور حسابات القيد وحدها: سطر على حساب أب
    # يحكم على أبنائه، والقيد يُرحَّل على ابن لا على الأب.
    # `has_children` يُحسب مع نفس الاستعلام: أكثر الحسابات بلا أبناء، فقراءة
    # شجرة الحسابات كلها (استعلام إضافي في كل ترحيل) لا تُدفع إلا حين يوجد
    # سطر على حساب أب فعلًا.
    # السطور الحاكمة (م-1): آخر نسخة معتمدة إن اعتُمدت الموازنة، وإلا
    # المسودة — رفع سطر مسودة أثناء مراجعة لا يرفع السقف الحاكم.
    budget_lines = list(
        # السطور الحاكمة (م-1) مع سطور الأساس السنوي من أي شهر (م-7):
        # سقف السنة يحرس شهرًا بلا سطر شهري.
        governing_budget_lines(company, fiscal_year, months=[month], include_annual=True)
        .select_related("account")
        .annotate(has_children=Exists(ChartOfAccount.objects.filter(parent=OuterRef("account"))))
    )
    # الحارس بسطر الموازنة (م-9): تلقائي مصروف/أصول، ومفعَّل يمدّه
    # للإيراد/الالتزام/الحقوق، وموقوف يوقف السطر.
    budget_lines = [line for line in budget_lines if line.guard_enabled]
    if not budget_lines:
        return []
    # أساس الرقابة (م-7): سطر الشهر الحالي يقرر الأساس، وبلا سطر شهر
    # يحرس السطر السنوي وحده. التراكمي/السنوي يحتاج سطور الشهور الأخرى
    # لنفس الحساب والنطاق — تُقرأ مرة واحدة لتلك المجموعات فقط.
    groups = {}
    for line in budget_lines:
        groups.setdefault((line.account_id, line.branch_id, line.cost_center_id), []).append(line)
    needs_history = any(
        (line.month == month and line.control_basis != BudgetLine.ControlBasis.MONTHLY)
        or line.control_basis == BudgetLine.ControlBasis.ANNUAL
        for line in budget_lines
    )
    history = {}
    if needs_history:
        # التاريخ من السطور الحاكمة (م-1): سقف التراكمي/السنوي من النسخة
        # المعتمدة إن وُجدت، لا من مسودة مراجعة مفتوحة.
        for line in governing_budget_lines(company, fiscal_year).select_related("account"):
            key = (line.account_id, line.branch_id, line.cost_center_id)
            if key in groups:
                history.setdefault(key, []).append(line)
    guard_lines = []  # (سطر ممثل، سقف، أساس)
    for key, lines in groups.items():
        current = next((line for line in lines if line.month == month), None)
        annual = [line for line in lines if line.control_basis == BudgetLine.ControlBasis.ANNUAL]
        if current is not None:
            representative, basis = current, current.control_basis
        elif annual:
            representative, basis = max(annual, key=lambda line: line.month), BudgetLine.ControlBasis.ANNUAL
        else:
            continue
        all_lines = sorted(history.get(key, lines), key=lambda line: line.month)
        movement = representative.account.kind in ("expense", "revenue")
        if basis == BudgetLine.ControlBasis.MONTHLY:
            cap = representative.amount
        elif basis == BudgetLine.ControlBasis.CUMULATIVE:
            cap = (
                sum((line.amount for line in all_lines if line.month <= month), ZERO)
                if movement
                else representative.amount
            )
        else:  # سنوي: حركة = مجموع السنة، رصيد = هدف آخر شهر
            cap = sum((line.amount for line in all_lines), ZERO) if movement else all_lines[-1].amount
        guard_lines.append((representative, cap, basis))
    if not guard_lines:
        return []
    budget_lines = [line for line, _cap, _basis in guard_lines]
    subtrees = {}
    if any(line.has_children for line in budget_lines):
        children = {}
        for account_id, parent_id in ChartOfAccount.objects.filter(company=company).values_list("id", "parent"):
            if parent_id is not None:
                children.setdefault(parent_id, []).append(account_id)
        for line in budget_lines:
            if not line.has_children:
                subtrees[line.account_id] = {line.account_id}
                continue
            found = {line.account_id}
            stack = list(children.get(line.account_id, ()))
            while stack:
                node = stack.pop()
                if node in found:
                    continue
                found.add(node)
                stack.extend(children.get(node, ()))
            subtrees[line.account_id] = found
    else:
        for line in budget_lines:
            subtrees[line.account_id] = {line.account_id}
    subtree_ids = set()
    for ids in subtrees.values():
        subtree_ids |= ids
    month_index = (fiscal_year.start_date.month - 1) + (month - 1)
    month_start = date(fiscal_year.start_date.year + month_index // 12, month_index % 12 + 1, 1)
    # م-12: الشهر الأول مقصوص عند بداية السنة المالية (15 يوليو لا 1 يوليو).
    if month_start < fiscal_year.start_date:
        month_start = fiscal_year.start_date
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    month_end = date(month_start.year, month_start.month, last_day)
    if month_end > fiscal_year.end_date:
        month_end = fiscal_year.end_date
    # أساسان مختلفان: حركة لفترة الرقابة (مصروف/إيراد)، ورصيد ختامي
    # لحسابات الميزانية. كل أساس يُقرأ باستعلام واحد لحسابات نوعه فقط.
    movement_ids = set()
    balance_ids = set()
    for line in budget_lines:
        if line.account.kind in ("expense", "revenue"):
            movement_ids |= subtrees[line.account_id]
        else:
            balance_ids |= subtrees[line.account_id]
    windows = {
        BudgetLine.ControlBasis.MONTHLY: (month_start, month_end),
        BudgetLine.ControlBasis.CUMULATIVE: (fiscal_year.start_date, month_end),
        BudgetLine.ControlBasis.ANNUAL: (fiscal_year.start_date, fiscal_year.end_date),
    }
    needed_bases = {basis for line, _cap, basis in guard_lines if line.account.kind in ("expense", "revenue")}

    def _natural(row):
        net = (row["debit"] or ZERO) - (row["credit"] or ZERO)
        return net if row["account__kind"] in ("expense", "asset") else -net

    def _movement_map(base, basis):
        if not movement_ids:
            return {}
        window_start, window_end = windows[basis]
        # ن-2: الافتتاحي رصيد بداية لا حركة أداء — إدخاله كان يحذّر
        # بتجاوز وهمي (افتتاحي 12,000 + صرف 1,000 على موازنة 10,000)
        # بينما التقرير يعرض فعلي 1,000 ضمن المخطط.
        return {
            row["account_id"]: _natural(row)
            for row in base.filter(
                account_id__in=list(movement_ids),
                entry__entry_date__gte=window_start,
                entry__entry_date__lte=window_end,
            )
            # ن-2: الافتتاحي ليس حركة مصروف — إدخاله تجاوز وهمي يناقض التقرير.
            .exclude(entry__source_type__in=("closing", "opening"))
            .values("account_id", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        }

    def _balance_map(base):
        if not balance_ids:
            return {}
        # الرصيد الختامي = كل الحركة حتى آخر الشهر (الافتتاحي جزء من
        # الرصيد، بخلاف حساب الأداء) — نفس أساس التقرير.
        return {
            row["account_id"]: _natural(row)
            for row in base.filter(account_id__in=list(balance_ids), entry__entry_date__lte=month_end)
            .values("account_id", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        }

    actuals_by_basis = {basis: _movement_map(effective_journal_lines(company), basis) for basis in needed_bases}
    balances = _balance_map(effective_journal_lines(company))
    # قراءات نطاقية عند الطلب فقط: كل نطاق (فرع/مركز) يُقرأ مرة واحدة
    # ويُخزَّن — ترحيل بلا سطور نطاقية لا يدفع أي استعلام إضافي.
    scoped_cache = {}

    def _scoped_maps(branch_id, center_id):
        key = (branch_id, center_id)
        if key in scoped_cache:
            return scoped_cache[key]
        base = effective_journal_lines(company)
        if branch_id is not None:
            base = base.filter(branch_line_q(Branch.objects.get(pk=branch_id)))
        if center_id is not None:
            base = base.filter(cost_center_id=center_id)
        scoped_cache[key] = (
            {basis: _movement_map(base, basis) for basis in needed_bases},
            _balance_map(base),
        )
        return scoped_cache[key]

    warnings = []
    for line, cap, basis in sorted(guard_lines, key=lambda item: item[0].account.code):
        ids = subtrees[line.account_id]
        line_branch_id = line.branch_id
        line_center_id = line.cost_center_id
        if line_branch_id is None and line_center_id is None:
            delta = sum((deltas.get(pk, ZERO) for pk in ids), ZERO)
        elif line_center_id is None:
            delta = sum((deltas_by_branch.get((pk, line_branch_id), ZERO) for pk in ids), ZERO)
        elif line_branch_id is None:
            delta = sum((deltas_by_center.get((pk, line_center_id), ZERO) for pk in ids), ZERO)
        else:
            delta = sum((deltas_by_scope.get((pk, line_branch_id, line_center_id), ZERO) for pk in ids), ZERO)
        budget_amount = _to_cents(cap or ZERO)
        # موازنة سالبة عكسية (م-13): التجاوز أكثر سلبية من المخطط،
        # وحركة القيد في ذلك الاتجاه وحدها تحذّر.
        if budget_amount < 0:
            if delta >= 0:
                continue
        elif delta <= 0:
            continue
        if line_branch_id is None and line_center_id is None:
            scope_actuals, scope_balances = actuals_by_basis, balances
        else:
            scope_actuals, scope_balances = _scoped_maps(line_branch_id, line_center_id)
        if line.account.kind in ("expense", "revenue"):
            before = sum((scope_actuals.get(basis, {}).get(pk, ZERO) for pk in ids), ZERO)
            basis_ar = {
                BudgetLine.ControlBasis.MONTHLY: "حركة الشهر",
                BudgetLine.ControlBasis.CUMULATIVE: "الحركة التراكمية من أول السنة",
                BudgetLine.ControlBasis.ANNUAL: "حركة السنة",
            }[basis]
        else:
            before = sum((scope_balances.get(pk, ZERO) for pk in ids), ZERO)
            basis_ar = "الرصيد الختامي"
        after = before + delta
        if budget_amount < 0:
            if after >= budget_amount:
                continue
        elif after <= budget_amount:
            continue
        warning = {
            "account_code": line.account.code,
            "account_name": line.account.name_ar,
            "month": month,
            "budget_amount": budget_amount,
            "actual_before": _to_cents(before),
            "actual_after": _to_cents(after),
            "overrun_amount": _to_cents(abs(after - budget_amount)),
            "control_basis": basis,
            "basis_ar": basis_ar,
            "scope": (
                "company"
                if line_branch_id is None and line_center_id is None
                else (
                    "branch"
                    if line_center_id is None
                    else ("cost_center" if line_branch_id is None else "branch_cost_center")
                )
            ),
            "entry_date": entry_date,
        }
        if len(ids) > 1:
            # سطر على حساب أب: الرقم مجموع شجرته لا حركة الحساب وحده.
            warning["includes_children"] = True
        warnings.append(warning)
    return warnings


def _notify_budget_overrun(company, entry, warnings, created_by):
    """إشعار بريد لمديري الشركة (المدير المالي) بتجاوز مؤكَّد."""
    from core.models import User

    recipients = list(
        User.objects.filter(company=company, role=User.Role.ADMIN, is_active=True)
        .exclude(email="")
        .values_list("email", flat=True)
    )
    if not recipients:
        return
    details = "؛ ".join(
        f"{w['account_name']} ({w['account_code']}): موازنة {w['budget_amount']}، "
        f"فعلي بعد الترحيل {w['actual_after']}، تجاوز {w['overrun_amount']}"
        for w in warnings
    )
    who = getattr(created_by, "username", "") or "—"

    def _send():
        from notifications.services import send_notification_email

        for email in recipients:
            send_notification_email(
                company=company,
                to=email,
                subject=f"تجاوز موازنة مؤكَّد — قيد {entry.number}",
                body=f"رحّل {who} قيدًا يتجاوز الموازنة المعتمدة: {details}.",
                event="budget_overrun_confirmed",
                related_type="journal_entry",
                related_id=entry.pk,
            )

    transaction.on_commit(_send)


@transaction.atomic
def post_draft_journal(
    entry,
    *,
    created_by=None,
    confirm_negative_treasury=None,
    confirm_budget_overrun=None,
) -> JournalEntry:
    """ترحيل قيد يدوي مسودة: بوابة الاعتماد ثم الترقيم ثم نفس بوابات الترحيل.

    القيد اليدوي كان يتعمل مرحّلًا في خطوة واحدة، فماكانش ممكن إنه يبقى
    مسودة تُعتمد (M-035). دلوقتي القيد اللي مدين مصروفاته فوق حد الشركة
    يُتحفظ مسودة، ويُرقَّم ويُرحَّل من هنا بعد اعتماد معتمد من غير منشئه.
    """
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_manual_journal_approval

    locked = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if locked.status != JournalEntry.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل قيد ليس مسودة.")
    prepared = [
        (
            line.account,
            line.debit or Decimal("0"),
            line.credit or Decimal("0"),
            line.description or "",
            line.cost_center,
            line.debit_fc or Decimal("0"),
            line.credit_fc or Decimal("0"),
            line.branch,
        )
        for line in locked.lines.select_related("account", "cost_center", "branch")
    ]
    if not prepared:
        raise ValueError("القيد بلا سطور.")
    # البوابة أولًا: لا ترقيم ولا أثر قبل اعتماد معتمد من غير المنشئ.
    assert_manual_journal_approval(
        locked,
        doc_type=FinancialApprovalRequest.DocType.MANUAL_JOURNAL,
        created_by_id=locked.created_by_id or getattr(created_by, "pk", None),
    )
    # الفترة قد تُقفل بين إنشاء المسودة وترحيلها: الفحص وقت الترحيل لا وقت الإنشاء.
    _check_period_open(locked.company, locked.entry_date)
    # اتساق العملة الأجنبية: سعر الصرف على القيد هو أساس كل سطوره، فأي
    # تغيير له بعد الإنشاء يُكتشف هنا قبل الترقيم (M-035).
    rate = locked.exchange_rate or Decimal("1")
    for line in locked.lines.all():
        for base, foreign in ((line.debit, line.debit_fc), (line.credit, line.credit_fc)):
            # سماحية متناسبة مع المبلغ: سعر الصرف مخزّن بـ6 منازل، فأقصى خطأ
            # من تقريب السعر نفسه = المبلغ الأجنبي × 0.0000005. سماحية 2 قرش
            # ثابتة كانت ترفض قيدًا سليمًا بمبلغ أجنبي كبير (M-035).
            tolerance = max(Decimal("0.02"), abs(Decimal(foreign or 0)) * Decimal("0.000001"))
            if foreign and abs(Decimal(base or 0) - _to_cents(Decimal(foreign) * rate)) > tolerance:
                raise ValueError("سعر صرف القيد لا يطابق سطوره — لا يُرحَّل قيد عُدّل سعر صرفه بعد إنشائه. أنشئ قيدًا جديدًا.")
    _assert_reconciliation_period_not_closed(locked.company, locked.entry_date, prepared)
    negative_warnings = _negative_treasury_warnings(locked.company, locked.entry_date, prepared)
    # تأكيد صريح فقط: النص "false" ليس تأكيدًا (L-027) — bool("false") = True
    # كانت تفتح البوابة من أي مسار يمرّر القيمة الخام من الطلب.
    negative_flag = coerce_confirm_flag(confirm_negative_treasury)
    confirmed = negative_treasury_confirmed() if negative_flag is None else negative_flag
    if negative_warnings and not confirmed:
        raise NegativeTreasuryConfirmationRequired(negative_warnings)
    _lock_period_month(locked.company, locked.entry_date)
    budget_warnings = _budget_overrun_warnings(locked.company, locked.entry_date, prepared, entry_branch=locked.branch)
    budget_flag = coerce_confirm_flag(confirm_budget_overrun)
    budget_confirmed = budget_overrun_confirmed() if budget_flag is None else budget_flag
    if budget_warnings and budget_confirmed and budget_flag is None:
        # التأكيد جاء من الطلب نفسه (ترويسة/جسم): صلاحية مستقلة عن الترحيل.
        if not _budget_confirm_authorized(locked.company, created_by):
            raise BudgetOverrunConfirmationForbidden(budget_warnings)
    if budget_warnings and not budget_confirmed:
        raise BudgetOverrunConfirmationRequired(budget_warnings)
    locked.number = next_number(locked.company, "journal_counter", "JE")
    locked.status = JournalEntry.Status.POSTED
    locked.save(update_fields=["number", "status"])
    # أرصدة الفترة تُحسب من القيود المرحّلة: قيد يتحول من مسودة إلى مرحّل
    # يجب أن يدخل AccountPeriodBalance وإلا غاب عن ميزان المراجعة.
    recompute_balances_for_entry(locked)
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="journal_entry",
        object_id=locked.pk,
        label=locked.number,
        details={"description": locked.description, "from_draft": True},
    )
    return locked


def _resolve_line_partner(value, model, by_pk, company, label, missing_message):
    """طرف سطر القيد: كائن أو معرّف أو None — ومن شركة القيد نفسها.

    الطرف وصف للسطر لا حساب: لا يدخل في التوازن ولا في أي قاعدة ترحيل،
    لكن سطرًا يشير إلى عميل شركة أخرى يخلط كشوف الشركاء، فيُرفض كما
    تُرفض الحسابات والفروع من شركة أخرى.
    """
    if value is None:
        return None
    if isinstance(value, model):
        if value.company_id != company.pk:
            raise ValueError(f"{label} لا ينتمي إلى هذه الشركة.")
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        partner = by_pk.get(value)
        if partner is None:
            raise ValueError(missing_message)
        return partner
    try:
        return model.objects.get(pk=value, company=company)
    except (model.DoesNotExist, ValueError, TypeError):
        raise ValueError(missing_message) from None


@transaction.atomic
def post_journal(
    *,
    company,
    entry_date,
    description,
    lines,
    source_type="",
    source_id="",
    created_by=None,
    currency=None,
    exchange_rate=None,
    confirm_negative_treasury=None,
    check_negative_treasury=True,
    confirm_budget_overrun=None,
    check_budget_overrun=True,
    check_filed_vat_period=True,
    check_cost_center=True,
    branch=None,
    reversal_of=None,
    allow_inactive=False,
    allow_parent_account=False,
    as_draft=False,
) -> JournalEntry:
    """ترحيل قيد متوازن. lines: قائمة dicts فيها account (كائن أو كود) وdebit وcredit

    الأداء (مقيس، اختبار حمل ١٢/٢٠٢٦): قيد سطرين = ٣١ استعلامًا و~٢١ms
    (٤٨ قيدًا/ثانية على نواة واحدة). الرقم مقبول لشركة واحدة، وتقليله
    **قرار متعمد بالتأجيل** لأنه يمسّ مسارًا ماليًا حرجًا (كاش الحسابات،
    أرصدة الفترات، الأقفال) مقابل مكسب محدود.
    وcost_center اختياري (كائن أو معرّف أو غائب).

    مركز التكلفة (check_cost_center=True) بُعد تحليلي على سطور المصروفات
    فقط: يُرفض على حساب ليس من حسابات المصروفات التحليلية (6xxx) لأن
    التقرير التحليلي لا يقرأ غيره، فيُقبل السطر بصمت ثم لا يظهر أبدًا.
    ويُرفض مركز معطّل على قيد جديد — التعطيل يوقف الإسناد الجديد ولا
    يمسّ التاريخ. القيد العكسي يمرّر check_cost_center=False: العكس
    ينسخ مركز السطر الأصلي كما هو (وإن كان الحساب أو المركز قد تغيّر
    بعد ترحيله) حتى يبقى كل قيد قديم قابلًا للعكس ويلغي أثره في المركز
    نفسه.

    العملات الأجنبية: currency كائن/كود (افتراضيًا عملة الشركة) وexchange_rate
    سعر الصرف (وحدات العملة الأساسية لكل وحدة من عملة القيد). سطور القيد
    تحمل debit/credit بالعملة الأساسية، واختياريًا debit_fc/credit_fc
    بالعملة الأصلية:
    - سطر بمبالغ أجنبية فقط: يُحسب الأساسي = الأجنبي × السعر (HALF_UP).
    - سطر بمبالغ أساسية فقط: يُشتق الأجنبي = الأساسي ÷ السعر (HALF_UP).
    - سطر بالمبالغين معًا: تُستخدم كما هي بعد التحقق من اتساقهما (± قرشين).
    قيد بعملة أجنبية بلا سعر صرف في تاريخه مرفوض — لا يُستخدم سعر خاطئ
    بصمت أبدًا. فرق تقريب التحويل (حتى 5 قروش) يُمتص في أكبر سطر.

    يتحقق من: التوازن بالمليم (Decimal)، وأن مجموع المدين > صفر، وأن الفترة مفتوحة،
    وأن التاريخ ليس داخل فترة إقرار قيمة مضافة مقدَّم (إلا المصادر النظامية
    في FILED_PERIOD_EXEMPT_SOURCES أو check_filed_vat_period=False داخليًا).

    رصيد خزينة سالب: إن كان القيد سيُنزل حساب نقدية/بنك (1000/1010
    أو مربوطًا بحساب خزينة) تحت الصفر كما في تاريخ القيد، يتوقف
    الترحيل بـ NegativeTreasuryConfirmationRequired ما لم يصل تأكيد
    صريح (confirm_negative_treasury أو ترويسة الطلب عبر الوسيط).
    ليس منعًا: كشف البنك والقيد بتاريخ قديم قد يكونان صحيحين، لكن
    لا يمرّان بصمت، ويُسجَّل المؤكِّد في سجل التدقيق.
    check_negative_treasury=False للمسارات النظامية الداخلية فقط.
    """
    if not lines:
        raise ValueError("القيد يحتاج سطرًا واحدًا على الأقل.")
    if check_filed_vat_period and source_type not in FILED_PERIOD_EXEMPT_SOURCES:
        # استيراد كسول: tax.services يستورد post_journal من هنا.
        from tax.services import assert_period_not_filed

        assert_period_not_filed(company, entry_date)
    _check_period_open(company, entry_date)
    # السنوات المالية تُقرأ مرة واحدة وتُمرَّر لما يحتاجها: فحص الموازنة
    # وإعادة حساب الأرصدة الشهرية كانا يقرآنها لكل شهر يمر عليه الترحيل.
    fiscal_years = list(company.fiscal_years.all())
    # الفرع صاحب القيد (اختياري): كائن أو معرّف، ويجب أن ينتمي
    # إلى الشركة نفسها — به تُصفّى ميزان المراجعة والتقارير عند
    # اختيار فرع واحد، فيتفق مؤشر الداش بورد مع ميزان الفرع.
    if branch is not None and not isinstance(branch, Branch):
        from core.models import Branch as _Branch

        try:
            branch = _Branch.objects.get(pk=branch, company=company)
        except _Branch.DoesNotExist:
            raise ValueError("الفرع غير موجود في هذه الشركة.") from None
    elif isinstance(branch, Branch) and branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")

    # --- العملة والسعر ---
    if currency is None:
        currency = company.currency
    elif isinstance(currency, str):
        try:
            currency = Currency.objects.get(code=currency)
        except Currency.DoesNotExist as exc:
            raise ValueError(f"العملة {currency} غير موجودة.") from exc
    is_base = currency.pk == company.currency_id
    if is_base:
        rate = Decimal("1")
    else:
        if exchange_rate is not None:
            # السعر يُقرَّب لخانات العمود (6) قبل أي حساب: سعر بأكثر من
            # 6 منازل كان يُحسب بالكامل ويُحفظ مقرَّبًا، فترفض إعادة
            # فحص الاتساق عند العكس ويصير القيد غير قابل للعكس.
            rate = Decimal(str(exchange_rate)).quantize(RATE_PLACES, rounding=ROUND_HALF_UP)
        else:
            # استيراد كسول: currency يعتمد على accounting في إعادة التقييم.
            from currency.services import get_rate_for_date

            rate = get_rate_for_date(company, currency, entry_date)
            if rate is None:
                raise ValueError(
                    f"لا يوجد سعر صرف لـ {currency.code} في {entry_date} — "
                    "أدخل سعر الصرف أولًا، فالقيد بعملة أجنبية بلا سعر مرفوض."
                )
        if rate <= 0:
            raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")

    # قراءة واحدة لكل ما يحتاجه القيد: الحسابات بالكود، ومراكز التكلفة
    # والفروع الممرَّرة كمعرّفات. القيد قد يحمل عشرات السطور، وقراءة
    # حساب لكل سطر تجعل كلفة الترحيل تنمو مع السطور بلا حاجة. الخطأ
    # نفسه يُرفع عند سطره كما كان (لا قبل سطر سابق له)، فيبقى ترتيب
    # الرسائل والتحقق على حاله.
    accounts_by_code = {}
    codes = sorted({raw["account"] for raw in lines if isinstance(raw.get("account"), str)})
    if codes:
        accounts_by_code = {acc.code: acc for acc in ChartOfAccount.objects.filter(company=company, code__in=codes)}
    # الحسابات الأب (لها أبناء) في استعلام واحد: الفحص لكل سطر كان سيضيف
    # استعلامًا لكل سطر، وقيود المستندات تمرّ من هنا بكثافة.
    parent_account_ids = set(
        ChartOfAccount.objects.filter(company=company, parent__isnull=False).values_list("parent_id", flat=True)
    )
    cost_centers_by_pk = {}
    cost_center_ids = sorted(
        {
            raw["cost_center"]
            for raw in lines
            if isinstance(raw.get("cost_center"), int) and not isinstance(raw.get("cost_center"), bool)
        }
    )
    if cost_center_ids:
        cost_centers_by_pk = {cc.pk: cc for cc in CostCenter.objects.filter(company=company, pk__in=cost_center_ids)}
    branches_by_pk = {}
    line_branch_ids = sorted(
        {
            raw["branch"]
            for raw in lines
            if isinstance(raw.get("branch"), int) and not isinstance(raw.get("branch"), bool)
        }
    )
    if line_branch_ids:
        branches_by_pk = {b.pk: b for b in Branch.objects.filter(company=company, pk__in=line_branch_ids)}
    # طرف السطور من المستند الأصلي: فاتورة البيع تورّث عميلها لسطورها،
    # والشراء مورّدها. استعلام واحد لكل قيد مستند، ولا يُكتب فوق طرف
    # صريح على السطر. (الطرف وصف السطر: لا يغيّر مبلغًا ولا رصيدًا.)
    inherited_partner = None
    if source_type and not any(raw.get("customer") or raw.get("supplier") for raw in lines):
        from .journal_sources import line_partner_for

        inherited_partner = line_partner_for(source_type, source_id, company)
    from partners.models import Customer, Supplier

    customers_by_pk = {}
    suppliers_by_pk = {}
    partner_ids = {
        "customer": {
            raw["customer"]
            for raw in lines
            if isinstance(raw.get("customer"), int) and not isinstance(raw.get("customer"), bool)
        },
        "supplier": {
            raw["supplier"]
            for raw in lines
            if isinstance(raw.get("supplier"), int) and not isinstance(raw.get("supplier"), bool)
        },
    }
    if inherited_partner is not None:
        partner_ids[inherited_partner[0]].add(inherited_partner[1])
    if partner_ids["customer"]:
        customers_by_pk = {
            c.pk: c for c in Customer.objects.filter(company=company, pk__in=sorted(partner_ids["customer"]))
        }
    if partner_ids["supplier"]:
        suppliers_by_pk = {
            s.pk: s for s in Supplier.objects.filter(company=company, pk__in=sorted(partner_ids["supplier"]))
        }

    total_debit = Decimal("0")
    total_credit = Decimal("0")
    total_debit_fc = Decimal("0")
    total_credit_fc = Decimal("0")
    prepared = []
    derived_base = False
    derived_fc = False
    for raw in lines:
        account = raw["account"]
        if isinstance(account, str):
            account = accounts_by_code.get(account)
            if account is None:
                raise ValueError(f"الحساب {raw['account']} غير موجود في دليل حسابات الشركة.")
        # الحساب الممرَّر ككائن يجب أن ينتمي إلى الشركة نفسها: الكود
        # النصي يبحث داخل الشركة عبر get_account، أما الكائن فيتجاوز
        # ذلك، وbulk_create لسطور القيد يتجاوز التحقق في save() — فقيد
        # للشركة A بحساب مملوك للشركة B كان يُحفظ بصمت ويخلط الدفاتر.
        if isinstance(account, ChartOfAccount) and account.company_id != company.pk:
            raise ValueError(f"الحساب {account.code} لا ينتمي إلى هذه الشركة.")
        # allow_inactive للمسارات التي تعيد إنتاج قيد قديم: العكس
        # وإقفال السنة. التعطيل يوقف الإسناد الجديد ولا يمسّ التاريخ،
        # فحساب أُوقف بعد ترحيل قيوده كان يمنع عكسها ويحجب إقفال سنتها.
        if isinstance(account, ChartOfAccount) and not account.is_active and not allow_inactive:
            raise ValueError(f"الحساب {account.code} معطّل — لا يُرحَّل عليه.")
        # حساب له أبناء «حساب تجميع»: الترحيل عليه يخلط حركة الحساب بمجموع
        # شجرته في الميزان والتقارير، ويترك التفصيل الذي أُنشئت الأبناء له
        # فارغًا. المنع في نواة الترحيل يغطي كل المصادر (يدوي ومستندات)،
        # ولا يمسّ قيدًا قديمًا مرحّلًا: العكس يمرّر reversal_of فيُستثنى،
        # وإعادة إنتاج قيد قديم تبقى ممكنة.
        if (
            isinstance(account, ChartOfAccount)
            and not allow_parent_account
            and reversal_of is None
            and account.pk in parent_account_ids
        ):
            raise ValueError(
                f"الحساب {account.code} — {account.name_ar} حساب أب له حسابات فرعية؛ رحّل على الحساب الفرعي المناسب."
            )
        has_base = raw.get("debit") is not None or raw.get("credit") is not None
        has_fc = raw.get("debit_fc") is not None or raw.get("credit_fc") is not None
        debit = Decimal(str(raw.get("debit") or "0"))
        credit = Decimal(str(raw.get("credit") or "0"))
        debit_fc = Decimal(str(raw.get("debit_fc") or "0"))
        credit_fc = Decimal(str(raw.get("credit_fc") or "0"))
        # Decimal("NaN") لا يقارن بأصغر ولا بأكبر (كل المقارنات False)، فيمرّ
        # من فحصي السالب/المدين-الدائن ثم يُفسد مجموع القيد بلا رسالة.
        # الحارس نفسه مطبَّق في assets/services.py؛ يُوحَّد هنا للنواة.
        if not all(value.is_finite() for value in (debit, credit, debit_fc, credit_fc)):
            raise ValueError("مبالغ السطر يجب أن تكون أرقامًا منتهية — لا NaN ولا ما لا نهاية.")
        if debit < 0 or credit < 0 or debit_fc < 0 or credit_fc < 0:
            raise ValueError("المبالغ لا يمكن أن تكون سالبة.")
        if (debit > 0 and credit > 0) or (debit_fc > 0 and credit_fc > 0):
            raise ValueError("السطر الواحد لا يكون مدينًا ودائنًا معًا.")
        # 1990 «إيداعات في الطريق» أصل بطبيعته: لا يُقيَّد دائنًا في قيد
        # جديد. القبض غير المصنّف له حساب التزام مستقل 2190 (M-015)، وإلا
        # ظهر الرصيد أصولًا سالبة. الاستثناء الوحيد قيد العكس (reversal_of
        # موجود): يعكس قيدًا قديمًا سجّل على 1990 بأي اتجاه، ومنعُه يتركه
        # بلا مقابل. لا استثناء افتتاحي: لا مسار إنتاج يمرّره، ونقل الرصيد
        # القديم (1990 مدين / 2190 دائن) لا يحتاجه.
        # الفحص يشمل credit_fc أيضًا: سطر بعملة أجنبية قد يحمل الدائن في
        # المبلغ الأجنبي وحده قبل اشتقاق الأساسي.
        # الكود من ربط الشركة لا المحفور: شركة بدليل مخصص تُفلت من الحارس
        # لو الحساب بكود آخر، أو تُرفض على حساب آخر يحمل الرقم 1990.
        if account.code == deposits_in_transit_code(company) and reversal_of is None and (credit > 0 or credit_fc > 0):
            raise ValueError(
                f"{account.code} «إيداعات في الطريق» لا يُقيَّد دائنًا — القبض غير المصنّف على "
                f"{linked_account_code(company, 'unclassified_receipt_account', UNCLASSIFIED_RECEIPT_CODE)} «قبض غير مصنّف»."
            )
        if is_base:
            debit_fc, credit_fc = debit, credit
        elif has_fc and has_base:
            # المبالغان معًا: تحقق من الاتساق، ولا تعيد الحساب (حتى يعكس
            # قيد العكس القيد الأصلي بالمليم نفسه تمامًا).
            if abs(debit - _to_cents(debit_fc * rate)) > Decimal("0.02") or abs(
                credit - _to_cents(credit_fc * rate)
            ) > Decimal("0.02"):
                raise ValueError(f"مبالغ السطر بالعملة الأساسية لا تطابق مبالغه الأجنبية × سعر الصرف {rate}.")
        elif has_fc:
            debit = _to_cents(debit_fc * rate)
            credit = _to_cents(credit_fc * rate)
            derived_base = True
        else:
            debit_fc = _to_cents(debit / rate) if debit else Decimal("0")
            credit_fc = _to_cents(credit / rate) if credit else Decimal("0")
            derived_fc = True
        # كل مبلغ يُقرَّب للقرش قبل جمع التوازن: جمع قيم بأكثر من منزلتين
        # ثم تقريبها عند الحفظ كان يُرحّل قيدًا غير متوازن بقرش
        # (مدين 200.02 مقابل دائن 200.01) بعد أن مرّ فحص التوازن.
        debit = _to_cents(debit)
        credit = _to_cents(credit)
        debit_fc = _to_cents(debit_fc)
        credit_fc = _to_cents(credit_fc)
        if debit == 0 and credit == 0:
            continue
        # مركز التكلفة اختياري: كائن أو معرّف أو غائب — ويجب أن ينتمي
        # إلى الشركة نفسها.
        cost_center = raw.get("cost_center")
        if cost_center is not None and not isinstance(cost_center, CostCenter):
            if isinstance(cost_center, int) and not isinstance(cost_center, bool):
                cost_center = cost_centers_by_pk.get(cost_center)
                if cost_center is None:
                    raise ValueError("مركز التكلفة غير موجود.")
            else:
                try:
                    cost_center = CostCenter.objects.get(pk=cost_center, company=company)
                except CostCenter.DoesNotExist:
                    raise ValueError("مركز التكلفة غير موجود.") from None
        elif isinstance(cost_center, CostCenter) and cost_center.company_id != company.pk:
            raise ValueError("مركز التكلفة لا ينتمي إلى هذه الشركة.")
        if cost_center is not None and check_cost_center:
            # نطاق التقرير التحليلي نفسه: مصروفات 6xxx لكل المستندات.
            # وفاتورة البيع/مرتجعها وحدهم يوسّعان النطاق إلى جنبَي قائمة
            # الدخل — الإيراد (4xxx) وتكلفة المبيعات (5xxx) — ليُحسب
            # الهامش لكل مركز تكلفة، لا المصروف وحده.
            expense_line = account.kind == ChartOfAccount.Kind.EXPENSE and account.code.startswith("6")
            income_statement_side = source_type in SALES_COST_CENTER_SOURCES and account.code.startswith(("4", "5"))
            if not (expense_line or income_statement_side):
                raise ValueError(
                    f"مركز التكلفة يُسند إلى سطور المصروفات التحليلية (6xxx)، ولجنبَي قائمة الدخل "
                    f"(4xxx/5xxx) في فاتورة البيع ومرتجعها فقط — الحساب {account.code} خارج النطاق."
                )
            if not cost_center.is_active:
                raise ValueError(f"مركز التكلفة {cost_center.code} معطّل — لا يُرحَّل عليه قيد جديد.")
        elif check_cost_center and source_type == "":
            # إعداد الشركة «مركز التكلفة إلزامي على المصروف» كان يفرضه على
            # المستندات فقط؛ القيد اليدوي على 6xxx بلا مركز كان يمرّ
            # والإعداد مفعّل، فيبقى الإعداد بلا أثر على القيود اليدوية.
            from cost_centers.services import require_cost_center

            if (
                require_cost_center(company)
                and account.kind == ChartOfAccount.Kind.EXPENSE
                and account.code.startswith("6")
            ):
                raise ValueError(
                    f"مركز التكلفة مطلوب — الشركة تُلزم بمركز تكلفة على المصروف، "
                    f"والحساب {account.code} حساب مصروف تحليلي."
                )
        line_branch = raw.get("branch", branch)
        if line_branch is not None and not isinstance(line_branch, Branch):
            if isinstance(line_branch, int) and not isinstance(line_branch, bool):
                line_branch = branches_by_pk.get(line_branch)
                if line_branch is None:
                    raise ValueError("فرع سطر القيد غير موجود في هذه الشركة.")
            else:
                try:
                    line_branch = Branch.objects.get(pk=line_branch, company=company)
                except Branch.DoesNotExist:
                    raise ValueError("فرع سطر القيد غير موجود في هذه الشركة.") from None
        elif isinstance(line_branch, Branch) and line_branch.company_id != company.pk:
            raise ValueError("فرع سطر القيد لا ينتمي إلى هذه الشركة.")
        # طرف السطر (اختياري): عميل أو مورّد، كائن أو معرّف. طرف واحد
        # لا اثنان، ومن شركة القيد نفسها — وإلا صار السطر يشير إلى شريك
        # شركة أخرى. وفي غياب طرف صريح يُورَّث طرف المستند الأصلي.
        line_customer = raw.get("customer") or None
        line_supplier = raw.get("supplier") or None
        if line_customer is None and line_supplier is None and inherited_partner is not None:
            if inherited_partner[0] == "customer":
                line_customer = inherited_partner[1]
            else:
                line_supplier = inherited_partner[1]
        if line_customer is not None and line_supplier is not None:
            raise ValueError("السطر يحمل عميلًا ومورّدًا معًا — طرف واحد لكل سطر.")
        line_customer = _resolve_line_partner(
            line_customer,
            Customer,
            customers_by_pk,
            company,
            "العميل",
            "العميل غير موجود في هذه الشركة.",
        )
        line_supplier = _resolve_line_partner(
            line_supplier,
            Supplier,
            suppliers_by_pk,
            company,
            "المورّد",
            "المورّد غير موجود في هذه الشركة.",
        )
        total_debit += debit
        total_credit += credit
        total_debit_fc += debit_fc
        total_credit_fc += credit_fc
        prepared.append(
            [
                account,
                debit,
                credit,
                raw.get("description") or "",
                cost_center,
                debit_fc,
                credit_fc,
                line_branch,
                line_customer,
                line_supplier,
            ]
        )
    if not is_base and derived_fc and total_debit_fc != total_credit_fc:
        # الأجنبي مشتق من الأساسي سطرًا سطرًا: كل سطر يُقرَّب لأقرب قرش،
        # فمجموع الأجنبي قد ينحرف قرشًا لكل سطر عن الطرف المقابل (سبعة
        # سطور 10.01 بسعر 3: 23.38 مدينًا مقابل 23.36 دائنًا). كان ذلك
        # يرفض قيدًا متوازنًا بالأساسي برسالة «غير متوازن بالعملة الأجنبية».
        # الفرق يُضاف إلى أكبر سطر على الجانب **الناقص** ما دام في حدود
        # قرش لكل سطر — نظير امتصاص الأساسي المشتق أدناه.
        diff_fc = total_debit_fc - total_credit_fc
        if abs(diff_fc) <= Decimal("0.01") * max(1, len(prepared)):
            if diff_fc > 0:
                candidates = [p for p in prepared if p[6] > 0]
                if candidates:
                    target = max(candidates, key=lambda p: p[6])
                    target[6] = _to_cents(target[6] + diff_fc)
                    total_credit_fc = total_debit_fc
            else:
                candidates = [p for p in prepared if p[5] > 0]
                if candidates:
                    target = max(candidates, key=lambda p: p[5])
                    target[5] = _to_cents(target[5] - diff_fc)
                    total_debit_fc = total_credit_fc
    if not is_base and abs(total_debit_fc - total_credit_fc) > Decimal("0.02"):
        raise ValueError(f"القيد غير متوازن بالعملة الأجنبية: مدين {total_debit_fc} ≠ دائن {total_credit_fc}.")
    # التوازن محمي هنا وحده: لا قيد قاعدة بيانات على مجموع السطور
    # (المجموع على مستوى المستند لا يُعبَّر عنه بقيد صف)، فكل مسار
    # ترحيل — واجهة، استيراد، خدمة، سكربت — يمر من post_journal،
    # وهو الحارس الوحيد لتوازن المدين والدائن.
    if total_debit <= 0 or total_debit != total_credit:
        # فرق تقريب تحويل فقط (حين اشتُق الأساسي من الأجنبي): امتصاصه
        # في أكبر سطر على الجانب الناقص؛ غير ذلك القيد مرفوض.
        diff = total_debit - total_credit
        if derived_base and diff != 0 and abs(diff) <= FX_DUST:
            # الامتصاص في أكبر سطر على الجانب الناقص فقط: سطر بلا مبلغ
            # على هذا الجانب كان يصير مدينًا ودائنًا معًا فيرفضه قيد
            # القاعدة بـIntegrityError (500) بدل رسالة توازن واضحة.
            if diff > 0:
                candidates = [p for p in prepared if p[2] > 0]
                if candidates:
                    target = max(candidates, key=lambda p: p[2])
                    target[2] += diff
                    total_credit += diff
                else:
                    raise ValueError(f"القيد غير متوازن: مدين {total_debit} ≠ دائن {total_credit}.")
            else:
                candidates = [p for p in prepared if p[1] > 0]
                if candidates:
                    target = max(candidates, key=lambda p: p[1])
                    target[1] += -diff
                    total_debit += -diff
                else:
                    raise ValueError(f"القيد غير متوازن: مدين {total_debit} ≠ دائن {total_credit}.")
        else:
            raise ValueError(f"القيد غير متوازن: مدين {total_debit} ≠ دائن {total_credit}.")

    _assert_reconciliation_period_not_closed(company, entry_date, prepared)

    negative_warnings = []
    if check_negative_treasury:
        negative_warnings = _negative_treasury_warnings(company, entry_date, prepared)
        negative_flag = coerce_confirm_flag(confirm_negative_treasury)
        confirmed = negative_treasury_confirmed() if negative_flag is None else negative_flag
        if negative_warnings and not confirmed:
            raise NegativeTreasuryConfirmationRequired(negative_warnings)

    budget_warnings = []
    if check_budget_overrun:
        # قفل استشاري على (الشركة، شهر القيد) قبل قراءة الفعلي: قيدان
        # متزامنان تحت الموازنة ومجموعهما فوقها كانا يقرآن الفعلي نفسه
        # فيمرّان معًا بلا تأكيد. القفل هو نفسه الذي تأخذه إعادة حساب
        # أرصدة الشهر، فلا ترتيب أقفال جديد.
        _lock_period_month(company, entry_date)
        budget_warnings = _budget_overrun_warnings(
            company, entry_date, prepared, fiscal_years=fiscal_years, entry_branch=branch
        )
        budget_flag = coerce_confirm_flag(confirm_budget_overrun)
        budget_confirmed = budget_overrun_confirmed() if budget_flag is None else budget_flag
        if budget_warnings and budget_confirmed and budget_flag is None:
            # التأكيد من الطلب نفسه يحتاج `budgets:override` (بند ١٦٥).
            if not _budget_confirm_authorized(company, created_by):
                raise BudgetOverrunConfirmationForbidden(budget_warnings)
        if budget_warnings and not budget_confirmed:
            raise BudgetOverrunConfirmationRequired(budget_warnings)

    number = "" if as_draft else next_number(company, "journal_counter", "JE")

    # حد الحقل 500 حرف: بيان أطول (وصف مستند طويل، أو بيان قيد عكسي
    # يضم بيان الأصل) كان يصل للقاعدة فيفشل الترحيل بخطأ 500. يُقصّ
    # هنا عند الحد، والشاشات ترفض الأطول برسالة 400 قبل الوصول.
    description = (description or "")[:500]
    entry = JournalEntry.objects.create(
        company=company,
        branch=branch,
        number=number,
        entry_date=entry_date,
        status=JournalEntry.Status.DRAFT if as_draft else JournalEntry.Status.POSTED,
        description=description,
        source_type=source_type,
        source_id=str(source_id),
        # العكس يُربط بأصله عند الإنشاء لا بعده: قيود فروق العملة غير
        # المحققة عليها قيد تفرد جزئي يستثني العكس بـreversal_of، فصف
        # يُدرج ثم يُربط بعد إدراجه كان يصطدم بالقيد وهو عكس مشروع.
        reversal_of=reversal_of,
        created_by=created_by,
        currency=currency,
        exchange_rate=rate,
    )
    JournalLine.objects.bulk_create(
        [
            JournalLine(
                entry=entry,
                account=p[0],
                debit=p[1],
                credit=p[2],
                description=(p[3] or "")[:500],
                cost_center=p[4],
                debit_fc=p[5],
                credit_fc=p[6],
                branch=p[7],
                # الطرفان في آخر السطر: سطر قديم/داخلي قد يصل بلا خانة طرف.
                customer=p[8] if len(p) > 8 else None,
                supplier=p[9] if len(p) > 9 else None,
            )
            for p in prepared
        ]
    )
    log_action(
        user=created_by,
        company=company,
        action="create" if as_draft else "post",
        resource_type="journal_entry",
        object_id=entry.pk,
        label=entry.display_number,
        details={"description": description, "draft": True} if as_draft else {"description": description},
    )
    if not source_type:
        # قيد يدوي (بلا مستند مصدر) على حساب رقابي: مسموح — لكن يُسجَّل
        # تحذير في سجل التدقيق، فما يزال رصيد الحساب مطابقًا لدفتره
        # الفرعي وتفسير الفرق موجود عند المطابقة.
        control_lines = [
            {
                "account_code": acc.code,
                "account_name": acc.name_ar,
                "control_for": f"{acc.name_ar} — {control_account_reason(acc)}",
                "debit": str(d),
                "credit": str(c),
            }
            for acc, d, c, *_rest in prepared
            if control_account_reason(acc) is not None
        ]
        if control_lines:
            log_action(
                user=created_by,
                company=company,
                action="warn",
                resource_type="journal_entry",
                object_id=entry.pk,
                label=entry.number,
                details={
                    "event": "manual_entry_on_control_account",
                    "entry_date": str(entry_date),
                    "description": description,
                    "lines": control_lines,
                },
            )
    if negative_warnings:
        # تأكيد صريح لترحيل أنزل رصيد خزينة تحت الصفر — من أكّد وكم
        # أصبح الرصيد، حتى لا يمر السالب بلا أثر تدقيقي.
        log_action(
            user=created_by,
            company=company,
            action="confirm_negative_treasury",
            resource_type="journal_entry",
            object_id=entry.pk,
            label=entry.number,
            details={
                "warnings": [
                    {
                        "account_code": w["account_code"],
                        "account_name": w["account_name"],
                        "current_balance": str(w["current_balance"]),
                        "resulting_balance": str(w["resulting_balance"]),
                        "entry_date": str(w["entry_date"]),
                    }
                    for w in negative_warnings
                ]
            },
        )
    if budget_warnings:
        log_action(
            user=created_by,
            company=company,
            action="confirm_budget_overrun",
            resource_type="journal_entry",
            object_id=entry.pk,
            label=entry.number,
            details={"warnings": [{k: str(v) for k, v in w.items()} for w in budget_warnings]},
        )
        _notify_budget_overrun(company, entry, budget_warnings, created_by)
    # إبطال قراءات الشركة المخزّنة (ميزان المراجعة) — القيد الجديد
    # يغيّر الأرصدة فورًا فلا يصح أن يبقى الميزان القديم دقيقة كاملة.
    bump_company_cache_version(company.pk)
    # تحديث رصيد شهر القيد المخزّن (حزمة C — البند 10).
    recompute_balances_for_entry(entry, fiscal_years=fiscal_years)
    return entry


def _sync_documents_with_reversal(root, *, applied, reversal_entry, user=None, cheque_bounce=False):
    """يرجّع المستندات المرتبطة بالقيد إلى الحالة التي يقولها الدليل.

    العكس يحرّك الأرصدة دائمًا، فالمستند المرتبط بقيد معكوس يجب أن يتحرك
    معه في المعاملة نفسها، وإلا رجع الدليل وبقي المستند على حاله: إيصال
    معكوس والذمة محصَّلة، أو شيك مرتد والبنك فيه فلوسه، أو إقرار مقفول
    على تسوية معكوسة. المستندات هنا: إيصال تحصيل عميل، دفعة مورّد،
    الشيك (تحصيل/صرف)، وتسوية إقرار القيمة المضافة.

    applied=True: أثر القيد الأصلي كان قائمًا وعُكس الآن ← المستند يصبح
    معكوسًا/مرتدًا ومرتبطًا بقيد العكس. applied=False: المُعكَس كان قيد
    العكس نفسه ← المستند يعود قائمًا، والقيد الأصلي يعود POSTED حتى
    تعود تقارير الذمم والأعمار تحسب تخصيصاته (effective_linked_journal_q
    يقرأ حالة القيد لا حالة المستند).

    قيد يدوي بلا مستند لا يُلمس: لا يُغيَّر عنوان حالته، فلا تتبدّل دلالة
    «معكوس» في اليومية لقيود لا مستند لها.
    """
    from cheques.models import Cheque
    from purchasing.models import SupplierPayment
    from retail.models import CustomerReceipt
    from tax.models import VatReturn

    linked = False
    receipt = CustomerReceipt.objects.select_for_update().filter(treasury_transaction__journal_entry=root).first()
    if receipt is not None:
        linked = True
        receipt.status = CustomerReceipt.Status.REVERSED if applied else CustomerReceipt.Status.POSTED
        receipt.reversal_entry = reversal_entry if applied else None
        receipt.save(update_fields=["status", "reversal_entry"])
        log_action(
            user=user,
            company=root.company,
            action="reverse",
            resource_type="customer_receipt",
            object_id=receipt.pk,
            branch=getattr(receipt, "branch", None),
            label=receipt.number,
            details={"journal_reversal": reversal_entry.number, "reversed": applied},
        )
    payment = SupplierPayment.objects.select_for_update().filter(treasury_transaction__journal_entry=root).first()
    if payment is not None:
        linked = True
        payment.status = SupplierPayment.Status.REVERSED if applied else SupplierPayment.Status.POSTED
        payment.reversal_entry = reversal_entry if applied else None
        payment.save(update_fields=["status", "reversal_entry"])
        log_action(
            user=user,
            company=root.company,
            action="reverse",
            resource_type="supplier_payment",
            object_id=payment.pk,
            branch=getattr(payment, "branch", None),
            label=payment.number,
            details={"journal_reversal": reversal_entry.number, "reversed": applied},
        )
    cheque = Cheque.objects.select_for_update().filter(journal_entry=root).first()
    if cheque is not None:
        linked = True
        # حالة الشيك تتغير فقط في عكس **ارتداد**: كل عكس آخر (تصحيح خطأ،
        # عكس مستند) لا يجعل الشيك مرتدًا. كان العكس العام يكتب BOUNCED
        # على أي شيك مرتبط بقيد معكوس، فيُسجَّل الشيك مرتدًا وهو لم يرتد
        # ويتلوث تقرير المرتدّات.
        cheque.reversal_entry = reversal_entry if applied else None
        # عكس عكس الارتداد (إلغاء الارتداد) إرجاعٌ للشيك المصفّى، فيُعامل
        # معاملة الارتداد حتى لو جاء النداء من مسار عام: الشيك المرتد هو
        # وحده الذي يُرجَع CLEARED، ولا يُسجَّل BOUNCED من عكس تصحيح.
        bounce_semantics = cheque_bounce or (not applied and cheque.status == Cheque.Status.BOUNCED)
        if bounce_semantics:
            cheque.status = Cheque.Status.BOUNCED if applied else Cheque.Status.CLEARED
            cheque.bounced_at = timezone.now() if applied else None
            cheque.save(update_fields=["status", "reversal_entry", "bounced_at"])
        else:
            cheque.save(update_fields=["reversal_entry"])
        log_action(
            user=user,
            company=root.company,
            action="reverse",
            resource_type="cheque",
            object_id=cheque.pk,
            branch=getattr(cheque, "branch", None),
            label=f"شيك {cheque.cheque_number} — {cheque.amount}",
            details={"journal_reversal": reversal_entry.number, "reversed": applied},
        )
    # زكاة: عكس قيد السداد كان يلغي القيد من الدفتر ويترك الإقرار «مسددًا»
    # بلا مسار لإعادة السداد. عكسه يرجّع الإقرار «معتمدًا» بلا قيد سداد،
    # فيُسدَّد من جديد؛ وعكس العكس يعيده «مسددًا».
    # البحث بـ`payment_entry` وحده كان يخطئ السداد الجزئي: الحقل يحمل آخر
    # دفعة لا الأولى، فعكس دفعة سابقة (٤٠٠ من ١٠٠٠ سُدّدت ٤٠٠+٦٠٠) لا يجد
    # الإقرار فيبقى PAID وباقيه ٤٠٠ بلا مسار سداد. الحالة تُشتق الآن من
    # مجموع الدفعات الحيّة، والقيد يُعرَف من وسمه (zakat_payment + رقم الإقرار).
    from integrations.models import ZakatReturn
    from integrations.services import zakat_latest_payment_entry, zakat_paid_total

    zakat_return = ZakatReturn.objects.select_for_update().filter(payment_entry=root).first()
    if zakat_return is None and root.source_type == "zakat_payment" and str(root.source_id or "").isdigit():
        zakat_return = (
            ZakatReturn.objects.select_for_update().filter(company=root.company, pk=int(root.source_id)).first()
        )
    if zakat_return is not None:
        linked = True
        # عكس العكس يعيد القيد إلى POSTED في آخر الدالة؛ يُقرأ الدليل هنا
        # بالحالة بعد العكس لا قبلها، وإلا حسب المجموع ناقصًا فبقي الإقرار
        # معتمدًا بعد إعادة السداد.
        if not applied and root.status != JournalEntry.Status.POSTED:
            root.status = JournalEntry.Status.POSTED
            root.save(update_fields=["status"])
        paid = zakat_paid_total(zakat_return)
        zakat_return.payment_entry = zakat_latest_payment_entry(zakat_return)
        zakat_return.status = ZakatReturn.Status.PAID if paid >= zakat_return.amount else ZakatReturn.Status.APPROVED
        zakat_return.save(update_fields=["payment_entry", "status"])
        log_action(
            user=user,
            company=root.company,
            action="reverse",
            resource_type="zakat_return",
            object_id=zakat_return.pk,
            label=str(zakat_return.period_end),
            details={
                "journal_reversal": reversal_entry.number,
                "paid": zakat_return.status == ZakatReturn.Status.PAID,
                "paid_total": str(paid),
            },
        )
    vat_return = VatReturn.objects.select_for_update().filter(settlement_entry=root).first()
    if vat_return is not None:
        linked = True
        # التسوية قائمة ما دام أثر قيدها قائمًا: العكس يلغيها فيصير
        # الإقرار قابلًا للتسوية من جديد، وعكس العكس يعيدها.
        vat_return.settlement_entry = None if applied else root
        vat_return.save(update_fields=["settlement_entry"])
        # التسوية اليدوية جزء من **الإقرار المقدَّم** لا من السداد: عكس
        # السداد يرد النقد ويفتح الإقرار للتسوية من جديد، ولا يمسّ ما
        # أُعلن للمصلحة. تصفيرها هنا كان يغيّر صافي إقرار مقدَّم بأثر
        # رجعي (800 → 700 في سيناريو ٢٠ ديسمبر) ويُلغي قيد التسوية
        # اليدوية من الدفتر بلا مستند. التصحيح يكون بإقرار معدّل أو
        # تسوية الشهر التالي — لا بإعادة كتابة الماضي. (تغيير سلوك
        # مقصود، ٢٠ ديسمبر ٢٠٢٦، بقرار المالك.)
        log_action(
            user=user,
            company=root.company,
            action="reverse",
            resource_type="vat_return",
            object_id=vat_return.pk,
            label=vat_return.period_key,
            details={"journal_reversal": reversal_entry.number, "settled": not applied},
        )
    if linked:
        root.status = JournalEntry.Status.REVERSED if applied else JournalEntry.Status.POSTED
        root.save(update_fields=["status"])


# مستندات تملك قيدها بلا حركة خزينة (قيد مصروفات تسوية عهدة، قيد مصروف
# صندوق نثريات، قيد سداد زكاة، قيد تسوية إقرار ضريبة): عكس القيد وحده من
# اليومية يلغي أثر الدفتر ويترك المستند قائمًا بحالته — مصروف مسجَّل في
# المستند والدفتر ألغاه، أو إقرار «مسدد» وقيد سداده معكوس بلا إعادة سداد —
# فينفصل المستند عن الدفتر بلا مسار إصلاح. القاعدة نفسها المطبَّقة على حركات
# الخزينة: يُعكس المستند من شاشته، وهو وحده يمرّر _document_reversal.
_DOCUMENT_OWNED_JOURNALS = (
    ("custody", "custodysettlement", "expense_journal", "شاشة العهد (تسويات العهدة)"),
    ("petty_cash", "pettycashexpense", "journal", "شاشة النثريات (مصروفات الصندوق)"),
    ("tax", "vatreturn", "settlement_entry", "شاشة إقرار القيمة المضافة (عكس التسوية)"),
)

_document_owned_journals_cache = None


def document_owned_journal_screen(entry):
    """شاشة المستند الذي يملك هذا القيد، أو None لقيد بلا مستند مالك."""
    if entry is None:
        return None
    global _document_owned_journals_cache
    if _document_owned_journals_cache is None:
        from django.apps import apps

        _document_owned_journals_cache = tuple(
            (apps.get_model(app_label, model_name), field, screen)
            for app_label, model_name, field, screen in _DOCUMENT_OWNED_JOURNALS
        )
    for model, field, screen in _document_owned_journals_cache:
        if model._default_manager.filter(**{field: entry.pk}).exists():
            return screen
    return None


logger = logging.getLogger(__name__)

# ماذا يقع حين يقع تاريخ العكس داخل فترة مقفلة (reverse_journal).
CLOSED_PERIOD_REJECT = "reject"
CLOSED_PERIOD_NEXT_OPEN = "next_open"

# ماذا يقع حين يقع تاريخ العكس المطلوب قبل تاريخ المستند الأصلي
# (reversal_document_date).
REVERSAL_BEFORE_ORIGINAL_REJECT = "reject"
REVERSAL_BEFORE_ORIGINAL_CLAMP = "clamp"


def treasury_entry(document):
    """قيد حركة الخزينة لمستند سداد (None إن كانت بلا حركة أو بلا قيد)."""
    txn = document.treasury_transaction if document.treasury_transaction_id else None
    return txn.journal_entry if txn is not None and txn.journal_entry_id else None


def documents_active_as_of(rows, as_of_date, entry_of, reversed_status):
    """مستندات سداد فعّالة حتى تاريخ — بالحركة المؤرخة لا بالحالة الجارية.

    خدمة العكس تنقل حالة المستند إلى REVERSED وتعكس قيده بتاريخ. تقرير
    تاريخ يسبق ذلك التاريخ يجب أن يظل يرى السداد: فلتر `status=POSTED`
    كان يُسقطه فيظهر المستحق أكبر من حقيقته في ذلك اليوم، والفائض أو
    الدفعة المقدمة صفرًا. القاعدة: المستند فعّال إن كان قيده فعّالًا في
    ذلك التاريخ بعد قلبات سلسلة العكس (`journal_reversal_flips`)، ونفس
    ما يفعله الكشف (`partner_statement`) والاستردادات.

    rows: مستندات السداد (إيصال/دفعة/استرداد) بعد تصفية التاريخ والفرع.
    entry_of: دالة تُرجع قيد المستند أو None (انظر `treasury_entry`).
    reversed_status: قيمة الحالة التي تعني «معكوس» في هذا النموذج.
    """
    if as_of_date is None:
        return [row for row in rows if row.status != reversed_status]
    flips = journal_reversal_flips([getattr(entry_of(row), "pk", None) for row in rows])
    active = []
    for row in rows:
        entry = entry_of(row)
        if row.status == reversed_status and entry is None:
            # عكس بلا قيد مرتبط: لا تاريخ له، فيُعامل كملغًى (سلوك الفلتر القديم).
            continue
        if entry_active_as_of(
            getattr(entry, "pk", None),
            flips,
            as_of_date,
            entry_status=getattr(entry, "status", None),
        ):
            active.append(row)
    return active


def reversal_document_date(
    requested,
    original_date,
    *,
    label="العكس",
    original_label="المستند",
    on_earlier=REVERSAL_BEFORE_ORIGINAL_REJECT,
):
    """تاريخ العكس الواحد للمستند — يُحسب مرة واحدة ويُستخدم في القيد والحركة والتكلفة.

    العيب الذي يمنعه: دالة عكس تحسب تاريخًا معدّلًا (ترفعه إلى تاريخ المستند
    الأصلي مثلًا) ثم تستخدم في القيد تاريخ الطلب غير المعدّل — فترفض
    ``reverse_journal`` القيد بينما حركة المخزون وفروق التكلفة سُجّلت
    بالتاريخ المعدّل، أو تنقسم العملية الواحدة بين تاريخين.

    requested: التاريخ المطلوب (date أو نص ISO أو None — وNone يبقى None
    ليقرر المستدعي افتراضه).
    original_date: تاريخ المستند/القيد الأصلي، أو None إن لم يكن له تاريخ.
    on_earlier: ``REVERSAL_BEFORE_ORIGINAL_REJECT`` (افتراضي) يرفض تاريخًا
    يسبق الأصل برسالة عربية تسمّي التاريخين؛ ``REVERSAL_BEFORE_ORIGINAL_CLAMP``
    يرفعه إلى تاريخ الأصل — سياسة مسارات البيع التي تمنع أن يسبق العكس أصله
    بدل أن تفشل العملية بعد أن قررت تاريخها.
    """
    if on_earlier not in (REVERSAL_BEFORE_ORIGINAL_REJECT, REVERSAL_BEFORE_ORIGINAL_CLAMP):
        raise ValueError(
            f"قيمة on_earlier غير معروفة: {on_earlier!r} — المسموح "
            f"{REVERSAL_BEFORE_ORIGINAL_REJECT!r} (رفض) أو {REVERSAL_BEFORE_ORIGINAL_CLAMP!r} (رفع لتاريخ الأصل)."
        )
    if requested in (None, ""):
        return None
    resolved = requested if isinstance(requested, date) else date.fromisoformat(str(requested).strip()[:10])
    if original_date is None or resolved >= original_date:
        return resolved
    if on_earlier == REVERSAL_BEFORE_ORIGINAL_CLAMP:
        return original_date
    raise ValidationError(f"تاريخ {label} ({resolved}) لا يسبق تاريخ {original_label} ({original_date}).")


@transaction.atomic
def reverse_journal(
    entry: JournalEntry,
    *,
    created_by=None,
    entry_date=None,
    confirm_negative_treasury=None,
    _asset_replacement_reversal=False,
    _document_reversal=False,
    _cheque_bounce_reversal=False,
    _allow_future_date=False,
    on_closed_period: str = CLOSED_PERIOD_REJECT,
    closed_period_shift_reason: str = "",
    allow_earlier_than_original: bool = False,
    confirm_budget_overrun=None,
) -> JournalEntry:
    """عكس قيد مرحّل: قيد جديد معكوس + القيد الأصلي يصبح REVERSED.

    اتفاق الأرصدة (انظر EFFECTIVE_STATUSES): القيد الأصلي يبقى داخلًا
    في الأرصدة وقيد العكس يلغيه (المحصلة صفر)؛ فالعكس لا يحذف الأثر
    من التاريخ ولا يقلبه سالبًا مضاعفًا. سجل التدقيق محفوظ: القيدان
    ظاهران ومربوطان عبر reversal_of، والعكس الثاني مرفوض لأن الحالة
    لم تعد POSTED. وإن كان القيد — أو القيد الأصلي في سلسلة
    عكسه — قيدَ حركة خزينة (قبض/صرف) ردّ العكس رصيد حساب
    الخزينة التشغيلي في المعاملة نفسها، وقلبه عند عكس قيد
    العكس: قبض مطبَّق يُخصم وقبض ملغًى يُعاد، والعكس للصرف،
    فلا يعود الدليل وحده ويبقى الرصيد.

    entry_date: تاريخ قيد العكس؛ الافتراضي **يوم العكس الفعلي** لكل
    عكس، لا تاريخ القيد الأصلي. الأصل يبقى في فترته والعكس يقع في
    فترة العكس، فالأستاذ والتقارير يحكيان القصة نفسها؛ وتأريخ العكس
    بتاريخ الأصل كان يجعل الفترة القديمة صافية صفرًا كأن الحركة لم
    تقع بينما تقارير المستندات تعرضها مفتوحة. ولا يسبق تاريخ العكس
    تاريخ القيد الأصلي (قيد مؤرخ مستقبلًا يُعكس اليوم يقع عكسه في
    تاريخ الأصل أو اليوم، أيهما أبعد). إعادة فتح سنة مالية تمرّر
    تاريخ نهاية السنة عمدًا حتى يلغي قيد العكس قيد الإقفال داخل
    السنة نفسها فتعود أرصدة الإيرادات والمصروفات ظاهرة فيها.

    on_closed_period: ماذا يقع حين يكون تاريخ العكس داخل فترة مقفلة.
    ``CLOSED_PERIOD_REJECT`` (الافتراضي) يرفض برسالة تسمّي تاريخ العكس
    وأقرب فترة مفتوحة، فيختار المستخدم: تاريخًا داخل فترة مفتوحة، أو
    فتح الفترة. ``CLOSED_PERIOD_NEXT_OPEN`` ينقل العكس إلى أول يوم مفتوح،
    ولا يُقبل إلا بسبب مكتوب في closed_period_shift_reason، ويُكتب النقل
    وسببه في وصف قيد العكس ليُقرأ في الدفتر. النقل الصامت كان يُخفي العكس
    في شهر آخر: عكس فاتورة أو دفعة أو شيك في شهر مقفول يُرحَّل في الشهر
    التالي بلا إشارة، فلا يتغيّر تقرير الشهر المقفول ويتلوّث تقرير الشهر
    الذي بعده.

    allow_earlier_than_original: تاريخ عكس صريح يسبق تاريخ القيد الأصلي
    مرفوض افتراضيًا — لا يُعكس قيد بتاريخ قبل وقوعه. يُمرَّر فقط في
    مسار يعرف ما يفعل ويسمّيه (مثل إعادة فتح سنة تكتب تاريخًا أقدم).

    confirm_negative_treasury: تحذير رصيد الخزينة السالب لقيد العكس —
    يُمرَّر من مسار يعرف ما يفعل (تأكيد المستخدم في الطلب).

    confirm_budget_overrun: تأكيد تجاوز الموازنة لقيد العكس نفسه. يبقى
    None في كل المسارات العادية فيقرأ تأكيد الطلب ويفحص صلاحية
    `budgets:override` كما هو؛ ويُمرَّر True من مسار إداري صريح (إعادة
    فتح سنة مالية) يتحقق من صلاحية أعلى بنفسه.
    """
    # ترتيب الأقفال موحّد مع الإقفال وإعادة فتح السنة (سنة ← فترات ←
    # قيد): العكس كان يقفل القيد أولًا ثم يطلب قفل السنة في
    # _check_period_open، فإعادة فتح سنة تقفل السنة وتطلب قيد الإقفال
    # تتعارضان في اتجاهين متعاكسين فتنشأ حالة جمود. التواريخ تُقرأ
    # بلا قفل لمعرفة الصفوف المطلوبة، ثم تُقفل السنة والفترات، ثم يُقفل
    # القيد ويُقرأ من جديد قبل الحكم على حالته (عكسان متزامنان كانا
    # يقرآن POSTED معًا فيُنشآن قيدي عكس لأصل واحد).
    # تاريخ العكس قد يصل نصًا من الـAPI: يُطبَّع هنا مرة واحدة، فقيمة
    # غير صالحة ترفع ValueError (٤٠٠ عند الشاشة) لا TypeError لاحقًا في
    # مقارنة نص بتاريخ.
    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date.strip()) if entry_date.strip() else None
    if on_closed_period not in (CLOSED_PERIOD_REJECT, CLOSED_PERIOD_NEXT_OPEN):
        raise ValueError(
            f"قيمة on_closed_period غير معروفة: {on_closed_period!r} — المسموح "
            f"{CLOSED_PERIOD_REJECT!r} (رفض) أو {CLOSED_PERIOD_NEXT_OPEN!r} (نقل لأول فترة مفتوحة)."
        )
    prefetch = JournalEntry.objects.filter(pk=entry.pk).values("entry_date", "reversal_of_id").first()
    if prefetch is None:
        raise ValueError("القيد غير موجود.")
    root_id = entry.pk
    parent_id = prefetch["reversal_of_id"]
    depth = 0
    while parent_id is not None:
        root_id = parent_id
        parent_id = JournalEntry.objects.values_list("reversal_of_id", flat=True).get(pk=root_id)
        depth += 1
    # اقفل الشيك قبل السنة والقيد: التحصيل والارتداد يقفلان الشيك أولًا.
    # الرابط الدائم لا يتغيّر عندما يشير الشيك إلى تحصيل أحدث.
    from cheques.models import Cheque, ChequeClearance

    historical_cheque = ChequeClearance.objects.filter(journal_entry_id=root_id).values("cheque_id")
    cheque = (
        Cheque.objects.select_for_update()
        .filter(Q(journal_entry_id=root_id) | Q(pk__in=historical_cheque))
        .order_by("pk")
        .first()
    )
    # تاريخ العكس المطلوب يدخل قفل الصفوف قبل قفل القيد: قفل فترة بعد قفل
    # القيد يخالف ترتيب الأقفال المعلن (سنة ← فترات ← قيد) ويفتح باب جمود
    # مع الإقفال/إعادة فتح السنة حين يقع تاريخ صريح في شهر آخر.
    requested_reversal_date = entry_date
    if isinstance(requested_reversal_date, str):
        requested_reversal_date = date.fromisoformat(requested_reversal_date)
    if requested_reversal_date is None:
        requested_reversal_date = max(clock_today(), prefetch["entry_date"])
    # مسار النقل الصريح: هدف النقل يُحسب بقرواءة بلا أقفال ويُقفل هو
    # الآخر في نفس النداء — وإلا قُفلت سنة/فترة الهدف بعد قفل القيد،
    # وذلك يخالف ترتيب الأقفال (سنة ← فترات ← قيد).
    shift_target = None
    if on_closed_period == CLOSED_PERIOD_NEXT_OPEN and not period_open_for(entry.company, requested_reversal_date):
        try:
            shift_target = first_open_entry_date(entry.company, max(requested_reversal_date, prefetch["entry_date"]))
        except ValueError:
            shift_target = None
    _lock_period_rows(
        entry.company,
        [prefetch["entry_date"], clock_today(), requested_reversal_date]
        + ([shift_target] if shift_target is not None else []),
    )
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if entry.status != JournalEntry.Status.POSTED:
        raise ValueError("لا يمكن عكس قيد غير مرحّل.")
    # قيد مرحّل وعليه قيد عكس قائم: سبق عكسه ثم أُعيد (عُكس عكسُه). عكسُه
    # الآن هو عكسُ قيد الإعادة، لا إنشاء عكس ثانٍ لنفس الأصل — الثاني
    # يصطدم بقيد التفرد (عكس واحد لكل قيد) وينفجر IntegrityError ويترك
    # المستند (شيك ارتدّ، ثم أُلغي ارتداده، ثم ارتدّ ثانية) معلّقًا.
    existing_reversal = JournalEntry.objects.filter(reversal_of=entry).order_by("-pk").first()
    if existing_reversal is not None:
        undo = (
            JournalEntry.objects.filter(reversal_of=existing_reversal, status=JournalEntry.Status.POSTED)
            .order_by("-pk")
            .first()
        )
        if undo is None:
            raise ValueError("هذا القيد معكوس بالفعل — لا يُعكس مرتين.")
        return reverse_journal(
            undo,
            created_by=created_by,
            entry_date=entry_date,
            confirm_negative_treasury=confirm_negative_treasury,
            _asset_replacement_reversal=_asset_replacement_reversal,
            _document_reversal=_document_reversal,
            # الشيك: ارتداد ثانٍ يمرّ من هنا (عكس قيد الإعادة). إسقاط العَلم
            # كان يُبقي الشيك «محصَّلًا» بعد ارتداده الثاني في الشيكات القديمة
            # غير المربوطة بإيصال/دفعة، لأن _sync_documents_with_reversal
            # يعتمد على العَلم وحده حين لا مستند خزينة يربط القيد.
            _cheque_bounce_reversal=_cheque_bounce_reversal,
            on_closed_period=on_closed_period,
            closed_period_shift_reason=closed_period_shift_reason,
            allow_earlier_than_original=allow_earlier_than_original,
        )
    if depth % 2 == 1 and cheque is not None and cheque.journal_entry_id != root_id:
        raise ValueError("لا يمكن إعادة أثر تحصيل شيك قديم بعد تحصيله مرة أخرى. صحّح التحصيل الحالي من سجل الشيكات.")
    root = entry if root_id == entry.pk else JournalEntry.objects.get(pk=root_id)
    # حركة خزينة تخص مستندًا تشغيليًا (صرف عهدة، مرتجع تسوية عهدة،
    # تسوية/تمويل صندوق نثريات، مستند عملة أجنبية): عكس قيدها من هنا
    # يعكس القيد ويردّ الرصيد ويترك المستند قائمًا، فيُعكس المستند بعدها
    # من شاشته فيُنشأ قبض/صرف مقابل ثانٍ — أي ردّ المبلغ مرتين. كل
    # المستندات تعكس حركتها بحركة مقابلة من شاشتها، لا بـreverse_journal.
    from treasury.services import treasury_transaction_document_screen

    owned_screen = treasury_transaction_document_screen(getattr(root, "treasury_transaction", None))
    # _document_reversal: خدمة إلغاء المستند نفسه تعكس حركته وقيده وهي
    # تُلغي المستند في المعاملة نفسها، فلا يبقى مستند يعكس مرة ثانية.
    if owned_screen is not None and not _document_reversal:
        raise ValueError(
            f"هذا القيد لحركة خزينة ناتجة عن مستند — اعكس المستند من {owned_screen} ليُعكس المستند وحركته وقيده معًا."
        )
    # قيد التسوية اليدوية لإقرار القيمة المضافة يُرحَّل مع تسوية الإقرار:
    # عكسه وحده يترك الإقرار «مسوَّى» بقيد تسوية صافي 1,500 بينما الدفتر
    # صار 1,400. يُعكس مع التسوية من شاشة الإقرار (أو بعكس قيد التسوية).
    if root.source_type == "vat_adjustment" and not _document_reversal:
        raise ValueError(
            "هذا قيد التسوية اليدوية لإقرار القيمة المضافة — لا يُعكس وحده من دفتر اليومية؛ "
            "اعكس تسوية الإقرار من شاشة الإقرار لتعود التسوية والتسوية اليدوية معًا."
        )
    # قيد سداد تسوية خصم المنبع يملكه مستند التسوية: عكسه من اليومية يردّ
    # 2130 ويترك المستند «مسددًا» بمسدَّد لا يقابله قيد، فينفصل المستند عن
    # الأستاذ بلا مسار إعادة سداد. يُلغى السداد من شاشة التسوية.
    if root.source_type == "wht_settlement" and not _document_reversal:
        raise ValueError(
            "هذا قيد سداد تسوية خصم المنبع — لا يُعكس وحده من دفتر اليومية؛ "
            "ألغِ الدفعة من شاشة تسوية خصم المنبع ليعود المستند وحركته وقيده معًا."
        )
    # قيد يملكه مستند (مصروف تسوية عهدة، مصروف صندوق نثريات): عكسه من هنا
    # يلغي أثره في الدفتر ويترك المستند قائمًا، فينفصل المستند عن الأستاذ.
    if not _document_reversal:
        journal_owner_screen = document_owned_journal_screen(root)
        if journal_owner_screen is not None:
            raise ValueError(
                f"هذا القيد يخص مستندًا — اعكس المستند من {journal_owner_screen} ليُعكس المستند وقيده معًا، "
                "لا من دفتر اليومية."
            )
    # قيدا استبدال مكوّن أصل (شراء الجديد وتقاعد القديم) لا يُعكسان
    # منفردين من دفتر اليومية: عكس أحدهما وحده يحرّك حساب الأصل
    # 1400 دون مزامنة سجل الاستبدال وحالتي المكوّنين وتكلفة السجل،
    # فينفصل سجل الأصول عن الأستاذ. يُعكس الاستبدال كاملًا من
    # مساره المخصص، وهو وحده الذي يمرر _asset_replacement_reversal
    # عند عكس قيوده داخليًا. الفحص على جذر سلسلة العكس فيشمل
    # عكس قيد العكس نفسه بعد عكس المستند.
    if not _asset_replacement_reversal and (
        root.asset_replacement_purchases.exists() or root.asset_replacement_retirements.exists()
    ):
        raise ValueError(
            "هذا القيد مرتبط باستبدال مكوّن أصل — لا يمكن عكسه منفردًا من دفتر اليومية؛ "
            "اعكس عملية الاستبدال كاملة من مسارها المخصص في الأصول الثابتة."
        )
    # إعادة تطبيق اعتراف إيراد دفعة مقدمة (عكس قيد العكس) على دفعة
    # معكوسة أصلًا كانت ستخصم من التزام 2140 بلا التزام قائم يقابله
    # (نقدية الدفعة رُدّت عند عكسها) — تُرفض حتى لا ينفصل السجل عن
    # الأستاذ. عكس الاعتراف نفسه (عمق زوجي) مسموح ويُزامَن أدناه.
    recognition_root = getattr(root, "advance_recognition", None)
    allocation_root = getattr(root, "customer_advance_allocation", None)
    refund_txn = getattr(root, "treasury_transaction", None)
    refund_root = getattr(refund_txn, "customer_advance_refund", None) if refund_txn is not None else None
    if recognition_root is not None and depth % 2 == 1:
        from retail.models import CustomerAdvance

        if recognition_root.advance.status == CustomerAdvance.Status.REVERSED:
            raise ValueError("الدفعة المقدمة معكوسة — لا يمكن إعادة تطبيق اعتراف إيراد عليها بعكس قيد العكس.")
    # عكس قيد قبض دفعة مقدمة من اليومية: يُمنع ما دام اعتراف قائم
    # (كان سيزيل التزام 2140 ويبقي الإيراد المعترف به)، ويُزامَن
    # حالة الدفعة أدناه إن لم يوجد اعتراف.
    receipt_txn = getattr(root, "treasury_transaction", None)
    receipt_advance = getattr(receipt_txn, "customer_advance", None) if receipt_txn is not None else None
    if (
        receipt_advance is not None
        and depth % 2 == 0
        and (
            receipt_advance.recognized_amount > 0
            or receipt_advance.allocated_amount > 0
            or receipt_advance.refunded_amount > 0
        )
    ):
        raise ValueError(
            "الدفعة المقدمة مستهلكة (اعتراف إيراد أو تخصيص على فواتير أو رد) — اعكسها أولًا ثم اعكس قيد قبض الدفعة."
        )
    if entry_date is not None:
        reversal_date = entry_date
    else:
        # تاريخ التنفيذ الفعلي لكل عكس (لا تاريخ القيد الأصلي)، ولا يسبق
        # تاريخ الأصل: قيد مؤرخ مستقبلًا (مسموح) عكسه اليوم كان يقع قبل
        # القبض نفسه فيُحسب رصيد الخزينة كما في تاريخ العكس بلا القبض
        # فيُرفض بتحذير رصيد سالب وهمي؛ واعتراف دفعة مقدمة عُكس في
        # يناير لا يُؤرَّخ بتاريخ اعترافه في ديسمبر فيغيّر كشف ديسمبر
        # وميزانه بعد إصدارهما.
        # مصدر «النهاردة» الواحد (core/clock): يحترم TEST_TODAY فتستطيع
        # سيناريوهات الاختبار التاريخية عكس قيودها داخل سنتها.
        reversal_date = max(clock_today(), entry.entry_date)
    # تاريخ العكس مستقبلًا مرفوض: كانت الشاشات لا تستطيع تمرير تاريخ أصلًا،
    # وبعد فتح entry_date في الـendpoints صار بإمكان أي حامل صلاحية عكس أن
    # يؤرّخ قيدًا في سنة لم تأت — وهو ما تمنعه كل مسارات الترحيل الأخرى عبر
    # assert_not_future (core/posting_dates).
    #
    # الاستثناء الداخلي الوحيد: إعادة فتح سنة مالية أُقفلت إقفالًا مبكرًا
    # (نقل نشاط/تصفية). قيد الإقفال مرحّل بتاريخ fiscal_year.end_date، وهو
    # تاريخ مستقبلي في الإقفال المبكر، فلازم أن يقع عكسه في التاريخ نفسه
    # داخل السنة حتى تعود أرصدة 4xxx/5xxx ظاهرة فيها. بلا هذا الاستثناء
    # كانت السنة المقفلة مبكرًا غير قابلة لإعادة الفتح حتى نهاية سنتها.
    # المعامل خاص (_) ولا يمرّره أي مسار خارجي أو endpoint.
    if not _allow_future_date:
        assert_not_future(entry_date, label="تاريخ العكس")
    # تاريخ عكس صريح يسبق تاريخ القيد الأصلي: رفض افتراضي. عكس قيد بتاريخ
    # قبل وقوعه يقلب ترتيب الأثر في الأستاذ (يظهر العكس قبل الأصل) ويُفسد
    # رصيد الخزينة كما في ذلك التاريخ. المسار الذي يحتاجه فعلًا يمرّر
    # allow_earlier_than_original ويسمّي سببه.
    if reversal_date < entry.entry_date and not allow_earlier_than_original:
        raise ValueError(
            f"تاريخ العكس ({fmt_date_ar(reversal_date)}) يسبق تاريخ القيد الأصلي "
            f"({fmt_date_ar(entry.entry_date)}) — لا يمكن ترحيل عكس قيد بتاريخ قبل وقوعه. "
            "اختر تاريخًا مساويًا لتاريخ القيد أو لاحقًا."
        )
    shifted_from = None
    shift_reason = ""
    # إقفال فترة تاريخ العكس: الافتراضي رفض صريح، لا نقل صامت. العكس بلا
    # تاريخ كان ينزلق تلقائيًا لأول يوم مفتوح (بند ١٤: إقفال الشهر الجاري
    # كان يحبس كل عكس)، لكن الانزلاق الصامت كان يُخفي العكس في شهر آخر:
    # عكس فاتورة أو دفعة أو شيك في شهر مقفول يُرحَّل في الشهر التالي بلا
    # إشارة، فلا يتغيّر تقرير الشهر المقفول ويتلوّث تقرير الشهر الذي بعده.
    # فصار النقل اختيارًا معلَنًا: المستدعي يطلبه بـon_closed_period="next_open"
    # ويقول سببه؛ وإلا رُفض العكس برسالة تسمّي التاريخ وتترك للمستخدم
    # القرار: تاريخ داخل فترة مفتوحة، أو فتح الفترة.
    if not period_open_for(entry.company, reversal_date):
        if on_closed_period == CLOSED_PERIOD_REJECT:
            # الرسالة تعطي المستخدم اختيارًا عمليًا: تاريخ داخل الفترة
            # المفتوحة التالية (إن وُجدت)، أو فتح الفترة.
            try:
                suggestion = first_open_entry_date(entry.company, max(reversal_date, entry.entry_date))
            except ValueError:
                suggestion = None
            raise ValueError(
                f"فترة تاريخ العكس ({fmt_date_ar(reversal_date)}) مقفلة — لا يمكن ترحيل عكس داخل فترة مقفلة. "
                + (
                    f"أقرب فترة مفتوحة تبدأ في {fmt_date_ar(suggestion)}: اختر تاريخًا داخلها، "
                    "أو افتح الفترة ثم أعد المحاولة."
                    if suggestion is not None
                    else "افتح الفترة ثم أعد المحاولة."
                )
            )
        shift_reason = (closed_period_shift_reason or "").strip()
        if not shift_reason:
            raise ValueError(
                "نقل تاريخ العكس إلى أول يوم مفتوح يحتاج سببًا مكتوبًا — "
                'مرّر closed_period_shift_reason مع on_closed_period="next_open".'
            )
        # أول يوم مفتوح ≥ (تاريخ العكس المطلوب أو تاريخ الأصل): لا يسبق
        # العكس أصله ولا يقع في فترة مقفلة. النقل يُكتب في وصف قيد العكس
        # بسببه، فيُقرأ في الدفتر لماذا وقع العكس في شهر غير شهر المستند.
        shifted_from = reversal_date
        # الهدف يُحسب هنا مرة ثانية بعد الأقفال (كان حُسب قبلها ليدخل في
        # قفل الصفوف). نافذة ضيقة: لو وقع إقفال بين الحسابين قد يختلف
        # التاريخ عن المقفل — والتحقق النهائي في _check_period_open يرفض
        # أي تاريخ مقفل، فلا يُرحَّل في فترة مقفلة بأي حال.
        reversal_date = first_open_entry_date(entry.company, max(reversal_date, entry.entry_date))
    _check_period_open(entry.company, reversal_date)

    reversed_lines = [
        {
            "account": line.account,
            "debit": line.credit,
            "credit": line.debit,
            "description": line.description,
            # مبالغ العملة الأجنبية تُعكس كما هي (مع الأساسي) حتى يلغي
            # قيد العكس الأصل بالمليم نفسه تمامًا في العملتين.
            "debit_fc": line.credit_fc,
            "credit_fc": line.debit_fc,
            # مركز التكلفة يُنسخ مع السطر حتى يلغي قيد العكس أثره
            # تحليليًا أيضًا (المحصلة صفر في مركز التكلفة نفسه). يُنسخ
            # كما هو بلا فحص النشاط ولا نوع الحساب: القيد الأصلي قد
            # يعود لسنة أُسند فيها مركزًا ثم عُطّل، أو لحساب كان ضمن
            # نطاق التقرير حينها — وقابلية عكسه لا تُسقط بالتقادم.
            "cost_center": line.cost_center,
            "branch": line.branch,
            # طرف السطر يُنسخ معه: العكس يلغي أثر السطر في الدفتر، وطرف
            # السطر جزء من السطر نفسه — قيد عكس بلا طرف كان يفتح فجوة
            # في كشف الطرف لا يقفلها إلا التعبئة اليدوية. يُمرَّر بالمعرّف
            # (لا الكائن) فتُقرأ الأطراف في استعلام واحد داخل الترحيل.
            "customer": line.customer_id,
            "supplier": line.supplier_id,
        }
        for line in entry.lines.all()
    ]
    # قيد قديم غير متوازن (خلل تقريب سبق حارس التقريب في post_journal):
    # عكسه كما هو غير متوازن فيُرفض، فيبقى بلا أي مسار تصحيح. الفرق
    # يُمتص في أكبر سطر ليبقى العكس قابلًا للترحيل وتُصفَّر المحصلة.
    rev_debit = sum((Decimal(str(l["debit"] or 0)) for l in reversed_lines), Decimal("0"))
    rev_credit = sum((Decimal(str(l["credit"] or 0)) for l in reversed_lines), Decimal("0"))
    rounding_note = None
    if rev_debit != rev_credit:
        diff = rev_debit - rev_credit
        # الفرق فرق في العملة الأساسية. يُوضع في أكبر سطر على الجهة
        # الناقصة، ويُفضَّل سطر بلا مبلغ عملة أجنبية: إضافة فرق أساسي
        # إلى مبلغ بعملة أجنبية تكسر علاقة الأساسي بالأجنبي في السطر
        # نفسه وتجعل العكس غير مطابق للأصل في العملتين. وأي امتصاص
        # يُسجَّل في تفاصيل التدقيق بمبلغه وسطره — قيد غير متوازن
        # يُعكس بامتصاص صامت كان يمرّ بلا أثر يُراجَع.
        side = "credit" if diff > 0 else "debit"
        opposite = "debit" if side == "credit" else "credit"
        # السطر المرشح لا يحمل مبلغًا على الجهة المقابلة، وإلا صار مدينًا
        # ودائنًا معًا ورفضه post_journal؛ ويُفضَّل ما لا يحمل مبلغ عملة
        # أجنبية على الجهة المضاف إليها.
        candidates = [
            line for line in reversed_lines if Decimal(str(line[opposite] or 0)) == 0 and not line.get(f"{side}_fc")
        ]
        if not candidates:
            candidates = [line for line in reversed_lines if Decimal(str(line[opposite] or 0)) == 0]
        target = max(candidates or reversed_lines, key=lambda line: Decimal(str(line[side] or 0)))
        before = Decimal(str(target[side] or 0))
        target[side] = before + diff if side == "credit" else before - diff
        rounding_note = {
            "imbalance": str(diff),
            "absorbed_side": side,
            "absorbed_account": getattr(target["account"], "code", str(target["account"])),
            "amount_before": str(before),
            "amount_after": str(target[side]),
            "line_had_foreign_currency": bool(target.get(f"{side}_fc")),
        }
    new_entry = post_journal(
        company=entry.company,
        entry_date=reversal_date,
        # سطر النقل يُكتب **قبل** بيان الأصل لا بعده: post_journal يقصّ
        # البيان عند ٥٠٠ حرف، وبيان أصلي طويل كان يقصّ سطر النقل فيرجع
        # النقل صامتًا كما كان قبل الإصلاح. والسبب محدود الطول ليبقى
        # السطر كاملًا داخل الحد.
        description=(
            (
                f"نُقل تاريخ العكس من {fmt_date_ar(shifted_from)} إلى {fmt_date_ar(reversal_date)} "
                f"لأن الفترة مقفلة: {shift_reason[:180]} — "
                if shifted_from is not None
                else ""
            )
            + f"عكس قيد {entry.number} بتاريخ {fmt_date_ar(entry.entry_date)}: {entry.description}"
        ),
        lines=reversed_lines,
        source_type=entry.source_type,
        source_id=entry.source_id,
        created_by=created_by,
        currency=entry.currency,
        exchange_rate=entry.exchange_rate,
        confirm_negative_treasury=confirm_negative_treasury,
        # عكس إداري (إعادة فتح سنة) يمرّر تأكيد تجاوز الموازنة صراحةً؛
        # بقية مسارات العكس تتركه None فيبقى حاجز الموازنة كما هو.
        confirm_budget_overrun=confirm_budget_overrun,
        branch=entry.branch,
        check_cost_center=False,
        reversal_of=entry,
        # العكس يعيد إنتاج القيد الأصلي: حساب أُوقف بعد ترحيله يبقى
        # قابلًا للعكس (التعطيل يوقف الإسناد الجديد لا التاريخ).
        allow_inactive=True,
    )
    entry.status = JournalEntry.Status.REVERSED
    entry.save(update_fields=["status"])
    # عكس قيد حركة خزينة يردّ رصيد حساب الخزينة التشغيلي في نفس
    # المعاملة. أثر القيد الأصلي مطبَّق حاليًا إن كان عمق القيد في
    # سلسلة العكس زوجيًا (الأصل نفسه، أو عكسُ عكسٍ...)، وملغًى إن
    # كان فرديًا؛ فالعكس يقلب الحالة: قبض مطبَّق يُخصم، وقبض ملغًى
    # يُعاد، والعكس للصرف. بلا هذا يعود الدليل ولا يعود الرصيد
    # فيظهر فرق في المطابقة، وعكسُ العكس يعيد الدليل وحده.
    # كل قيد يُعكس مرة واحدة فقط (حالته تصبح REVERSED) فلا تحديث
    # مكرر من عكسٍ ثانٍ للقيد نفسه.
    transfer = getattr(root, "treasury_transfer", None)
    if transfer is not None:
        from treasury.models import TreasuryAccount, TreasuryTransfer

        locked = {
            account.pk: account
            for account in TreasuryAccount.objects.select_for_update()
            .filter(pk__in=(transfer.from_account_id, transfer.to_account_id))
            .order_by("pk")
        }
        sender = locked[transfer.from_account_id]
        receiver = locked[transfer.to_account_id]
        applied = depth % 2 == 0
        # طرفا التحويل بعملتين مختلفتين ليسا بالمبلغ نفسه (بند ٥٠): المرسل خرج
        # بقيمته الدفترية والمستلم دخل بقيمة سعر التحويل. ردّ مبلغ واحد للطرفين
        # كان يترك فرقًا دائمًا في المطابقة بعد العكس.
        out_amount = transfer.amount
        in_amount = transfer.to_base_amount if transfer.to_base_amount is not None else transfer.amount
        sender.current_balance += out_amount if applied else -out_amount
        sender.save(update_fields=["current_balance"])
        receiver.current_balance += -in_amount if applied else in_amount
        receiver.save(update_fields=["current_balance"])
        transfer.status = TreasuryTransfer.Status.REVERSED if applied else TreasuryTransfer.Status.POSTED
        transfer.reversal_entry = new_entry if applied else None
        transfer.save(update_fields=["status", "reversal_entry"])
    # عكس قيد تحصيل/اعتماد مطالبة تأمين أصل يزامن المطالبة في
    # المعاملة نفسها، سواء جاء من مسارها المخصص أو من المحاسبة
    # العامة: بلا هذا يبقى المحصل محسوبًا رغم عكس أثره في الخزينة.
    # زوجية العمق كالخزينة: عكس الأصل يلغي، وعكس العكس يعيد.
    from assets.models import AssetInsuranceClaim

    collection = root.asset_insurance_collections.first()
    if collection is not None:
        claim = AssetInsuranceClaim.objects.select_for_update().get(pk=collection.claim_id)
        applied = depth % 2 == 0
        collection.reversal_journal = new_entry if applied else None
        collection.save(update_fields=["reversal_journal"])
        claim.collected_amount += -collection.amount if applied else collection.amount
        # الحالة لا تُشتق من مجموع المال: صفر ليس معناه «معتمدة»، ومطالبة
        # مرفوضة أو مسوَّاة كانت تعود APPROVED بمجرد وصول المحصل للصفر.
        # عكس التحصيل يستعيد الحالة المخزّنة قبل التحصيل؛ وإعادة تطبيق
        # التحصيل تلتقط الحالة الحالية كلقطة جديدة ثم تصبح محصّلة.
        if applied:
            if claim.collected_amount <= 0:
                # آخر تحصيل أُعيد: تعود المطالبة لحالتها قبل التحصيل بالحرف
                # (معتمدة أو مسوَّاة أو مرفوضة)، لا «معتمدة» بحكم أن المبلغ صفر.
                if claim.status_before_collection:
                    claim.status = claim.status_before_collection
                    claim.status_before_collection = ""
                else:
                    # بيانات قديمة بلا لقطة: لا تخمين — تُترك الحالة كما هي.
                    logger.warning("عكس تحصيل بلا status_before_collection — حالة المطالبة %s لم تُغيَّر", claim.pk)
            elif claim.status_before_collection in (
                AssetInsuranceClaim.Status.SETTLED_PARTIAL,
                AssetInsuranceClaim.Status.SETTLED_FULL,
            ):
                # التحصيل ما زال قائمًا جزئيًا، لكن المستند **مسوَّى**:
                # تُستعاد حالة التسوية بدل وصف التحصيل، فلا يمحو عكسُ تحصيلٍ
                # أثرَ التسوية. المبلغ المحصل يوصف في التقارير.
                claim.status = claim.status_before_collection
            else:
                # استثناء مقصود لقاعدة «لا حالة من مبلغ»: هنا المبلغ يصف
                # **التحصيلات القائمة نفسها** (عُكس تحصيل من اثنين وما زال
                # هناك تحصيل)، فالحالة تصف واقع التحصيل لا تستنتج حكمًا عن
                # المطالبة. الحالة التي قبل التحصيل محفوظة في اللقطة ولا
                # تُمسّ إلا عند صفر المحصل.
                #
                # وحالة التسوية (SETTLED_PARTIAL/SETTLED_FULL) مستثناة: التحصيل
                # مسموح عليها صراحةً، وهي تصف **المستند** لا التحصيل، فكتابة
                # «محصّلة جزئيًا» فوقها عند عكس تحصيل من اثنين تمحو أثر
                # التسوية حتى يصل المحصل للصفر. تبقى كما هي، والمبلغ يوصف
                # في التقارير.
                claim.status = (
                    AssetInsuranceClaim.Status.COLLECTED
                    if claim.approved_amount is not None and claim.collected_amount >= claim.approved_amount
                    else AssetInsuranceClaim.Status.PARTIALLY_COLLECTED
                )
        else:
            # إعادة تطبيق تحصيل: اللقطة تُحفظ في **أول** تحصيل فقط، وإلا
            # كتبت فوق نفسها عند كل إعادة (تحصيل أ ثم ب ثم عكس ب ثم عكس أ
            # كان يرجع PARTIALLY بدل APPROVED).
            if not claim.status_before_collection:
                claim.status_before_collection = claim.status
            claim.status = (
                AssetInsuranceClaim.Status.COLLECTED
                if claim.approved_amount is not None and claim.collected_amount >= claim.approved_amount
                else AssetInsuranceClaim.Status.PARTIALLY_COLLECTED
            )
        claim.save(update_fields=["collected_amount", "status", "status_before_collection", "updated_at"])
    entitlement_claim = root.asset_insurance_entitlements.first()
    if entitlement_claim is not None:
        claim = AssetInsuranceClaim.objects.select_for_update().get(pk=entitlement_claim.pk)
        applied = depth % 2 == 0
        if applied and claim.collections.filter(reversal_journal__isnull=True).exists():
            raise ValueError("يوجد تحصيل قائم على هذه المطالبة — اعكس التحصيلات أولًا ثم اعكس الاعتماد.")
        claim.approval_reversal_journal = new_entry if applied else None
        claim.status = AssetInsuranceClaim.Status.SUBMITTED if applied else AssetInsuranceClaim.Status.APPROVED
        claim.save(update_fields=["approval_reversal_journal", "status", "updated_at"])
    # عكس قيد استهلاك دفعة مقدمة لمورّد من شاشة القيود يزامن
    # الاستهلاك والدفعة في المعاملة نفسها، وإلا بقي الاستهلاك
    # محسوبًا في كشف المورّد رغم عودة الذمة في الأستاذ. زوجية
    # العمق: عكس الأصل يلغي الاستهلاك، وعكس العكس يعيده.
    consumption = getattr(root, "supplier_advance_consumption", None)
    if consumption is not None:
        from purchasing.models import SupplierAdvance, SupplierAdvanceConsumption

        consumption = SupplierAdvanceConsumption.objects.select_for_update().get(pk=consumption.pk)
        advance = SupplierAdvance.objects.select_for_update().get(pk=consumption.advance_id)
        applied = depth % 2 == 0
        if applied and not consumption.reversed:
            consumption.reversed = True
            advance.consumed_amount -= consumption.amount
        elif not applied and consumption.reversed:
            consumption.reversed = False
            advance.consumed_amount += consumption.amount
        consumption.save(update_fields=["reversed"])
        if advance.status != SupplierAdvance.Status.REVERSED:
            if advance.consumed_amount <= 0:
                advance.status = SupplierAdvance.Status.OPEN
            elif advance.consumed_amount >= advance.amount:
                advance.status = SupplierAdvance.Status.CONSUMED
            else:
                advance.status = SupplierAdvance.Status.PARTIALLY_CONSUMED
        advance.save(update_fields=["consumed_amount", "status"])
    # عكس قيد اعتراف إيراد دفعة مقدمة من عميل من شاشة القيود يزامن
    # الاعتراف والدفعة في المعاملة نفسها، وإلا عاد التزام 2140 في
    # الأستاذ وبقي recognized_amount محسوبًا فتعذّر عكس الدفعة
    # نفسها وتعذّر عكس الاعتراف من مساره (قيده معكوس أصلًا). زوجية
    # العمق كاستهلاك المورّد: عكس الأصل يلغي الاعتراف، وعكس العكس
    # يعيده. الحارس بعلم reversed يجعل أي حالة قديمة غير متزامنة
    # تلتئم عند أول قلب تالٍ بدل مضاعفة المبلغ.
    if recognition_root is not None:
        from retail.models import CustomerAdvance, CustomerAdvanceRecognition

        recognition = CustomerAdvanceRecognition.objects.select_for_update().get(pk=recognition_root.pk)
        cust_advance = CustomerAdvance.objects.select_for_update().get(pk=recognition.advance_id)
        applied = depth % 2 == 0
        if applied and not recognition.reversed:
            recognition.reversed = True
            cust_advance.recognized_amount -= recognition.amount
        elif not applied and recognition.reversed:
            recognition.reversed = False
            cust_advance.recognized_amount += recognition.amount
        recognition.save(update_fields=["reversed"])
        if cust_advance.status != CustomerAdvance.Status.REVERSED:
            from retail.services import _advance_status

            cust_advance.status = _advance_status(cust_advance)
        cust_advance.save(update_fields=["recognized_amount", "status"])
    # عكس قيد تخصيص دفعة مقدمة على فاتورة من اليومية يزامن التخصيص
    # والدفعة في المعاملة نفسها (زوجية العمق: عكس الأصل يلغي، وعكس
    # العكس يعيد)، وإلا عاد التزام 2140 في الأستاذ وبقي allocated_amount
    # محسوبًا فتعذّر تخصيص الدفعة مرة أخرى. عكس تخصيص دفعة معكوسة يُرفض.
    allocation_root = getattr(root, "customer_advance_allocation", None)
    if allocation_root is not None and depth % 2 == 1:
        from retail.models import CustomerAdvance

        if allocation_root.advance.status == CustomerAdvance.Status.REVERSED:
            raise ValueError("الدفعة المقدمة معكوسة — لا يمكن إعادة تطبيق تخصيص عليها بعكس قيد العكس.")
    if allocation_root is not None:
        from retail.models import CustomerAdvance, CustomerAdvanceAllocation
        from retail.services import _advance_status

        allocation = CustomerAdvanceAllocation.objects.select_for_update().get(pk=allocation_root.pk)
        alloc_advance = CustomerAdvance.objects.select_for_update().get(pk=allocation.advance_id)
        applied = depth % 2 == 0
        if applied and not allocation.reversed:
            allocation.reversed = True
            alloc_advance.allocated_amount -= allocation.amount
        elif not applied and allocation.reversed:
            allocation.reversed = False
            alloc_advance.allocated_amount += allocation.amount
        allocation.save(update_fields=["reversed"])
        if alloc_advance.status != CustomerAdvance.Status.REVERSED:
            alloc_advance.status = _advance_status(alloc_advance)
        alloc_advance.save(update_fields=["allocated_amount", "status"])
    # عكس قيد رد من دفعة مقدمة يزامن الرد والدفعة كذلك، وإلا عاد التزام
    # 2140 في الأستاذ وبقي refunded_amount محسوبًا.
    refund_txn = getattr(root, "treasury_transaction", None)
    refund_root = getattr(refund_txn, "customer_advance_refund", None) if refund_txn is not None else None
    if refund_root is not None:
        from retail.models import CustomerAdvance, CustomerAdvanceRefund
        from retail.services import _advance_status

        refund = CustomerAdvanceRefund.objects.select_for_update().get(pk=refund_root.pk)
        refund_advance = CustomerAdvance.objects.select_for_update().get(pk=refund.advance_id)
        applied = depth % 2 == 0
        if applied and not refund.reversed:
            refund.reversed = True
            refund_advance.refunded_amount -= refund.amount
        elif not applied and refund.reversed:
            refund.reversed = False
            refund_advance.refunded_amount += refund.amount
        refund.save(update_fields=["reversed"])
        if refund_advance.status != CustomerAdvance.Status.REVERSED:
            refund_advance.status = _advance_status(refund_advance)
        refund_advance.save(update_fields=["refunded_amount", "status"])
    # عكس قيد قبض الدفعة المقدمة نفسه من اليومية يزامن حالتها:
    # عكس القبض يجعلها REVERSED (لا تبقى OPEN بلا التزام ولا نقدية
    # في الأستاذ)، وعكس العكس يعيدها لحالتها بحسب المعترف به.
    if receipt_advance is not None:
        from retail.models import CustomerAdvance

        locked_advance = CustomerAdvance.objects.select_for_update().get(pk=receipt_advance.pk)
        if depth % 2 == 0:
            locked_advance.status = CustomerAdvance.Status.REVERSED
        else:
            from retail.services import _advance_status

            locked_advance.status = _advance_status(locked_advance)
        locked_advance.save(update_fields=["status"])
    # عكس قيد استبعاد أصل/مكوّن من شاشة القيود يزامن مستند
    # الاستبعاد وحالة الأصل في المعاملة نفسها، وإلا عاد الأستاذ
    # وبقي الأصل DISPOSED خارج الإهلاك. زوجية العمق كالاستهلاك:
    # عكس الأصل يلغي الاستبعاد، وعكس العكس يعيد تطبيقه.
    for disposal in root.asset_disposals.all():
        from assets.services import _sync_disposal_journal_reversal

        _sync_disposal_journal_reversal(
            disposal,
            new_entry,
            applied=depth % 2 == 0,
            user=created_by,
        )
    txn = getattr(root, "treasury_transaction", None)
    if txn is not None:
        from treasury.models import TreasuryAccount, TreasuryTransaction

        locked = TreasuryAccount.objects.select_for_update().get(pk=txn.treasury_account_id)
        applied = depth % 2 == 0
        if txn.kind == TreasuryTransaction.Kind.RECEIPT:
            locked.current_balance += -txn.amount if applied else txn.amount
        else:
            locked.current_balance += txn.amount if applied else -txn.amount
        locked.save(update_fields=["current_balance"])
    # قيد فروق العملة غير المحققة يحرّك رصيد الخزينة التشغيلي مع الدليل
    # (انظر treasury.post_unrealized_fx)؛ فعكسه يردّ نفس الفروق بالمبلغ
    # المحفوظ لكل خزينة، وعكس العكس يعيدها. بلا هذا يعود الدليل وحده
    # فيبقى فرق دائم في شاشة مطابقة الخزينة.
    if root.source_type == "fx_revaluation":
        from treasury.models import TreasuryAccount, TreasuryFxRevaluationAdjustment

        applied = depth % 2 == 0
        for adjustment in TreasuryFxRevaluationAdjustment.objects.filter(entry=root).order_by("treasury_account_id"):
            account = TreasuryAccount.objects.select_for_update(of=("self",)).get(pk=adjustment.treasury_account_id)
            account.current_balance += -adjustment.amount if applied else adjustment.amount
            account.save(update_fields=["current_balance"])
    # القيد الافتتاحي للخزينة: post_treasury_opening يضبط الرصيد
    # التشغيلي على قيمة الافتتاح، فعكسه يجب أن يردّه (وعكس العكس
    # يعيده) وإلا عاد الدليل وبقي الرصيد.
    elif root.source_type == "treasury_opening" and str(root.source_id).isdigit():
        from treasury.models import TreasuryAccount

        account = (
            TreasuryAccount.objects.select_for_update(of=("self",))
            .filter(pk=int(root.source_id), company_id=root.company_id)
            .first()
        )
        if account is not None:
            delta = sum(
                (line.debit - line.credit for line in root.lines.all() if line.account_id == account.account_id),
                Decimal("0"),
            )
            if delta != 0:
                applied = depth % 2 == 0
                account.current_balance += -delta if applied else delta
                account.save(update_fields=["current_balance"])
    # المستندات المرتبطة (إيصال، دفعة، شيك، تسوية إقرار) تتحرك مع القيد
    # في المعاملة نفسها — عكس ناقص يترك الدفاتر متناقضة مع المستندات.
    _sync_documents_with_reversal(
        root,
        applied=depth % 2 == 0,
        reversal_entry=new_entry,
        user=created_by,
        cheque_bounce=_cheque_bounce_reversal,
    )
    log_action(
        user=created_by,
        company=entry.company,
        action="reverse",
        resource_type="journal_entry",
        object_id=entry.pk,
        label=entry.number,
        details={
            "reversed_by": new_entry.number,
            **(
                {
                    "closed_period_shift": {
                        "from": shifted_from.isoformat(),
                        "to": reversal_date.isoformat(),
                        "reason": shift_reason,
                        "on_closed_period": on_closed_period,
                    }
                }
                if shifted_from is not None
                else {}
            ),
            **({"rounding_absorbed": rounding_note} if rounding_note is not None else {}),
        },
    )
    return new_entry


@transaction.atomic
def recompute_period_balances(company, year, month, *, use_stored_opening=False, fiscal_years=None):
    """إعادة حساب الأرصدة الشهرية المخزّنة لحسابات الشركة في شهر معيّن.

    من سطور القيود الفعّالة (نفس اتفاق count both): opening = صافي
    كل ما قبل أول الشهر، وdebit/credit = مجاميع الشهر، وclosing =
    opening + debit − credit. تُحفظ صفوف الحسابات ذات النشاط فقط؛
    ويُحذف صف حساب لم يعد له نشاط في الشهر.
    تعيد عدد الصفوف المحفوظة.

    قفل استشاري على (الشركة، الشهر) قبل القراءة: ترحيلان متزامنان
    في الشهر نفسه يتسلسلان، فالثاني ينتظر التزام الأول ثم يعيد
    الحساب رائيًا قيود الطرفين — بلا القفل كان الثاني يكتب تجميعًا
    لا يرى قيد الأول غير الملتزم فيضيع من الرصيد المخزّن رغم أن
    القيد محفوظ، ويظهر ميزان المراجعة المخزّن بقيمة خاطئة.
    """
    import calendar

    from django.db import connection
    from django.db.models import Sum

    from .models import AccountPeriodBalance

    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [company.pk, year * 100 + month])

    month_start = date(year, month, 1)
    month_end = date(year, month, calendar.monthrange(year, month)[1])
    fiscal_year = (
        company.fiscal_years.filter(start_date__lte=month_start, end_date__gte=month_start).first()
        if fiscal_years is None
        else next((fy for fy in fiscal_years if fy.start_date <= month_start <= fy.end_date), None)
    )

    lines = effective_journal_lines(company)
    opening_by_account = None
    if use_stored_opening:
        # افتتاح الشهر = إقفال الشهر السابق المخزّن (CF-03): بلا
        # تجميع على كل تاريخ الشركة في كل ترحيل. الصفوف المخزّنة
        # تحفظ كل حساب افتتاحه غير صفر، فغياب حساب يعني افتتاحه
        # صفر. إن لم توجد صفوف للشهر السابق أصلًا (بيانات قديمة
        # قبل الأرصدة المخزّنة) نرجع للتجميع الكامل مرة واحدة،
        # وبعده تصبح الصفوف موجودة للشهور التالية.
        prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
        stored_prev = list(
            AccountPeriodBalance.objects.filter(company=company, year=prev_year, month=prev_month).values(
                "account_id", "closing"
            )
        )
        if stored_prev:
            opening_by_account = {row["account_id"]: row["closing"] for row in stored_prev}
        elif not lines.filter(entry__entry_date__lt=month_start).exists():
            opening_by_account = {}
    if opening_by_account is None:
        opening = (
            lines.filter(entry__entry_date__lt=month_start)
            .values("account__id")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        opening_by_account = {
            row["account__id"]: (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0")) for row in opening
        }
    month_rows = (
        lines.filter(entry__entry_date__gte=month_start, entry__entry_date__lte=month_end)
        .values("account__id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    # حسابات بلا حركة في الشهر لكن برصيد افتتاحي غير صفر تُحفظ أيضًا:
    # وإلا اختفى شهر فبراير مثلًا من الميزان المخزّن فعاد الحساب الحي
    # بلا افتتاح، واختلف عن الدفتر العام.
    month_totals = {
        row["account__id"]: (row["debit"] or Decimal("0"), row["credit"] or Decimal("0")) for row in month_rows
    }
    active_ids = set(month_totals) | {
        account_id for account_id, opening_value in opening_by_account.items() if opening_value != 0
    }
    rows = []
    for account_id in sorted(active_ids):
        debit, credit = month_totals.get(account_id, (Decimal("0"), Decimal("0")))
        opening_value = opening_by_account.get(account_id, Decimal("0"))
        rows.append(
            AccountPeriodBalance(
                company=company,
                account_id=account_id,
                year=year,
                month=month,
                fiscal_year=fiscal_year,
                opening=opening_value,
                debit=debit,
                credit=credit,
                closing=opening_value + debit - credit,
            )
        )
    saved = len(rows)
    if rows:
        # كتابة واحدة لصفوف الشهر كلها (INSERT ... ON CONFLICT DO UPDATE) بدل
        # قراءة وكتابة لكل حساب: الحساب الواحد كان يكلّف أربعة استعلامات
        # (قراءة + حفظ + نقطة استرجاع وإطلاقها) والترحيل يمر على عشرات
        # الحسابات. نفس الصفوف ونفس القيم، وقفل الشهر الاستشاري أعلاه
        # يبقى هو ما يتسلسل عليه ترحيلان متزامنان.
        AccountPeriodBalance.objects.bulk_create(
            rows,
            update_conflicts=True,
            unique_fields=["company", "account", "year", "month"],
            update_fields=["fiscal_year", "opening", "debit", "credit", "closing", "computed_at"],
        )
    # حسابات كانت في الشهر ولم يعد لها نشاط — احذف صفها حتى لا يبقى رصيد قديم.
    AccountPeriodBalance.objects.filter(company=company, year=year, month=month).exclude(
        account_id__in=active_ids
    ).delete()
    return saved


def recompute_balances_for_entry(entry, *, fiscal_years=None):
    """تحديث رصيد شهر القيد بعد ترحيله (أو عكسه — قيد العكس يمر من
    post_journal فيُحدَّث شهره هو؛ أما القيد الأصلي فيبقى REVERSED
    داخلًا في الأرصدة فلا يتغيّر شهره).

    ملاحظة: entry_date قد يصل نص ISO (من بيانات JSON في الطلبات)
    لأن Django لا يحوّل النص إلى date في الكائن قبل حفظه — يُحوَّل هنا.
    """
    entry_date = entry.entry_date
    if isinstance(entry_date, str):
        entry_date = date.fromisoformat(entry_date)
    # قيد رجعي يغيّر رصيد الافتتاح المخزّن لكل الشهور التالية: أعد حساب
    # شهر القيد وكل شهر بعده حتى آخر شهر فيه صفوف مخزّنة أو قيود فعّالة،
    # وإلا بقي ميزان فبراير مثلًا برصيد افتتاح قديم بعد قيد يناير.
    from .models import AccountPeriodBalance

    company = entry.company
    # آخر شهر فيه قيد فعّال: من جدول القيود بفهرس (الشركة، الحالة،
    # التاريخ) بدل مسح كل السطور — نفس النتيجة (كل قيد فعّال له سطور).
    latest_date = (
        JournalEntry.objects.filter(company=company, status__in=EFFECTIVE_STATUSES)
        .order_by("-entry_date")
        .values_list("entry_date", flat=True)
        .first()
    )
    latest = (latest_date.year, latest_date.month) if latest_date else None
    stored_latest = (
        AccountPeriodBalance.objects.filter(company=company)
        .values_list("year", "month")
        .order_by("-year", "-month")
        .first()
    )
    last = max(filter(None, [latest, stored_latest]), default=(entry_date.year, entry_date.month))
    year, month = entry_date.year, entry_date.month
    # شهر القيد نفسه يُعاد حسابه كاملًا: حركة الشهر (مدين/دائن) تغيّرت.
    recompute_period_balances(company, year, month, use_stored_opening=True, fiscal_years=fiscal_years)
    # الشهور التالية لا تتغيّر حركتها، بل افتتاحها وختامها فقط — بنفس
    # فرق القيد لكل حساب — فتُحدَّث في خطوة واحدة بدل إعادة حساب كل شهر
    # من سطور القيود (قيد يونيو كان يعيد حساب سبعة شهور).
    _propagate_period_delta(entry, company, (year, month), last, fiscal_years=fiscal_years)


def _months_after(first, last):
    """أزواج (سنة، شهر) بعد first حتى last شاملة."""
    year, month = first
    month += 1
    if month == 13:
        year, month = year + 1, 1
    months = []
    while (year, month) <= last:
        months.append((year, month))
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return months


def _between_months_q(first, last):
    """Q لصفوف الشهور بعد first حتى last شاملة (نطاق متصل)."""
    return (Q(year__gt=first[0]) | Q(year=first[0], month__gt=first[1])) & (
        Q(year__lt=last[0]) | Q(year=last[0], month__lte=last[1])
    )


def _from_months_q(first, last):
    """Q لصفوف الشهور من first حتى last شاملة (نطاق متصل)."""
    return (Q(year__gt=first[0]) | Q(year=first[0], month__gte=first[1])) & (
        Q(year__lt=last[0]) | Q(year=last[0], month__lte=last[1])
    )


def _propagate_period_delta(entry, company, entry_month, last_month, *, fiscal_years=None):
    """توزيع فرق قيد رجعي على أرصدة الشهور التالية في خطوة واحدة.

    افتتاح أي شهر = صافي كل ما قبله (مدين − دائن)، فالقيد المؤرَّخ في
    شهر سابق يغيّر افتتاح كل شهر بعده — وختامه معه — بنفس صافي القيد
    لكل حساب، بينما لا يمسّ حركة الشهر (مدين/دائن). لذلك يكفي تحديث واحد
    على كل الشهور التالية بدل إعادة حساب كل شهر من سطور القيود: نفس
    النتيجة، وتكلفة لا تزيد مع بُعد تاريخ القيد.

    ما ينتجه هذا المسار مطابق لما تنتجه إعادة حساب كل شهر بالترتيب
    (انظر tests_backdated_balance_propagation):

    - الصفوف الموجودة يزيد افتتاحها وختامها بالفرق.
    - حساب ظهر أول مرة في القيد الرجعي (ورصيده كان صفرًا) يحصل على صف في
      كل شهر بعده، افتتاحه = ختامه = الفرق.
    - شهر فارغ لم يُحسب قط (لا صفوف له) يرث رصيد ما قبله كما كانت إعادة
      حسابه ستفعل — وإلا اختفى رصيد قائم من ميزان ذلك الشهر.
    - صف صار كله أصفارًا بعد الفرق يُحذف كما كان يُحذف في إعادة الحساب.

    يعيد عدد الصفوف المنشأة.
    """
    from django.db import connection
    from django.db.models import Case, F, Sum, Value, When
    from django.db.models.fields import DecimalField

    from .models import AccountPeriodBalance

    if entry_month >= last_month:
        return 0
    # صافي القيد لكل حساب: هو نفسه التغيّر في افتتاح كل شهر بعده.
    deltas = {
        row["account_id"]: (row["debit"] or ZERO) - (row["credit"] or ZERO)
        for row in JournalLine.objects.filter(entry=entry)
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    }
    deltas = {account_id: delta for account_id, delta in deltas.items() if delta != ZERO}
    if not deltas:
        return 0

    months = _months_after(entry_month, last_month)
    # نفس قفل (الشركة، الشهر) الذي تأخذه إعادة حساب شهر: ترحيل متزامن في
    # أي شهر من النطاق ينتظرنا بدل أن يكتب تجميعًا لا يرى فرقنا. تُؤخذ
    # الأقفال مرة واحدة وبترتيب تصاعدي ثابت، فلا دورة انتظار بين ترحيلين.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, key) FROM unnest(%s::int[]) AS key ORDER BY key",
            [company.pk, [year * 100 + month for year, month in months]],
        )

    in_range = _between_months_q(entry_month, last_month)
    # صفوف النطاق (مع شهر القيد) في قراءة واحدة: منها نعرف الشهور التي
    # فيها صفوف والشهور الفارغة، وأرصدة ما قبل كل شهر.
    stored = {}
    for row in (
        AccountPeriodBalance.objects.filter(company=company)
        .filter(_from_months_q(entry_month, last_month))
        .values("year", "month", "account_id", "closing")
    ):
        stored.setdefault((row["year"], row["month"]), {})[row["account_id"]] = row["closing"]

    # 1) الصفوف الموجودة: الافتتاح والختام يزيدان بالفرق، وحركة الشهر كما هي.
    delta_case = Case(
        *[When(account_id=account_id, then=Value(delta)) for account_id, delta in deltas.items()],
        output_field=DecimalField(max_digits=15, decimal_places=2),
        default=Value(ZERO),
    )
    AccountPeriodBalance.objects.filter(company=company).filter(in_range).filter(account_id__in=list(deltas)).update(
        opening=F("opening") + delta_case,
        closing=F("closing") + delta_case,
        computed_at=timezone.now(),
    )

    # 2) الصفوف الناقصة: شهر فارغ يرث رصيد ما قبله؛ وحساب غائب عن شهر
    #    محسوب كان رصيده صفرًا فصفه الجديد يبدأ بالفرق وحده.
    years = list(fiscal_years) if fiscal_years is not None else list(company.fiscal_years.all())
    carry = dict(stored.get(entry_month, {}))
    new_rows = []
    for year, month in months:
        month_start = date(year, month, 1)
        fiscal_year = next((fy for fy in years if fy.start_date <= month_start <= fy.end_date), None)
        month_rows = stored.get((year, month))
        if month_rows is None:
            for account_id, balance in carry.items():
                if balance == ZERO:
                    continue
                new_rows.append(
                    AccountPeriodBalance(
                        company=company,
                        account_id=account_id,
                        year=year,
                        month=month,
                        fiscal_year=fiscal_year,
                        opening=balance,
                        debit=ZERO,
                        credit=ZERO,
                        closing=balance,
                    )
                )
            continue
        next_carry = {account_id: closing + deltas.get(account_id, ZERO) for account_id, closing in month_rows.items()}
        for account_id, delta in deltas.items():
            if account_id in month_rows:
                continue
            new_rows.append(
                AccountPeriodBalance(
                    company=company,
                    account_id=account_id,
                    year=year,
                    month=month,
                    fiscal_year=fiscal_year,
                    opening=delta,
                    debit=ZERO,
                    credit=ZERO,
                    closing=delta,
                )
            )
            next_carry[account_id] = delta
        carry = next_carry
    if new_rows:
        AccountPeriodBalance.objects.bulk_create(
            new_rows,
            update_conflicts=True,
            unique_fields=["company", "account", "year", "month"],
            update_fields=["fiscal_year"],
        )
    # 3) صف صار كله أصفارًا بعد الفرق (لا حركة ولا رصيد): إعادة الحساب
    #    كانت ستحذفه، فيُحذف هنا حتى تبقى النتيجة مطابقة بالحرف.
    AccountPeriodBalance.objects.filter(company=company).filter(in_range).filter(
        opening=ZERO, debit=ZERO, credit=ZERO, closing=ZERO
    ).delete()
    return len(new_rows)


def recompute_all_balances(company):
    """إعادة حساب كل الشهور التي فيها قيود فعّالة (تعبئة خلفية / ليلية).
    تعيد (عدد الشهور، عدد الصفوف)."""
    months = (
        effective_journal_lines(company)
        .values_list("entry__entry_date__year", "entry__entry_date__month")
        .distinct()
        .order_by("entry__entry_date__year", "entry__entry_date__month")
    )
    total_rows = 0
    count = 0
    for year, month in months:
        total_rows += recompute_period_balances(company, year, month)
        count += 1
    return count, total_rows


def _month_range(date_from, date_to):
    """شهور النطاق كأزواج (سنة، شهر) — أو None إن لم يكن النطاق
    شهورًا كاملة (من أول شهر إلى آخره).

    تقبل التواريخ ككائنات date أو نصوص ISO (واجهة ميزان المراجعة
    تمرّر نصوصًا من query_params مباشرة)."""
    import calendar
    import datetime

    if isinstance(date_from, str):
        try:
            date_from = datetime.date.fromisoformat(date_from)
        except ValueError:
            return None
    if isinstance(date_to, str):
        try:
            date_to = datetime.date.fromisoformat(date_to)
        except ValueError:
            return None
    if not date_from or not date_to:
        return None
    if date_from.day != 1:
        return None
    if date_to.day != calendar.monthrange(date_to.year, date_to.month)[1]:
        return None
    months = []
    year, month = date_from.year, date_from.month
    while (year, month) <= (date_to.year, date_to.month):
        months.append((year, month))
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def _trial_balance_result(totals_by_account):
    """تشكيل نتيجة ميزان المراجعة بأقسامه الثلاثة.

    لكل حساب: رصيد أول المدة، وحركة الفترة (مدين/دائن)، ورصيد آخر
    المدة. الرصيدان الافتتاحي والختامي موقَّعان (موجب = مدين، سالب =
    دائن) ويُعرضان أيضًا مفككين إلى مدين/دائن حتى تتطابق إجماليات
    كل قسم على حدة. حقول debit/credit/balance وtotals.debit/credit
    القديمة محفوظة بمعناها نفسه (حركة الفترة والرصيد الختامي الموقَّع)
    حتى لا تنكسر التقارير والواجهات القائمة.
    """
    rows = []
    totals = {
        "opening_debit": ZERO,
        "opening_credit": ZERO,
        "movement_debit": ZERO,
        "movement_credit": ZERO,
        "closing_debit": ZERO,
        "closing_credit": ZERO,
    }
    for agg in sorted(totals_by_account.values(), key=lambda a: a["code"]):
        opening = agg["opening"]
        debit = agg["debit"]
        credit = agg["credit"]
        if debit == 0 and credit == 0 and opening == 0:
            continue
        closing = opening + debit - credit
        opening_debit = opening if opening > 0 else ZERO
        opening_credit = -opening if opening < 0 else ZERO
        closing_debit = closing if closing > 0 else ZERO
        closing_credit = -closing if closing < 0 else ZERO
        totals["opening_debit"] += opening_debit
        totals["opening_credit"] += opening_credit
        totals["movement_debit"] += debit
        totals["movement_credit"] += credit
        totals["closing_debit"] += closing_debit
        totals["closing_credit"] += closing_credit
        rows.append(
            {
                "account": agg["account"],
                "code": agg["code"],
                "kind": agg["kind"],
                "opening_balance": opening,
                "opening_debit": opening_debit,
                "opening_credit": opening_credit,
                "debit": debit,
                "credit": credit,
                "movement_debit": debit,
                "movement_credit": credit,
                "balance": closing,
                "closing_balance": closing,
                "closing_debit": closing_debit,
                "closing_credit": closing_credit,
            }
        )
    return {
        "rows": rows,
        "totals": {
            # توافق خلفي: إجمالي حركة الفترة.
            "debit": totals["movement_debit"],
            "credit": totals["movement_credit"],
            **totals,
            "opening": {
                "debit": totals["opening_debit"],
                "credit": totals["opening_credit"],
            },
            "movement": {
                "debit": totals["movement_debit"],
                "credit": totals["movement_credit"],
            },
            "closing": {
                "debit": totals["closing_debit"],
                "credit": totals["closing_credit"],
            },
        },
    }


def _month_has_activity(company, year, month):
    """هل للشهر أي سطر قيد فعّال؟ شهر بلا صفوف مخزّنة وبلا حركة يُتخطى
    بأمان (لا يغيّر افتتاح الشهر المخزّن التالي)، وشهر نشط بلا صفوف
    مخزّنة يعني أن الأرصدة المخزّنة ناقصة فيُرجَع للحساب الحي."""
    import datetime

    start = datetime.date(year, month, 1)
    next_month = datetime.date(year + (month == 12), month % 12 + 1, 1)
    return (
        effective_journal_lines(company).filter(entry__entry_date__gte=start, entry__entry_date__lt=next_month).exists()
    )


def _stored_totals(company, date_from, date_to):
    """ميزان المراجعة من الأرصدة الشهرية المخزّنة — أو None إن كان
    النطاق ليس شهورًا كاملة أو كان أي شهر فيه نشاط بلا صفوف مخزّنة
    (فيُرجَع للحساب الحي)."""
    from .models import AccountPeriodBalance

    months = _month_range(date_from, date_to)
    if not months:
        return None
    months_set = set(months)

    # تجميع: opening من أول شهر فقط، وdebit/credit مجموع كل الشهور.
    # صفوف النطاق كله باستعلام واحد (كان استعلامًا لكل شهر: ٢٤ استعلامًا
    # لتاريخ من ٢٤ شهرًا في كل فتحة لوحة، والعدد يكبر مع عمر الشركة).
    first_year, first_month = months[0]
    last_year, last_month = months[-1]
    stored_rows = AccountPeriodBalance.objects.filter(
        company=company,
        year__gte=first_year,
        year__lte=last_year,
    ).select_related("account")
    by_month = {}
    for row in stored_rows:
        if (row.year, row.month) in months_set:
            by_month.setdefault((row.year, row.month), []).append(row)
    totals = {}
    for idx, (year, month) in enumerate(months):
        stored = by_month.get((year, month), [])
        if not stored:
            # شهر بلا صفوف مخزّنة: شهر ساكن يُتخطى، وافتتاح الحساب يأتي من
            # أول شهر مخزّن له. أما شهر فيه حركة فغياب صفوفه يعني أرصدة
            # ناقصة: حركته غائبة من مجاميع النطاق وافتتاحه غائب من أول
            # شهر مخزّن، فيُرجَع None ليُحسب النطاق حيًا من السطور.
            if _month_has_activity(company, year, month):
                return None
            continue
        for row in stored:
            agg = totals.setdefault(
                row.account_id,
                {
                    "account": row.account.name_ar,
                    "code": row.account.code,
                    "kind": row.account.kind,
                    "opening": Decimal("0"),
                    "debit": Decimal("0"),
                    "credit": Decimal("0"),
                },
            )
            if "opening_set" not in agg:
                # أول شهر مخزّن لهذا الحساب: افتتاحه هو رصيد بداية
                # النطاق (الشهور السابقة بلا صفوف تعني بلا حركة،
                # وإلا رجعنا للحساب الحي أعلاه).
                agg["opening"] = row.opening
                agg["opening_set"] = True
            agg["debit"] += row.debit
            agg["credit"] += row.credit
    # نطاق بلا أي صفوف مخزّنة أصلًا: لا نعرف رصيد افتتاحه (شهر ساكن لم
    # يُحسب له، أو أرصدة ناقصة). إرجاع قاموس فارغ كان يعطي ميزانًا صفريًا
    # يخفي الأرصدة المرحّلة؛ الحساب الحي هو الصحيح في الحالة.
    if not totals:
        return None
    return totals


def _stored_trial_balance(company, date_from, date_to):
    totals = _stored_totals(company, date_from, date_to)
    if totals is None:
        return None
    return _trial_balance_result(totals)


def _stored_history_start(company):
    """أول يوم في أقدم شهر له أرصدة مخزّنة — أو None إن كان قبله حركة
    فعّالة (فلا تصلح الأرصدة المخزّنة لتمثيل «من البداية» بلا فرق)."""
    import datetime

    from .models import AccountPeriodBalance

    earliest = (
        AccountPeriodBalance.objects.filter(company=company)
        .order_by("year", "month")
        .values_list("year", "month")
        .first()
    )
    if earliest is None:
        return None
    year, month = earliest
    start = datetime.date(year, month, 1)
    if effective_journal_lines(company).filter(entry__entry_date__lt=start).exists():
        return None
    return start


def _hybrid_trial_balance(company, date_from, date_to, allow_history=False):
    """نطاق يبدأ أول شهر وينتهي وسط شهر: الأشهر الكاملة من الأرصدة
    المخزّنة + أيام الشهر الأخير الجزئية حيّة (بدل تجميع كل السطور).
    النتيجة نفسها كالحساب الحي؛ يعيد None إن لم تتوفر الأرصدة المخزّنة
    لأي سبب فيرجع المستدعي للحساب الحي الكامل."""
    import calendar
    import datetime

    from django.db.models import Sum

    try:
        d_from = datetime.date.fromisoformat(date_from) if isinstance(date_from, str) else date_from
        d_to = datetime.date.fromisoformat(date_to) if isinstance(date_to, str) else date_to
    except ValueError:
        return None
    from_history = d_from is None
    if from_history and not allow_history:
        # «من البداية» من الأرصدة المخزّنة يحتاج قراءتين إضافيتين (أقدم شهر،
        # وفحص حركة قبله). يُفعَّل حيث يستحق (لوحة التحكم) لا لكل مستدعٍ:
        # تقارير لها ميزانية استعلامات محسوبة كانت تدفع الثمن بلا فائدة.
        return None
    if d_from is None:
        # «من بداية التاريخ حتى تاريخ»: تبدأ من أقدم شهر مخزّن بشرط ألا
        # تكون هناك حركة قبله. الأرصدة المخزّنة تُحسب من كل السطور، فحركة
        # سابقة لأول شهر مخزّن تدخل افتتاحه؛ أما الحساب الحي بلا تاريخ بداية
        # فيضعها في debit/credit — فرق في عمودَي الحركة. مع وجود حركة قبل
        # أول شهر مخزّن نرجع للحساب الحي كما هي القاعدة.
        d_from = _stored_history_start(company)
    if not d_from or not d_to or d_from.day != 1 or d_to < d_from:
        return None
    if d_to.day == calendar.monthrange(d_to.year, d_to.month)[1]:
        return None
    part_start = d_to.replace(day=1)
    if part_start <= d_from:
        return None
    totals = _stored_totals(company, d_from, part_start - datetime.timedelta(days=1))
    if totals is None:
        return None
    rows = (
        effective_journal_lines(company)
        .filter(entry__entry_date__gte=part_start, entry__entry_date__lte=d_to)
        .values("account__id", "account__code", "account__name_ar", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    for row in rows:
        agg = totals.setdefault(
            row["account__id"],
            {
                "account": row["account__name_ar"],
                "code": row["account__code"],
                "kind": row["account__kind"],
                "opening": Decimal("0"),
                "debit": Decimal("0"),
                "credit": Decimal("0"),
            },
        )
        agg["debit"] += row["debit"] or Decimal("0")
        agg["credit"] += row["credit"] or Decimal("0")
    if from_history:
        # نفس تنسيق الحساب الحي تمامًا: الصفر غير المقيس يُعرض «0» لا
        # «0.00»، والأرصدة المخزّنة تُرجع أصفارًا بخانتين. القيم متساوية
        # لكن الشاشة تعرض النص كما هو، فلا نغيّر شكلها.
        for agg in totals.values():
            for key in ("opening", "debit", "credit"):
                if agg[key] == 0:
                    agg[key] = Decimal("0")
    return _trial_balance_result(totals)


def trial_balance(
    company: Company,
    date_from=None,
    date_to=None,
    exclude_closing=False,
    branch=None,
    with_opening=True,
    prefer_stored_history=False,
):
    """ميزان المراجعة: رصيد أول المدة وحركة الفترة ورصيد آخر المدة
    لكل حساب من القيود الفعّالة (مرحّلة + معكوسة يلغيها قيد العكس؛
    المسودة مستبعدة)، بإجماليات مدين/دائن متطابقة لكل قسم.

    إن كان النطاق شهرًا كاملًا (أو شهورًا كاملة) وكانت الأرصدة
    الشهرية المخزّنة مكتملة لذلك النطاق، تُستخدم هي بدل الحساب الحي؛
    وإلا يُحسب حيًا من السطور كالمعتاد.

    branch: فرع واحد فقط — قيود بلا فرع (قديمة/يدوية) لا تدخل
    ميزان فرع واحد، فتظهر في «كل الفروع» فقط. مع فرع تُحسب حيًا
    دائمًا لأن الأرصدة المخزّنة على مستوى الشركة لا الفرع.

    prefer_stored_history: «من البداية حتى تاريخ» تُقرأ من الأرصدة الشهرية
    المخزّنة بدل تجميع الدفتر كله (لوحة التحكم). يحتاج قراءتين إضافيتين
    صغيرتين، فلا يُفعَّل إلا حيث يستحق.

    with_opening=False: لا تُحسب أرصدة أول المدة (تجميع كل السطور قبل
    تاريخ البداية). قائمة الدخل تقرأ حركة الفترة وحدها ولا تقرأ
    «opening» أصلًا، فحسابه كان قراءةً كاملة للدفتر تُهمَل — وهذا هو
    الفرق الذي كان يجعل قائمة دخل يوم واحد تكلّف ثانية كاملة.

    exclude_closing: استبعاد قيود الإقفال (source_type="closing" —
    وقيد عكس الإقفال يحمل المصدر نفسه فيُستبعد معه)؛ لقائمة الدخل
    فقط، فالإقفال يصفّر الإيرادات والمصروفات داخل الفترة وإلا ظهرت
    القائمة صفرًا بعد الإقفال. ميزان المراجعة والميزانية يحتفظان
    بقيود الإقفال (3200). مع الاستبعاد يُحسب حيًا دائمًا لأن
    الأرصدة المخزّنة تشمل الإقفال.
    """
    from django.db.models import Sum

    stored = None if (exclude_closing or branch is not None) else _stored_trial_balance(company, date_from, date_to)
    if stored is not None:
        return stored
    if not (exclude_closing or branch is not None):
        hybrid = _hybrid_trial_balance(company, date_from, date_to, allow_history=prefer_stored_history)
        if hybrid is not None:
            return hybrid

    base = effective_journal_lines(company)
    if branch is not None:
        base = base.filter(branch_line_q(branch))
    if exclude_closing:
        base = base.exclude(entry__source_type="closing")
    lines = base
    if date_from:
        lines = lines.filter(entry__entry_date__gte=date_from)
    if date_to:
        lines = lines.filter(entry__entry_date__lte=date_to)
    grouped = lines.values("account__id", "account__code", "account__name_ar", "account__kind").annotate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    totals_by_account = {}
    for row in grouped:
        totals_by_account[row["account__id"]] = {
            "account": row["account__name_ar"],
            "code": row["account__code"],
            "kind": row["account__kind"],
            "opening": Decimal("0"),
            "debit": row["debit"] or Decimal("0"),
            "credit": row["credit"] or Decimal("0"),
        }
    if date_from and with_opening:
        # الرصيد تراكمي كالمسار المخزّن: افتتاحي حتى بداية الفترة
        # (بنفس فلتري الفرع واستبعاد الإقفال) + حركة الفترة، وإلا
        # اختلف رصيد الحساب باختلاف المسار (110,000 أو 10,000).
        opening_rows = (
            base.filter(entry__entry_date__lt=date_from)
            .values("account__id", "account__code", "account__name_ar", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        for row in opening_rows:
            agg = totals_by_account.setdefault(
                row["account__id"],
                {
                    "account": row["account__name_ar"],
                    "code": row["account__code"],
                    "kind": row["account__kind"],
                    "opening": Decimal("0"),
                    "debit": Decimal("0"),
                    "credit": Decimal("0"),
                },
            )
            agg["opening"] = (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))
    return _trial_balance_result(totals_by_account)


def _recurring_occurrences(template, *, until):
    import datetime as _dt

    from .models import RecurringJournalTemplate

    """تواريخ الاستحقاق للقالب من بدايته إلى تاريخ (شاملًا)، بلا تكرار.

    الشهري: يوم الشهر المحدد (أو يوم البداية)، وإن لم يوجد ذلك اليوم في
    الشهر يُستخدم آخر يوم فيه — قالب يوم ٣١ لا يختفي في فبراير.
    الأسبوعي: يوم الأسبوع المحدد (أو يوم البداية).
    """
    import calendar as _calendar

    start = template.start_date
    end = min(until, template.end_date) if template.end_date else until
    if end < start:
        return []
    dates = []
    if template.frequency == RecurringJournalTemplate.Frequency.WEEKLY:
        target = template.weekday if template.weekday is not None else start.weekday()
        cursor = start
        while cursor.weekday() != target:
            cursor += _dt.timedelta(days=1)
        while cursor <= end:
            dates.append(cursor)
            cursor += _dt.timedelta(days=7)
    else:
        day = template.day_of_month or start.day
        year, month = start.year, start.month
        while True:
            last = _calendar.monthrange(year, month)[1]
            candidate = _dt.date(year, month, min(day, last))
            if candidate > end:
                break
            if candidate >= start:
                dates.append(candidate)
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return dates


def generate_recurring_journals(*, today=None, company=None, template_ids=None, dry_run=False):
    """توليد قيود القوالب المتكررة المستحقة حتى تاريخ (ه١).

    يعيد قائمة بما أُنشئ (أو ما كان سيُنشأ في المعاينة) وبما تُخطّي وسببه.
    التوليد لا يكرر: `source_id` يحمل القالب والتاريخ، فيُتجاهل المستحق
    الذي وُلّد قبل ذلك مهما تكرر التشغيل.
    """
    from .models import JournalEntry, RecurringJournalTemplate

    day = today or timezone.localdate()
    templates = RecurringJournalTemplate.objects.filter(is_active=True).select_related("company", "branch")
    if company is not None:
        templates = templates.filter(company=company)
    if template_ids:
        templates = templates.filter(pk__in=template_ids)

    created, skipped = [], []
    for template in templates:
        lines = list(template.lines.select_related("account"))
        debit = sum((line.amount for line in lines if line.side == line.Side.DEBIT), Decimal("0"))
        credit = sum((line.amount for line in lines if line.side == line.Side.CREDIT), Decimal("0"))
        if not lines or debit != credit or debit <= 0:
            skipped.append(
                {
                    "template": template.pk,
                    "name": template.name,
                    "reason": "البنود غير متوازنة أو بلا مبالغ — لا يُولَّد قيد غير متوازن.",
                }
            )
            continue
        for due in _recurring_occurrences(template, until=day):
            source_id = f"{template.pk}:{due.isoformat()}"
            if JournalEntry.objects.filter(
                company=template.company, source_type="recurring_template", source_id=source_id
            ).exists():
                continue
            if dry_run:
                created.append({"template": template.pk, "name": template.name, "date": due.isoformat()})
                continue
            entry = post_journal(
                company=template.company,
                branch=template.branch,
                entry_date=due,
                description=template.description or template.name,
                lines=[
                    {
                        "account": line.account,
                        "debit": line.amount if line.side == line.Side.DEBIT else Decimal("0"),
                        "credit": line.amount if line.side == line.Side.CREDIT else Decimal("0"),
                        "description": line.note,
                    }
                    for line in lines
                ],
                source_type="recurring_template",
                source_id=source_id,
                as_draft=not template.auto_post,
                created_by=template.created_by,
            )
            template.last_generated_on = due
            template.save(update_fields=["last_generated_on"])
            created.append(
                {
                    "template": template.pk,
                    "name": template.name,
                    "date": due.isoformat(),
                    "entry": entry.pk,
                    "number": entry.number,
                    "status": entry.status,
                }
            )
    return {"created": created, "skipped": skipped}
