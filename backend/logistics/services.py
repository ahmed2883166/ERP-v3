"""خدمات وساطة النقل: بوالص، فوترة شركات، تسويات أصحاب عربيات.

الحساب الدقيق لكل بوليصة (قبل الضريبة):
- SPREAD: الربح = سعر الشركة − سعر صاحب العربية؛ مستحق صاحب العربية
  الأساسي = سعر صاحب العربية.
- COMMISSION: العمولة = سعر صاحب العربية الإجمالي × النسبة؛ سعر الشركة
  الأساسي يجب أن يساوي سعر صاحب العربية الإجمالي؛ مستحق صاحب العربية
  الأساسي = سعر صاحب العربية − العمولة؛ الربح = العمولة.
- مصروف على الشركة: يُضاف لفاتورة الشركة ويُمرر لصاحب العربية.
- مصروف علينا: يُدفع لصاحب العربية وينقص الربح.
- مصروف على صاحب العربية دفعه هو: تخفيض تكلفة الرحلة لا خصم مستحق
  فقط — التكلفة الصافية هي ما ندفعه له فعلًا، والربح يزيد به، ويُثبت
  ذلك عند التسليم لا عند التسوية حتى يقع في شهر الرحلة نفسه.
- مصروف على صاحب العربية دفعناه نحن: يخرج من الخزينة على التكلفة،
  ويُسترد من مستحقه عند التسوية فيُخفَّض به المصروف المسجل.
لذلك: إجمالي الشركة قبل الضريبة = مستحق صاحب العربية قبل خصومات
التسوية + الربح، بلا ازدواج.

القيود:
- تسليم البوليصة: الإيراد يُعترف به عند التسليم لا عند الفاتورة:
  مدين حساب تكلفة النقل / دائن 2000 مستحق صاحب العربية بإجمالي
  مستحقه قبل خصومات التسوية، ومعه مدين حساب الذمم غير المفوترة /
  دائن حساب الإيراد غير المفوتر بإجمالي الشركة قبل الضريبة، فيظهر
  مجمل الربح في شهر التسليم. الحسابات الثلاثة مربوطة بشركة
  (AccountingSettings) لا محفورة هنا، وغياب الربط يوقف التسليم
  برسالة تسمّي الحساب الناقص.
- ترحيل فاتورة الشركة: القيد العادي (1100 / 4000 / 2100) وعليه عكس
  قيد الإيراد غير المفوتر، فلا يتكرر الإيراد ولا التكلفة.
- بوالص قديمة (قبل هذا التغيير) قيد تسليمها على 1220: تبقى تكلفتها
  مؤجلة حتى فوترتها كما كانت.
- إضافات على صاحب العربية دفعناها نحن: مدين 6100 / دائن 2120 عند
  التسليم (مصروف مستحق)، وعند التسوية يُخصم الاسترداد من 6100 لا
  يُسجل إيرادًا في 4200.
- ترحيل فاتورة الشركة عبر retail: مدين 1100 / دائن 4000 (+ ضريبة
  2100 إن وجدت)، ومعه مدين 6100 / دائن 1220 مرة واحدة لكل بوليصة.
- التسوية: مدين 2000 مقابل تأمين/ادخار 2320 (التزام)، عهد سائقين 1170،
  دفعات مقدمة 1180، مطالبات لصالح الشركة 2120 أو تعويض لنا 4200،
  وصافي نقدي من الخزينة مقابل 2000.
- عهدة السائق: مدين 1170 / دائن الخزينة. الدفعة المقدمة: مدين 1180.
- صرف التأمين/الادخار: مدين 2320 / دائن الخزينة.
"""

import calendar
import datetime
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import (
    accounting_settings,
    accrued_expense_account,
    bank_income_account,
    branch_line_q,
    customer_control_account,
    driver_custody_account,
    deferred_transport_cost_account,
    effective_journal_lines,
    first_open_entry_date,
    journal_entry_is_effective,
    linked_account,
    linked_account_code,
    owner_advance_account,
    owner_insurance_account,
    owner_savings_account,
    period_open_for,
    post_journal,
    reverse_journal,
    transport_cost_account,
)
from audit.services import log_action
from core.clock import today as clock_today
from core.dates_ar import fmt_date_ar
from core.numbering import assert_not_before_last_numbered, assign_number, display_number
from core.posting_dates import assert_not_future
from core.permissions import assert_treasury_in_branch
from core.services import assert_not_self_approval, next_number
from retail.models import Product, SalesInvoice, SalesReturn
from retail.serializers import SalesInvoiceSerializer
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import (
    CustodyAdvanceRefund,
    DriverCustody,
    InsuranceRelease,
    OwnerAdvance,
    OwnerAgreement,
    OwnerProfile,
    OwnerClaim,
    OwnerClaimSettlement,
    OwnerSettlement,
    OwnerSettlementLine,
    RoutePrice,
    SettlementDeduction,
    ShipperProfile,
    TransportInvoiceAdjustment,
    TransportInvoiceAdjustmentItem,
    Trip,
    TripExpense,
    Vehicle,
    Waybill,
    WaybillExtraCharge,
)

ZERO = Decimal("0")
CENT = Decimal("0.01")


def money(value) -> Decimal:
    """مبلغ عشري — ورفض مفهوم (ValueError ⇒ 400) للمدخل غير الرقمي.

    Decimal("ألف") يرمي InvalidOperation، وهي ليست ValueError فلا
    يلتقطها غلاف الواجهات، فيصل الرد 500 على مبلغ مكتوب بالحروف.
    """
    try:
        return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"مبلغ غير صالح: {value!r} — اكتب رقمًا.") from exc


class NegativeProfitConfirmationRequired(Exception):
    """تحذير: تسليم بوليصة بربح سالب يحتاج تأكيدًا صريحًا.

    ليس منعًا نهائيًا: بلا تأكيد يتوقف التسليم برد 409 بكود
    ``negative_profit_confirmation_required`` (الواجهة تطلب تأكيد المستخدم
    وتعيد الطلب نفسه بعلم التأكيد)، وبالتأكيد يمرّ التسليم ويُسجَّل المؤكِّد
    والمبلغ في التدقيق — فلا ربح سالب يمرّ صامتًا.
    """

    code = "negative_profit_confirmation_required"

    def __init__(self, warnings):
        self.warnings = warnings
        parts = [
            f"بوليصة {w['waybill']}: الربح {w['profit']} "
            f"(إجمالي الشركة {w['client_total']} ومستحق صاحب العربية {w['owner_gross']})"
            for w in warnings
        ]
        super().__init__("تسليم بربح سالب يحتاج تأكيدًا صريحًا — " + "؛ ".join(parts) + ".")


def _log(actor, company, action, resource, obj, label, details=None):
    log_action(
        user=actor,
        company=company,
        action=action,
        resource_type=resource,
        object_id=obj.pk,
        label=label,
        details=details or {},
    )


def _pick_route_price(qs, vehicle_type):
    """أحدث سعر ساري من مجموعة: النوع المطابق يسبق السعر العام."""
    if vehicle_type:
        exact = qs.filter(vehicle_type__iexact=vehicle_type.strip()).order_by("-effective_from", "-id").first()
        if exact:
            return exact
        return qs.filter(vehicle_type="").order_by("-effective_from", "-id").first()
    return qs.order_by("-effective_from", "-id").first()


def lookup_route_price(*, company, shipper, origin, destination, vehicle_type="", on_date=None, branch=None):
    """أحدث سعر خط ساري لشركة بعينها.

    الفرع يحكم الاختيار: سعر الفرع نفسه يسبق السعر العام (بلا فرع)، وإلا
    كان أحدث سعر لفرع آخر يغيّر تسعير بوليصة فرع لا يخصّه. بلا branch
    (بحث عام) يبقى السلوك كما كان: أي فرع.
    """
    on_date = on_date or clock_today()
    qs = RoutePrice.objects.filter(
        company=company,
        shipper=shipper,
        origin__iexact=(origin or "").strip(),
        destination__iexact=(destination or "").strip(),
        is_active=True,
        effective_from__lte=on_date,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=on_date))
    if branch is not None:
        own = _pick_route_price(qs.filter(branch=branch), vehicle_type)
        if own is not None:
            return own
        return _pick_route_price(qs.filter(branch__isnull=True), vehicle_type)
    return _pick_route_price(qs, vehicle_type)


def extra_totals(waybill) -> dict:
    totals = {"CLIENT": ZERO, "OWNER": ZERO, "USER": ZERO}
    charges = waybill.extra_charges.all() if waybill.pk else []
    for charge in charges:
        totals[charge.bearer] += money(charge.amount)
    return totals


def compute_waybill_amounts(waybill) -> dict:
    """حساب الربح/العمولة/المستحق والتحقق من عدم الازدواج."""
    client_price = money(waybill.client_price)
    owner_price = money(waybill.owner_price)
    if client_price < 0 or owner_price < 0:
        raise ValueError("الأسعار لا يمكن أن تكون سالبة.")
    extras = extra_totals(waybill)
    if waybill.pricing_mode == Waybill.PricingMode.COMMISSION:
        rate = Decimal(str(waybill.commission_rate or "0"))
        if rate <= 0 or rate > 100:
            raise ValueError("نسبة العمولة يجب أن تكون أكبر من صفر وحتى 100%.")
        if client_price != owner_price:
            raise ValueError(
                "في وضع العمولة سعر الشركة الأساسي يجب أن يساوي سعر صاحب العربية الإجمالي؛ "
                "إن اختلفا استخدم وضع فرق السعر حتى لا تُحسب العمولة والفرق معًا."
            )
        commission = money(owner_price * rate / Decimal("100"))
        base_entitlement = money(owner_price - commission)
        profit = commission
    else:
        commission = ZERO
        base_entitlement = owner_price
        profit = money(client_price - owner_price)
    # مصروف علينا يُدفع لصاحب العربية وينقص الربح.
    profit = money(profit - extras["USER"])
    owner_gross = money(base_entitlement + extras["CLIENT"] + extras["USER"])
    client_total = money(client_price + extras["CLIENT"])
    # مصروف على صاحب العربية دفعه هو بنفسه: لا يمر على خزينتنا ولا يدخل
    # مستحقه، فيُخفَّض به ما ندفعه له فعلًا — تخفيض تكلفة الرحلة لا خصم
    # مستحق فقط. الدفتر يفعل ذلك (دائن حساب التكلفة عند التسوية)، فحساب
    # الربح هنا يجب أن يطابقه من لحظة التسليم لا أن يخالفه حتى التسوية.
    owner_paid_extras = money(
        sum(
            (
                money(charge.amount)
                for charge in (waybill.extra_charges.all() if waybill.pk else [])
                if charge.bearer == WaybillExtraCharge.Bearer.OWNER and charge.paid_by != "USER"
            ),
            ZERO,
        )
    )
    profit = money(profit + owner_paid_extras)
    if client_total != money(owner_gross + profit - owner_paid_extras):
        raise ValueError("حساب البوليصة غير متوازن: إجمالي الشركة لا يساوي مستحق صاحب العربية + الربح.")
    additions_subtotal = money(extras["CLIENT"] + extras["OWNER"] + extras["USER"])
    return {
        "additions_subtotal": additions_subtotal,
        "grand_total": client_total,
        "commission_amount": commission,
        "profit_amount": profit,
        "base_entitlement": base_entitlement,
        "owner_gross": owner_gross,
        "client_total": client_total,
        "owner_paid_extras": owner_paid_extras,
        "net_owner_entitlement": money(owner_gross - owner_paid_extras),
        "extras": extras,
    }


def effective_owner_agreement(company, owner, day):
    """اتفاق صاحب العربية الساري في يوم معين — الأحدث بدايةً إن تعدّد.

    الاتفاق مؤرخ: احتجاز البوليصة يُقرأ من الاتفاق الساري في تاريخ البوليصة
    نفسه، لا من بطاقة واحدة تتغيّر فتغيّر احتجاز بوالص قديمة.
    """
    if owner is None:
        return None
    return (
        OwnerAgreement.objects.filter(company=company, owner=owner, is_active=True)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=day))
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=day))
        .order_by("-valid_from", "-pk")
        .first()
    )


def assert_no_overlapping_owner_agreement(company, owner, *, valid_from, valid_to, exclude_pk=None):
    """اتفاقان نشطان لفترتين متداخلتين لنفس صاحب العربية: مرفوض.

    التداخل يعني أن البوليصة الواحدة تقع في اتفاقين، فأي منهما يُحتسب؟
    نسبة تُخصم من مستحق صاحب العربية لا تُترك للترجيح: يُرفض الحفظ
    برسالة تسمّي الاتفاق المتعارض وفترته، وتُعدّل إحدى الفترتين.
    الطرف الفارغ مفتوح، فاتفاق بلا تاريخ بداية يتداخل مع كل ما يسبقه
    والعكس صحيح.
    """
    if owner is None:
        return
    candidate = OwnerAgreement(valid_from=valid_from, valid_to=valid_to)
    qs = OwnerAgreement.objects.filter(company=company, owner=owner, is_active=True)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    for other in qs:
        if candidate.periods_overlap(other):
            start = other.valid_from or "البداية"
            end = other.valid_to or "مفتوح"
            raise ValueError(
                f"يوجد اتفاق نشط لنفس صاحب العربية في فترة متداخلة ({start} — {end}) — "
                "لا يُسمح بأكثر من اتفاق نشط في الفترة نفسها. أنهِ الاتفاق القائم بتحديد «ساري حتى» "
                "قبل بداية الاتفاق الجديد، أو عدّل فترته."
            )


def owner_profile_for(company, owner):
    """ملف صاحب العربية إن وُجد — العضوية والنسب تعيش هناك لا على المورّد."""
    if owner is None or company is None:
        return None
    return OwnerProfile.objects.filter(company=company, owner=owner).first()


def assert_owner_not_frozen(company, owner, day, *, document="بوليصة"):
    """تاريخ التجميد سقف: لا مستند نقل جديد بتاريخ لاحق له.

    المنع عند إدخال المستند نفسه لا عند صرفه: صاحب العربية المتجمّد لا
    تُفتح له بوليصة ولا استمارة صرف بتاريخ بعد التجميد، وما قبل التجميد
    يبقى مستحقًا يُصفّى بعضويته العادية. الحارس هنا واحد لكل المسارات
    (الواجهة والخدمات) حتى لا يعتمد على شاشة واحدة تنساه.
    """
    profile = owner_profile_for(company, owner)
    if profile is None or not profile.is_frozen_on(day):
        return
    raise ValueError(
        f"عضوية صاحب العربية متجمّدة من {profile.freeze_date:%Y-%m-%d} — "
        f"لا يُسمح بإصدار {document} بتاريخ {day:%Y-%m-%d} أو بعده. "
        "المستحقات السابقة لتاريخ التجميد تُصفّى عادي."
    )


def refresh_waybill_snapshots(waybill, *, apply_agreement=True):
    """تحديث المندوب والربح والاحتجاز قبل التسليم/التسوية."""
    # التجميد يُفحص بتاريخ البوليصة نفسه لا بتاريخ اليوم: بوليصة قديمة
    # تُعدَّل ملاحظاتها اليوم تبقى مشروعة لأن تاريخها قبل السقف.
    assert_owner_not_frozen(waybill.company, waybill.owner, waybill.pickup_date or clock_today())
    # نسبة العمولة الافتراضية من الطرف حسب نوع عضويته. تُنسخ على البوليصة
    # الآن (commission_rate حقل محفوظ) فلا تغيّر نسبة الطرف لاحقًا بوالص
    # صادرة. النسبة المرسلة صراحةً من الشاشة تبقى كما هي.
    if waybill.pricing_mode == Waybill.PricingMode.COMMISSION and not waybill.commission_rate:
        profile = owner_profile_for(waybill.company, waybill.owner)
        if profile is not None and profile.effective_commission_rate:
            waybill.commission_rate = profile.effective_commission_rate
    if waybill.delegate_id is None:
        profile = ShipperProfile.objects.filter(company=waybill.company, customer=waybill.shipper).first()
        if profile and profile.delegate_id:
            waybill.delegate = profile.delegate
    if waybill.delegate_id:
        waybill.delegate_name = waybill.delegate.full_name_ar
    amounts = compute_waybill_amounts(waybill)
    waybill.commission_amount = amounts["commission_amount"]
    waybill.profit_amount = amounts["profit_amount"]
    if apply_agreement and waybill.settlement_id is None:
        # الاحتجاز من الاتفاق الساري في تاريخ البوليصة (أو اليوم إن لم يُسجّل
        # تاريخ بعد) — اتفاق سابق انتهى لا يحتجز بوالص اليوم، واتفاق لاحق
        # لا يحتجز بوالص سابقة.
        agreement = effective_owner_agreement(waybill.company, waybill.owner, waybill.pickup_date or clock_today())
        if agreement:
            waybill.withholding_type = agreement.withholding_type
            waybill.withholding_rate = agreement.withholding_rate
            if agreement.withholding_type == OwnerAgreement.WithholdingType.NONE:
                waybill.withholding_amount = ZERO
            elif agreement.withholding_fixed > 0:
                waybill.withholding_amount = money(agreement.withholding_fixed)
            else:
                waybill.withholding_amount = money(amounts["owner_gross"] * agreement.withholding_rate / Decimal("100"))
        else:
            waybill.withholding_type = OwnerAgreement.WithholdingType.NONE
            waybill.withholding_rate = ZERO
            waybill.withholding_amount = ZERO
    if waybill.withholding_amount > amounts["owner_gross"]:
        raise ValueError("مبلغ التأمين/الادخار المحتجَز أكبر من مستحق صاحب العربية.")
    return amounts


def next_waybill_number(company) -> str:
    return next_number(company, "waybill_counter", "WB")


def next_settlement_number(company) -> str:
    return next_number(company, "owner_settlement_counter", "OS")


@transaction.atomic
def transition_waybill(
    waybill_id,
    target,
    *,
    company,
    actor=None,
    delivery_date=None,
    treasury_account=None,
    # None = اقرأ التأكيد من الطلب (الترويسة X-Confirm-Negative-Treasury أو
    # حقل الجسم) عبر الوسيط. False الصريحة كانت تلغي مسار الترويسة، فيصير
    # مسار التسليم وحده غير متسق مع كل مسارات الصرف (BUG-L027).
    confirm_negative_treasury=None,
    confirm_negative_profit=False,
):
    waybill = (
        Waybill.objects.select_for_update(of=("self",))
        .select_related("company", "shipper", "owner")
        .get(pk=waybill_id, company=company)
    )
    allowed = {
        Waybill.Status.DRAFT: {Waybill.Status.CONFIRMED, Waybill.Status.CANCELLED},
        Waybill.Status.CONFIRMED: {Waybill.Status.IN_TRANSIT, Waybill.Status.CANCELLED},
        Waybill.Status.IN_TRANSIT: {Waybill.Status.DELIVERED},
        Waybill.Status.DELIVERED: set(),
        Waybill.Status.INVOICED: set(),
        Waybill.Status.SETTLED: set(),
        Waybill.Status.CANCELLED: set(),
    }
    if target not in allowed.get(waybill.status, set()):
        raise ValueError(f"لا يمكن نقل البوليصة من {waybill.get_status_display()} إلى {target}.")
    if target == Waybill.Status.CONFIRMED:
        # الرقم يُمنح عند أول خروج من المسودة (التأكيد) لا عند الإنشاء:
        # بوليصة تُلغى أو تُحذف وهي مسودة لا تستهلك رقمًا.
        assert_not_before_last_numbered(
            waybill.company,
            Waybill,
            "pickup_date",
            waybill.pickup_date,
            label="بوليصة",
            exclude_pk=waybill.pk,
        )
        assign_number(waybill, "waybill_counter", "WB")
    if target in (Waybill.Status.CONFIRMED, Waybill.Status.DELIVERED):
        if waybill.client_price <= 0 or waybill.owner_price <= 0:
            raise ValueError("سعر الشركة وسعر صاحب العربية يجب أن يكونا أكبر من صفر قبل التأكيد/التسليم.")
        amounts = refresh_waybill_snapshots(waybill)
    else:
        amounts = compute_waybill_amounts(waybill)
    if target == Waybill.Status.DELIVERED:
        # الربح السالب يمرّ بتأكيد صريح فقط: التسليم هو لحظة إثبات الإيراد
        # والتكلفة، وفرقٌ سالب بلا انتباه يُثبت خسارة صامتة على البوليصة.
        negative_profit = money(amounts["profit_amount"])
        if negative_profit < 0:
            warning = {
                "waybill": waybill.number or f"#{waybill.pk}",
                "profit": str(negative_profit),
                "client_total": str(amounts["client_total"]),
                "owner_gross": str(amounts["owner_gross"]),
            }
            if not confirm_negative_profit:
                raise NegativeProfitConfirmationRequired([warning])
            _log(
                actor,
                waybill.company,
                "confirm_negative_profit",
                "waybill",
                waybill,
                warning["waybill"],
                {
                    "profit": warning["profit"],
                    "client_total": warning["client_total"],
                    "owner_gross": warning["owner_gross"],
                    "confirmed": True,
                },
            )
        waybill.delivery_date = delivery_date or waybill.delivery_date or clock_today()
        # بند ٦٠: التسليم واقعة حدثت بالفعل، فتاريخه لا يقع في المستقبل — وإلا
        # رُحّل الإيراد والتكلفة في سنة لم تبدأ بعد، وظهر ربح شحنة لم تُسلَّم
        # في تقرير سنة قادمة.
        if waybill.delivery_date > clock_today():
            raise ValueError(f"تاريخ التسليم ({waybill.delivery_date}) في المستقبل — سجّل التسليم بتاريخ اليوم أو قبله.")
        # T-02: تسليم قبل التحميل يقلب تسلسل التواريخ — تاريخ التسليم
        # لا يسبق تاريخ التحميل المسجَّل على البوليصة.
        if waybill.pickup_date is not None and waybill.delivery_date < waybill.pickup_date:
            raise ValueError(
                f"تاريخ التسليم ({waybill.delivery_date}) يسبق تاريخ التحميل ({waybill.pickup_date}) — "
                "صحّح أحد التاريخين."
            )
        waybill.delivered_at = timezone.now()
        if waybill.owner_journal_id is None:
            # الحسابات مربوطة بالشركة لا محفورة في الكود؛ غياب أي ربط
            # يوقف التسليم قبل ترحيل أي قيد.
            cost_account = linked_account(waybill.company, "transport_cost_account")
            unbilled_revenue_account = linked_account(waybill.company, "unbilled_revenue_account")
            unbilled_receivable_account = linked_account(waybill.company, "unbilled_receivable_account")
            owner_payable_account = linked_account(waybill.company, "owner_payable_account")
            owner_extras_paid_by_us = sum(
                (
                    money(charge.amount)
                    for charge in waybill.extra_charges.all()
                    if charge.bearer == WaybillExtraCharge.Bearer.OWNER and charge.paid_by == "USER"
                ),
                ZERO,
            )
            journal_lines = []
            # التكلفة الصافية: مصروف على صاحب العربية دفعه هو لم يُدفع من
            # خزينتنا ولا يدخل مستحقه، فيُستبعد من التكلفة ومن الالتزام معًا
            # من لحظة التسليم. قيده على الإجمالي ثم تخفيضه عند التسوية كان
            # يؤجل تخفيض التكلفة إلى شهر لاحق ويُظهر ربح البوليصة أقل من
            # ربح الدفتر.
            net_entitlement = amounts["net_owner_entitlement"]
            if net_entitlement > 0:
                journal_lines.extend(
                    [
                        {
                            "account": cost_account,
                            "debit": net_entitlement,
                        },
                        {
                            "account": owner_payable_account,
                            "credit": net_entitlement,
                        },
                    ]
                )
            if owner_extras_paid_by_us > 0:
                # LG-04: مصروفات دفعناها نحن عن صاحب العربية خرجت من الخزينة
                # فعلًا، فتُقيَّد على الخزينة مباشرة. قيدها على حساب مصروف
                # مستحق كان يفتح التزامًا دائنًا لا يُقفل أبدًا، لأن التسوية
                # تخصم من حساب التكلفة 6100 لا من الالتزام.
                if treasury_account is None:
                    raise ValueError(
                        f"بوليصة {waybill.number}: فيها مصروفات دفعتها الشركة عن صاحب العربية "
                        f"بمبلغ {money(owner_extras_paid_by_us)} — اختر خزينة الصرف قبل التسليم."
                    )
                extras_treasury = _treasury_for(waybill.company, getattr(treasury_account, "pk", treasury_account))
                assert_treasury_in_branch(extras_treasury, waybill.branch)
                post_treasury_transaction(
                    company=waybill.company,
                    treasury_account=extras_treasury,
                    kind="PAYMENT",
                    amount=owner_extras_paid_by_us,
                    transaction_date=waybill.delivery_date,
                    description=(
                        f"مصروفات على صاحب العربية {waybill.owner.name} — بوليصة {waybill.number} دفعتها الشركة"
                    ),
                    counterpart_account=cost_account,
                    created_by=actor,
                    confirm_negative_treasury=confirm_negative_treasury,
                    branch=waybill.branch,
                    journal_source_type="waybill_extras_payment",
                    journal_source_id=str(waybill.pk),
                )
            if journal_lines:
                waybill.owner_journal = post_journal(
                    company=waybill.company,
                    entry_date=waybill.delivery_date,
                    description=(
                        f"مستحق صاحب العربية {waybill.owner.name} — بوليصة {waybill.number} "
                        f"لشركة {waybill.shipper.name}"
                    ),
                    lines=journal_lines,
                    source_type="waybill_owner_entitlement",
                    source_id=str(waybill.pk),
                    created_by=actor,
                    branch=waybill.branch,
                )
            # إيراد الاستحقاق: الإيراد والتكلفة في شهر التسليم، والذمة
            # غير المفوترة تقابلها حتى تصدر فاتورة الشركة.
            if amounts["client_total"] > 0:
                waybill.unbilled_revenue_journal = post_journal(
                    company=waybill.company,
                    entry_date=waybill.delivery_date,
                    description=(f"إيراد نقل غير مفوتر — بوليصة {waybill.number} لشركة {waybill.shipper.name}"),
                    lines=[
                        {"account": unbilled_receivable_account, "debit": amounts["client_total"]},
                        {"account": unbilled_revenue_account, "credit": amounts["client_total"]},
                    ],
                    source_type="waybill_unbilled_revenue",
                    source_id=str(waybill.pk),
                    created_by=actor,
                    branch=waybill.branch,
                )
    previous_status = waybill.status
    waybill.status = target
    waybill.save()
    # حدث انتقال حالة مستقل بالحالة القديمة والجديدة: «مسودة ← مؤكدة»
    # تُقرأ في سجل المستند بدل حدث «تعديل» بلا اسم حالة عربي.
    action = {
        Waybill.Status.CONFIRMED: "confirm",
        Waybill.Status.IN_TRANSIT: "start",
        Waybill.Status.DELIVERED: "deliver",
        Waybill.Status.CANCELLED: "cancel",
    }.get(target, "update")
    _log(
        actor,
        waybill.company,
        action,
        "waybill",
        waybill,
        display_number(waybill),
        {"from_status": previous_status, "to_status": target},
    )
    return waybill


def _as_date(value, label):
    """تاريخ كائنًا أو نصًا ISO — غير ذلك خطأ عربي واضح (لا 500)."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.date.fromisoformat(value.strip()[:10])
        except ValueError:
            pass
    raise ValueError(f"{label} غير صحيح.")


def _reversal_entry_date(entry, requested=None, *, label="العكس"):
    """تاريخ قيد العكس: يوم العكس الفعلي، لا تاريخ المستند (سياسة L-003).

    تأريخ العكس بتاريخ المستند كان يترك العكس محبوسًا في فترة المستند:
    بعد إقفال شهره يرفضه ``reverse_journal`` نهائيًا (ولا بارامتر تاريخ في
    المسار يحرّكه)، وقبل الإقفال يجعل الفترة الأصلية صافية صفرًا كأن
    الحركة لم تقع بينما تقارير المستندات تعرضها قائمة. الأصل يبقى في
    فترته والعكس يقع في فترة العكس.

    - تاريخ صريح: يُستخدم كما هو بعد التحقق أنه لا يسبق القيد الأصلي وأنه
      داخل فترة مفتوحة — لا يُزاح صامتًا.
    - بلا تاريخ: اليوم (أو تاريخ الأصل إن كان لاحقًا)، وإن كانت فترته
      مقفلة فأول يوم مفتوح بعده.
    """
    if requested not in (None, ""):
        parsed = _as_date(requested, f"تاريخ {label}")
        if parsed < entry.entry_date:
            raise ValueError(
                f"تاريخ {label} ({fmt_date_ar(parsed)}) يسبق تاريخ القيد الأصلي ({fmt_date_ar(entry.entry_date)})."
            )
        if not period_open_for(entry.company, parsed):
            raise ValueError(f"تاريخ {label} ({fmt_date_ar(parsed)}) داخل فترة مقفلة — اختر تاريخًا داخل فترة مفتوحة.")
        return parsed
    return first_open_entry_date(entry.company, max(clock_today(), entry.entry_date))


@transaction.atomic
def reverse_waybill_delivery(waybill_id, *, company, actor=None, reason, entry_date=None):
    """عكس تسليم بوليصة سُلّمت بالخطأ (T-04).

    التسليم يرحّل قيدين (مستحق صاحب العربية + الإيراد غير المفوتر)، وربما
    قيد خزينة لمصروفات دفعناها عنه. وإن كانت البوليصة مكررة أو لم تتحرك
    فعلًا فلا كان للمستند أن يخرج من التسليم إلا بقيد يدوي يفصل المستند عن
    الدفتر. هنا يُعكس كل ما رحّله التسليم بقيد عكسي موثّق، وتعود البوليصة
    «في الطريق» فيمكن تصحيح بياناتها أو إلغاؤها أو تسليمها في تاريخها
    الصحيح.

    حراس (كلها ترفض قبل أي ترحيل):
    - الحالة «تم التسليم» فقط: المفوترة والمسوّاة لهما مسار عكس مستندي
      (إلغاء الفاتورة/عكس التسوية) لا يُختصر بعكس التسليم تحتهما.
    - لا سطر تسوية حي، ولا مطالبة على البوليصة، ولا عهدة سائق خُصم منها
      شيء: خصم مبني على واقعة تسليم لا يجوز أن يبقى بعد إلغائها.
    - سبب إلزامي: العكس يمحو أثرًا محاسبيًا، فلابد من تفسير في السجل.

    ما يُعاد: الحالة و«في الطريق»، وتاريخ التسليم/وقته يُفرَّغان، وربط
    القيود المنعكسة يُفرَّغ حتى يُرحّل التسليم الجديد قيوده من جديد. القيود
    القديمة تبقى ظاهرة (POSTED ثم REVERSED) ومربوطة بـ reversal_of، وسجل
    التدقيق يحمل أرقامها وتاريخ التسليم الملغى.
    """
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValueError("سبب عكس التسليم مطلوب (5 أحرف على الأقل) — عكس قيد بلا سبب يمحو أثرًا محاسبيًا بلا تفسير.")
    waybill = (
        Waybill.objects.select_for_update(of=("self",))
        .select_related("company", "shipper", "owner")
        .get(pk=waybill_id, company=company)
    )
    if waybill.status != Waybill.Status.DELIVERED:
        raise ValueError(f"عكس التسليم متاح للبوليصة المسلَّمة فقط — حالتها الآن «{waybill.get_status_display()}».")
    if waybill.sales_invoice_id is not None:
        raise ValueError("البوليصة مرتبطة بفاتورة شركة — ألغِ الفاتورة أولًا ثم اعكس التسليم.")
    live_line = waybill.settlement_lines.filter(reversed_at__isnull=True).order_by("pk").first()
    if live_line is not None:
        raise ValueError(f"البوليصة داخلة في تسوية صاحب العربية #{live_line.settlement_id} — اعكس التسوية أولًا.")
    # بند ٦٢: المطالبة المعكوسة/المرفوضة ليست خصمًا قائمًا — الحارس كان يقرأ
    # أول مطالبة مهما كانت حالتها، فتبقى البوليصة محبوسة على تسليم خاطئ إلى
    # الأبد بعد عكس مطالبتها.
    claim = (
        waybill.claims.exclude(status__in=(OwnerClaim.Status.REVERSED, OwnerClaim.Status.REJECTED))
        .order_by("pk")
        .first()
    )
    if claim is not None:
        raise ValueError(
            f"على البوليصة مطالبة #{claim.pk} بمبلغ {money(claim.amount)} — اعكس المطالبة أولًا ثم اعكس التسليم."
        )
    # T-04 (دفعة ٣): الحارس على خصم قائم فعلًا (سطر خصم تسوية غير
    # معكوس) لا على أي amount_recovered>0 — خصم رُدّ بعكس تسويته أو
    # بمسار آخر لا يحبس عكس التسليم للأبد بلا خصم قائم.
    custody = (
        waybill.driver_custodies.filter(
            deductions__reversed_at__isnull=True,
            deductions__amount__gt=0,
        )
        .distinct()
        .order_by("pk")
        .first()
    )
    if custody is not None:
        raise ValueError(f"عهدة سائق #{custody.pk} خُصم منها {money(custody.amount_recovered)} — اعكس الخصم أولًا.")

    reversal_date = entry_date or clock_today()
    reversed_ids = []
    # قيد مصروفات دفعناها عن صاحب العربية عند التسليم: قيد خزينة، وعكسه
    # يردّ الرصيد في المعاملة نفسها (انظر reverse_journal).
    extras_entries = JournalEntry.objects.filter(
        company=waybill.company,
        source_type="waybill_extras_payment",
        source_id=str(waybill.pk),
        status=JournalEntry.Status.POSTED,
    ).order_by("pk")
    for entry in list(extras_entries):
        reverse_journal(entry, created_by=actor, entry_date=reversal_date)
        reversed_ids.append(entry.pk)
    # بند ١٠: قيد العكس نفسه يُحفظ في حقل مخصص قبل تفريغ ربط الأصل — كانت
    # البوليصة تفقد الربط بالقيود المعكوسة بعد عكس التسليم.
    reversal_journals = {}
    for field in ("unbilled_revenue_journal", "owner_journal"):
        entry = getattr(waybill, field)
        if entry is not None and entry.status == JournalEntry.Status.POSTED:
            reversal = reverse_journal(entry, created_by=actor, entry_date=reversal_date)
            reversed_ids.append(entry.pk)
            reversal_journals[field] = reversal

    previous_delivery_date = waybill.delivery_date
    waybill.status = Waybill.Status.IN_TRANSIT
    waybill.delivery_date = None
    waybill.delivered_at = None
    waybill.unbilled_revenue_journal = None
    waybill.owner_journal = None
    # قيدا العكس يبقيان مربوطين بالبوليصة (بند ١٠): الأصل يُفرَّغ، والعكس يُسجَّل.
    waybill.delivery_reversal_journal = reversal_journals.get("unbilled_revenue_journal")
    waybill.owner_reversal_journal = reversal_journals.get("owner_journal")
    waybill.save(
        update_fields=[
            "status",
            "delivery_date",
            "delivered_at",
            "unbilled_revenue_journal",
            "owner_journal",
            "delivery_reversal_journal",
            "owner_reversal_journal",
            "updated_at",
        ]
    )
    _log(
        actor,
        waybill.company,
        "reverse_delivery",
        "waybill",
        waybill,
        display_number(waybill),
        {
            "from_status": Waybill.Status.DELIVERED,
            "to_status": Waybill.Status.IN_TRANSIT,
            "reason": reason,
            "cancelled_delivery_date": str(previous_delivery_date) if previous_delivery_date else "",
            "reversed_journals": reversed_ids,
            "reversal_date": str(reversal_date),
        },
    )
    return waybill


def _deferred_waybill_cost(waybill) -> Decimal:
    """المبلغ المؤجل فعلًا في 1220 بقيد التسليم؛ صفر للبوالص القديمة."""
    if not waybill.owner_journal_id:
        return ZERO
    total = ZERO
    entry = waybill.owner_journal
    # بنود القيد تُقرأ من الكاش المجمّع إن وُجد (prefetch)، وإلا استعلام واحد.
    prefetched = getattr(entry, "_prefetched_objects_cache", {}).get("lines")
    lines = prefetched if prefetched is not None else entry.lines.select_related("account").all()
    # كود «تكلفة نقل مؤجلة» من ربط الشركة، لا 1220 المحفور.
    deferred_code = linked_account_code(waybill.company, "deferred_transport_cost_account", "1220")
    for line in lines:
        if line.account.code == deferred_code:
            total += money(line.debit - line.credit)
    return money(total)


@transaction.atomic
def recognize_waybill_costs_for_invoice(invoice, *, actor=None):
    """إثبات تكلفة البوالص المؤجلة عند ترحيل فاتورة الشركة مرة واحدة."""
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "shipper", "owner_journal", "cost_recognition_journal")
        .filter(company=invoice.company, sales_invoice=invoice)
        .order_by("id")
    )
    for waybill in waybills:
        if waybill.cost_recognition_journal_id and waybill.cost_recognition_journal.status == "POSTED":
            continue
        deferred = _deferred_waybill_cost(waybill)
        if deferred <= 0:
            continue
        waybill.cost_recognition_journal = post_journal(
            company=waybill.company,
            entry_date=invoice.invoice_date,
            description=f"إثبات تكلفة نقل بوليصة {waybill.number} عند فوترة {waybill.shipper.name}",
            lines=[
                {"account": transport_cost_account(waybill.company), "debit": deferred},
                {"account": deferred_transport_cost_account(waybill.company), "credit": deferred},
            ],
            source_type="waybill_cost_recognition",
            source_id=str(waybill.pk),
            created_by=actor,
            branch=waybill.branch,
        )
        waybill.save(update_fields=["cost_recognition_journal", "updated_at"])
    return waybills


@transaction.atomic
def reverse_waybill_costs_for_invoice(invoice, *, actor=None, entry_date=None):
    """عكس إثبات التكلفة عند عكس فاتورة الشركة — بتاريخ العكس لا بتاريخ الإثبات.

    تأريخه بتاريخ الإثبات الأصلي كان يحبس العكس في شهر الفاتورة المقفل
    فيرفضه ``reverse_journal`` نهائيًا، ويُصفّر شهر الإثبات من التكلفة.
    """
    # عكس فاتورة عليها تسوية مطالبة قائمة يترك التسوية بلا فاتورة و١١٠٠
    # سالبًا؛ تُعكس التسوية أولًا ثم الفاتورة.
    live_settlement = OwnerClaimSettlement.objects.filter(
        company=invoice.company,
        sales_invoice=invoice,
        status=OwnerClaimSettlement.Status.POSTED,
    ).first()
    if live_settlement is not None:
        raise ValueError("لا يمكن عكس الفاتورة: عليها تسوية مطالبة قائمة — اعكس تسوية المطالبة أولًا ثم اعكس الفاتورة.")
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .select_related("cost_recognition_journal")
        .filter(company=invoice.company, sales_invoice=invoice)
        .order_by("id")
    )
    for waybill in waybills:
        journal = waybill.cost_recognition_journal
        if journal is not None and journal.status == "POSTED":
            reverse_journal(
                journal,
                created_by=actor,
                entry_date=_reversal_entry_date(journal, entry_date, label="عكس إثبات التكلفة"),
            )
        if waybill.cost_recognition_journal_id:
            waybill.cost_recognition_journal = None
            waybill.save(update_fields=["cost_recognition_journal", "updated_at"])
    return waybills


def _unbilled_revenue(waybill) -> Decimal:
    """الإيراد غير المفوتر المثبت عند التسليم (صفر للبوليصة بلا استحقاق)."""
    journal = waybill.unbilled_revenue_journal
    if journal is None:
        return ZERO
    # إجمالي مدين قيد الاستحقاق = إجمالي الشركة قبل الضريبة (القيد
    # متوازن، فطرح الدائن يصفّر الناتج).
    total = ZERO
    for line in journal.lines.all():
        total += money(line.debit)
    return money(total)


@transaction.atomic
def reverse_waybill_unbilled_revenue_for_invoice(invoice, *, actor=None):
    """عكس الإيراد غير المفوتر عند ترحيل فاتورة الشركة، مرة واحدة لكل بوليصة.

    العكس بسطور قيد التسليم نفسه، فالحسابات تبقى كما رُبطت وقت
    التسليم ولا يتأثر بتغيير الربط لاحقًا، وحساب التكلفة لا يُمس
    فلا تتسجل التكلفة مرتين.
    """
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .select_related("unbilled_revenue_journal", "unbilled_revenue_reversal_journal")
        .filter(company=invoice.company, sales_invoice=invoice)
        .order_by("id")
    )
    for waybill in waybills:
        journal = waybill.unbilled_revenue_journal
        if journal is None:
            continue
        reversal = waybill.unbilled_revenue_reversal_journal
        if reversal is not None and reversal.status == JournalEntry.Status.POSTED:
            continue
        waybill.unbilled_revenue_reversal_journal = reverse_journal(
            journal, created_by=actor, entry_date=invoice.invoice_date
        )
        waybill.save(update_fields=["unbilled_revenue_reversal_journal", "updated_at"])
    return waybills


def restore_waybill_unbilled_revenue_for_invoice(invoice, *, actor=None):
    """إعادة إثبات الإيراد غير المفوتر عند عكس فاتورة الشركة.

    قيد جديد بنفس حسابات قيد التسليم (لا ربط جديد) لأن القيد الأصلي
    صار معكوسًا ولا يُعكس مرتين، فيعود للبوليصة استحقاقها حتى تُفوتر
    من جديد.
    """
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .select_related("unbilled_revenue_journal", "unbilled_revenue_reversal_journal")
        .filter(company=invoice.company, sales_invoice=invoice)
        .order_by("id")
    )
    for waybill in waybills:
        journal = waybill.unbilled_revenue_journal
        reversal = waybill.unbilled_revenue_reversal_journal
        if journal is None or reversal is None:
            continue
        # بنفس اتجاه قيد التسليم الأصلي (مدين الذمة / دائن الإيراد)، لأن
        # القيد الأصلي صار معكوسًا وقيد العكس هو الذي ألغى أثره.
        lines = [
            {"account": line.account, "debit": line.debit, "credit": line.credit}
            for line in journal.lines.select_related("account").all()
        ]
        waybill.unbilled_revenue_journal = post_journal(
            company=waybill.company,
            entry_date=first_open_entry_date(waybill.company, reversal.entry_date),
            description=(f"إعادة إثبات إيراد نقل غير مفوتر — بوليصة {waybill.number} (عكس فاتورة {invoice.number})"),
            lines=lines,
            source_type="waybill_unbilled_revenue",
            source_id=str(waybill.pk),
            created_by=actor,
            branch=waybill.branch,
        )
        waybill.unbilled_revenue_reversal_journal = None
        waybill.save(update_fields=["unbilled_revenue_journal", "unbilled_revenue_reversal_journal", "updated_at"])
    return waybills


def _transport_product(company, tax_rate=Decimal("0")) -> Product:
    # بند فاتورة البيع فريد على (فاتورة، منتج): فاتورة تجمع بوالص
    # بنسب ضريبة مختلفة تحتاج بندًا لكل نسبة، وكل بند بمنتج خدمة
    # خاص بنسبته حتى لا يصطدم البندان بالقيد ولا تختلط الضريبة.
    rate = Decimal(tax_rate or 0).normalize()
    sku = "__TRANSPORT__" if rate == 0 else f"__TRANSPORT_{str(rate).replace('.', '_')}__"
    product, _ = Product.objects.get_or_create(
        company=company,
        sku=sku,
        defaults={"name": "نقل بضائع", "unit": "بوليصة", "is_service": True, "is_active": True},
    )
    if not product.is_service:
        raise ValueError(f"كود الصنف {sku} مستخدم لمنتج مخزني — غيّره قبل فوترة النقل.")
    return product


@transaction.atomic
def sync_waybill_invoice_status(invoice):
    """مزامنة حالة بوالص النقل مع فاتورتها بعد الترحيل أو العكس.

    الفاتورة تُنشأ مسودة، وحالة البوليصة «مفوترة» لا تصحّ قبل الترحيل.
    يُنادى من مسار ترحيل/عكس فاتورة المبيعات (استيراد مؤجَّل لتفادي الدورة).
    """
    from .models import Waybill

    waybills = Waybill.objects.filter(sales_invoice=invoice)
    posted = invoice.status == SalesInvoice.Status.POSTED and journal_entry_is_effective(invoice.journal_entry)
    if posted:
        waybills.filter(status=Waybill.Status.DELIVERED).update(status=Waybill.Status.INVOICED)
        waybills.filter(settlement__isnull=False).exclude(status=Waybill.Status.SETTLED).update(
            status=Waybill.Status.SETTLED
        )
        return
    if invoice.status == SalesInvoice.Status.REVERSED:
        # فاتورة معكوسة: يُفرّغ الربط نفسه (لا الحالة وحدها). إبقاء
        # sales_invoice على بوليصة «مسلمة» يجعل الشاشة تعرضها جاهزة
        # للفوترة بينما create_invoice_from_waybills يرفضها للأبد.
        release_waybills_of_deleted_invoice(invoice)
        return
    waybills.filter(status=Waybill.Status.INVOICED).update(status=Waybill.Status.DELIVERED)


def create_invoice_from_waybills(
    *, company, waybill_ids, invoice_date=None, actor=None, adjustments=None, branch=None
) -> SalesInvoice:
    """فاتورة مسودة لشركة واحدة تجمع بوالص مسلمة غير مفوترة.

    branch: نطاق فرع الفاعل (None = كل الفروع لمن يملكها). التصفية هنا
    لا في الواجهة: بلا هذا تُفوتر أرقام بوالص فرع آخر وتُعلَّم مفوترة.
    """
    ids = sorted({int(i) for i in (waybill_ids or [])})
    if not ids:
        raise ValueError("اختر بوليصة واحدة على الأقل.")
    scope = {"company": company}
    if branch is not None:
        scope["branch"] = branch
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .select_related("branch", "shipper", "owner", "delegate")
        .prefetch_related("extra_charges")
        .filter(pk__in=ids, **scope)
        .order_by("id")
    )
    if len(waybills) != len(ids):
        raise ValueError("إحدى البوالص غير موجودة في هذه الشركة أو خارج فرعك.")
    first = waybills[0]
    if first.branch_id is None:
        raise ValueError("البوليصة تحتاج فرعًا قبل الفوترة.")
    lines = []
    for waybill in waybills:
        if waybill.shipper_id != first.shipper_id:
            raise ValueError("لا يمكن خلط شركات مشحون لها في فاتورة واحدة.")
        if waybill.branch_id != first.branch_id:
            raise ValueError("كل بوالص الفاتورة يجب أن تكون من نفس الفرع.")
        if waybill.status not in (Waybill.Status.DELIVERED, Waybill.Status.SETTLED) or waybill.sales_invoice_id:
            raise ValueError(f"البوليصة {waybill.number} ليست مسلمة غير مفوترة.")
        # T-02: فاتورة بتاريخ قبل التسليم تُثبت إيرادًا قبل وقوع الخدمة.
        resolved_invoice_date = invoice_date or clock_today()
        if waybill.delivery_date is not None and resolved_invoice_date < waybill.delivery_date:
            raise ValueError(
                f"تاريخ الفاتورة ({resolved_invoice_date}) يسبق تسليم البوليصة {waybill.number} "
                f"({waybill.delivery_date}) — فوتر بتاريخ التسليم أو بعده."
            )
        amounts = compute_waybill_amounts(waybill)
        if amounts["client_total"] <= 0:
            raise ValueError(f"البوليصة {waybill.number} بلا مبلغ قابل للفوترة.")
        lines.append(
            {
                "product": None,
                "quantity": Decimal("1"),
                "unit_price": waybill.client_price,
                "description": (
                    f"بوليصة {waybill.number} — {waybill.shipper.name} — "
                    f"{waybill.origin} إلى {waybill.destination} — صاحب العربية {waybill.owner.name}"
                )[:255],
                "tax_rate": waybill.tax_rate,
                "discount_amount": ZERO,
            }
        )
        for charge in waybill.extra_charges.all():
            if charge.bearer != WaybillExtraCharge.Bearer.CLIENT or charge.amount <= 0:
                continue
            lines.append(
                {
                    "product": None,
                    "quantity": Decimal("1"),
                    "unit_price": charge.amount,
                    "description": f"بوليصة {waybill.number} — {charge.get_kind_display()} {charge.description}"[:255],
                    "tax_rate": waybill.tax_rate,
                    "discount_amount": ZERO,
                }
            )
    # تجميع البنود حسب نسبة الضريبة في بند واحد لكل نسبة: القيد
    # الفريد (فاتورة، منتج) يرفض بندًا لكل بوليصة/إضافة بنفس منتج
    # النقل، والتجميع بالمبلغ الكلي (كمية 1) يحفظ الإجمالي والضريبة
    # بالمليم، وأوصاف البوالص والإضافات تبقى في وصف البند.
    grouped = {}
    for line in lines:
        group = grouped.setdefault(line["tax_rate"], {"amount": ZERO, "descriptions": []})
        group["amount"] += line["unit_price"]
        group["descriptions"].append(line["description"])
    # تفصيل كل بوليصة وإضافاتها يُحفظ كاملًا في ملاحظات الفاتورة: بند واحد
    # لكل نسبة ضريبة كان يقصّ الأوصاف عند 255 حرفًا فتضيع بوالص ومندوبون
    # من المستند — التفصيل الكامل غير المقصوص في ملاحظات الفاتورة أدناه.
    lines = [
        {
            "product": _transport_product(company, tax_rate),
            "quantity": Decimal("1"),
            "unit_price": group["amount"],
            # الوصف المختصر يبقى كما كان (تقارير/اختبارات تعتمد عليه)،
            # والتفصيل الكامل غير المقصوص في ملاحظات الفاتورة أدناه.
            "description": "؛ ".join(group["descriptions"])[:255],
            "tax_rate": tax_rate,
            "discount_amount": ZERO,
        }
        for tax_rate, group in grouped.items()
    ]
    invoice = SalesInvoiceSerializer().create(
        {
            "company": company,
            "branch": first.branch,
            "customer": first.shipper,
            "invoice_date": invoice_date or clock_today(),
            "payment_method": SalesInvoice.PaymentMethod.CREDIT,
            "discount_total": ZERO,
            "notes": (
                f"فاتورة نقل لشركة {first.shipper.name} — بوالص: "
                + "، ".join(w.number for w in waybills)
                + "\nتفصيل البنود:\n"
                + "\n".join(
                    f"- {waybill.number} — مندوب: "
                    f"{waybill.delegate_name or (waybill.delegate.full_name_ar if waybill.delegate_id else '') or 'بدون مندوب'} — "
                    f"{waybill.origin} إلى {waybill.destination} — صاحب العربية {waybill.owner.name} — "
                    f"قيمة النقل {waybill.client_price}"
                    + "".join(
                        f" — {charge.get_kind_display()} {charge.description}: {charge.amount}"
                        for charge in waybill.extra_charges.all()
                        if charge.bearer == WaybillExtraCharge.Bearer.CLIENT and charge.amount > 0
                    )
                    for waybill in waybills
                )
            ),
            "created_by": actor,
            "lines": lines,
        }
    )
    # إضافات/خصومات مرنة خاصة بالشركة المشحون لها: المحدد صراحة،
    # أو الافتراضية عند عدم الإرسال. النسبة من قيمة النقل قبل الضريبة.
    base_amount = sum((line["unit_price"] for line in lines), ZERO)
    if adjustments is None:
        selected = [
            {"item": item.pk}
            for item in TransportInvoiceAdjustmentItem.objects.filter(
                company=company, customer=first.shipper, is_active=True, apply_by_default=True
            ).order_by("sort_order", "id")
        ]
    else:
        selected = adjustments
    seen = set()
    for entry in selected or []:
        if isinstance(entry, dict):
            item_id = entry.get("item") or entry.get("item_id") or entry.get("id")
            override = entry.get("amount")
        else:
            item_id, override = entry, None
        if item_id in seen:
            raise ValueError("بند الإضافة/الخصم مكرر في الفاتورة.")
        seen.add(item_id)
        item = TransportInvoiceAdjustmentItem.objects.filter(
            pk=item_id,
            company=company,
            customer=first.shipper,
            account__company=company,
            is_active=True,
        ).first()
        if item is None:
            raise ValueError("بند إضافة/خصم غير موجود لهذه الشركة المشحون لها.")
        if override is not None and str(override) != "":
            try:
                amount = Decimal(str(override))
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ValueError(f"مبلغ بند الإضافة/الخصم غير صالح: {override!r} — اكتب رقمًا.") from exc
        elif item.calc_type == TransportInvoiceAdjustmentItem.CalcType.PERCENT:
            amount = base_amount * item.value / Decimal("100")
        else:
            amount = item.value
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amount < 0:
            raise ValueError("مبلغ الإضافة/الخصم لا يمكن أن يكون سالبًا.")
        TransportInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=item,
            name=item.name,
            kind=item.kind,
            amount=amount,
            calc_type=item.calc_type,
            value=item.value,
            account=item.account,
            tax_rate=item.tax_rate,
        )
    if seen:
        from retail.services import compute_invoice_totals

        compute_invoice_totals(invoice)
        if invoice.total < 0:
            raise ValueError("إجمالي الفاتورة بعد الخصومات سالب.")
        invoice.save(
            update_fields=[
                "subtotal",
                "discount_total",
                "tax_total",
                "total",
                "subtotal_fc",
                "discount_total_fc",
                "tax_total_fc",
                "total_fc",
                "wht_amount",
                "wht_amount_fc",
            ]
        )
    now = timezone.now()
    for waybill in waybills:
        waybill.sales_invoice = invoice
        waybill.invoiced_at = now
        # فاتورة مسودة لا تُعلّم البوليصة «مفوترة»: الحالة تتغيّر عند الترحيل
        # (effective_status يقرأ الفاتورة السارية أصلًا)، وإلا ظهرت مفوترة
        # بلا قيد ولا مستحق.
        if invoice.status == SalesInvoice.Status.POSTED:
            waybill.status = Waybill.Status.SETTLED if waybill.settlement_id else Waybill.Status.INVOICED
        waybill.save(update_fields=["sales_invoice", "invoiced_at", "status", "updated_at"])
    _log(
        actor,
        company,
        "invoice",
        "waybill",
        waybills[0],
        invoice.number,
        {"invoice": invoice.pk, "waybills": ids, "shipper": first.shipper_id},
    )
    return invoice


@transaction.atomic
def release_waybill_invoice(waybill_id, *, company, actor=None):
    waybill = (
        Waybill.objects.select_for_update(of=("self",))
        .select_related("sales_invoice")
        .get(pk=waybill_id, company=company)
    )
    if not waybill.sales_invoice_id:
        # بعد عكس فاتورتها تُفرَّغ البوليصة تلقائيًا وتعود «مسلمة غير
        # مفوترة»؛ التحرير اليدوي هنا يصبح بلا معنى لا خطأ يوقف المستخدم.
        if waybill.status == Waybill.Status.DELIVERED:
            return waybill
        raise ValueError("البوليصة ليست مفوترة.")
    if waybill.sales_invoice.status != SalesInvoice.Status.REVERSED:
        raise ValueError("لا يمكن تحرير بوليصة وفاتورتها قائمة — احذف المسودة أو اعكس المرحّلة أولًا.")
    waybill.sales_invoice = None
    waybill.invoiced_at = None
    waybill.status = Waybill.Status.SETTLED if waybill.settlement_id else Waybill.Status.DELIVERED
    waybill.save(update_fields=["sales_invoice", "invoiced_at", "status", "updated_at"])
    _log(actor, waybill.company, "update", "waybill", waybill, waybill.number)
    return waybill


def insurance_balance(owner, company=None, as_of=None, kind=InsuranceRelease.Kind.INSURANCE) -> Decimal:
    """رصيد التأمين أو الادخار: محتجَز في تسويات مرحّلة − مصروف − مطالبات.

    الرصيد الحالي يُحسب على تاريخ <= اليوم: تسوية أو صرف أو مطالبة بتاريخ
    مستقبلي لم تحدث بعد، فلا تُغيّر رصيد اليوم.

    النوع يفصل الرصيدين (T-07): احتجاز كل بوليصة يحمل نوعه، والصرف يخصم
    من رصيد نوعه، ومطالبات التأمين لا تمسّ الادخار. الاحتجازات القديمة بلا
    نوع معروف تُحسب تأمينًا كما كانت.
    """
    day = as_of or clock_today()
    settlements = OwnerSettlement.objects.filter(
        owner=owner, status=OwnerSettlement.Status.POSTED, settlement_date__lte=day
    )
    releases = InsuranceRelease.objects.filter(
        owner=owner, status=InsuranceRelease.Status.POSTED, release_date__lte=day, kind=kind
    )
    if company is not None:
        settlements = settlements.filter(company=company)
        releases = releases.filter(company=company)
    # التقسيم من سطور التسوية (نوع البوليصة)، والتسويات القديمة بلا سطور
    # تُحسب كلها تأمينًا كما كانت — لا يضيع رصيد قائم بسبب التقسيم.
    withheld = ZERO
    for settlement in settlements.prefetch_related("lines__waybill"):
        lines = [line for line in settlement.lines.all() if line.reversed_at is None]
        if not lines:
            if kind == InsuranceRelease.Kind.INSURANCE:
                withheld += money(settlement.withholding_total)
            continue
        for line in lines:
            line_kind = line.waybill.withholding_type
            if kind == InsuranceRelease.Kind.SAVINGS:
                if line_kind == OwnerAgreement.WithholdingType.SAVINGS:
                    withheld += money(line.withholding)
            elif line_kind != OwnerAgreement.WithholdingType.SAVINGS:
                withheld += money(line.withholding)
    released = releases.aggregate(total=Sum("amount"))["total"] or ZERO
    claimed = ZERO
    if kind == InsuranceRelease.Kind.INSURANCE:
        claims = OwnerClaim.objects.filter(
            owner=owner, deduction_source=OwnerClaim.Source.INSURANCE, claim_date__lte=day
        )
        if company is not None:
            claims = claims.filter(company=company)
        claimed = claims.aggregate(total=Sum("amount_applied"))["total"] or ZERO
    return money(withheld - released - claimed)


def _insurance_balances_by_owner(company, owner_ids, day):
    """(تأمين، ادخار) لكل صاحب في عدد ثابت من الاستعلامات.

    نفس حساب `insurance_balance` حرفيًا — نفس الفلاتر، ونفس قاعدة «تسوية
    قديمة بلا سطور = تأمين كله»، ونفس دلالة التاريخ — لكن مقروءًا مرة واحدة
    لكل الأصحاب بدل ثلاثة استعلامات لكل صاحب تُكرَّر مرتين (تأمين وادخار).
    """
    owner_ids = list(owner_ids)
    if not owner_ids:
        return {}
    insurance = defaultdict(lambda: ZERO)
    savings = defaultdict(lambda: ZERO)
    settlements = (
        OwnerSettlement.objects.filter(
            company=company,
            owner_id__in=owner_ids,
            status=OwnerSettlement.Status.POSTED,
            settlement_date__lte=day,
        )
        .prefetch_related("lines__waybill")
        .order_by("id")
    )
    for settlement in settlements:
        lines = [line for line in settlement.lines.all() if line.reversed_at is None]
        if not lines:
            insurance[settlement.owner_id] += money(settlement.withholding_total)
            continue
        for line in lines:
            if line.waybill.withholding_type == OwnerAgreement.WithholdingType.SAVINGS:
                savings[settlement.owner_id] += money(line.withholding)
            else:
                insurance[settlement.owner_id] += money(line.withholding)
    released = {}
    for kind in (InsuranceRelease.Kind.INSURANCE, InsuranceRelease.Kind.SAVINGS):
        released[kind] = {
            row["owner_id"]: row["total"] or ZERO
            for row in InsuranceRelease.objects.filter(
                company=company,
                owner_id__in=owner_ids,
                status=InsuranceRelease.Status.POSTED,
                release_date__lte=day,
                kind=kind,
            )
            .values("owner_id")
            .annotate(total=Sum("amount"))
        }
    claimed = {
        row["owner_id"]: row["total"] or ZERO
        for row in OwnerClaim.objects.filter(
            company=company,
            owner_id__in=owner_ids,
            deduction_source=OwnerClaim.Source.INSURANCE,
            claim_date__lte=day,
        )
        .values("owner_id")
        .annotate(total=Sum("amount_applied"))
    }
    return {
        owner_id: (
            money(
                insurance[owner_id]
                - released[InsuranceRelease.Kind.INSURANCE].get(owner_id, ZERO)
                - claimed.get(owner_id, ZERO)
            ),
            money(savings[owner_id] - released[InsuranceRelease.Kind.SAVINGS].get(owner_id, ZERO)),
        )
        for owner_id in owner_ids
    }


# للاختبار فقط: تشغيل المسار القديم (استعلام لكل صاحب) لمقارنة الأرقام رقم
# برقم مع المسار المجمّع. لا يُفعّل في أي مسار إنتاج.
_OWNER_BALANCES_LEGACY = False


def _owner_balances_per_owner(
    *,
    owners,
    waybills,
    metrics,
    as_of,
    company,
    branch,
    date_to,
    settled_waybills_by_as_of,
    claims_with_rows,
    claim_deductions,
    claims_with_settlements,
    claim_settlements_by_as_of,
    custodies_with_rows,
    custody_deductions,
    advances_with_rows,
    advance_deductions,
):
    """المسار القديم حرفيًا: استعلامات لكل صاحب (مرجع المقارنة في التست)."""
    owner_balances = []
    for owner in owners:
        unsettled = sum(
            (
                compute_waybill_amounts(wb)["owner_gross"]
                for wb in waybills
                if wb.owner_id == owner.pk
                and metrics[wb.pk]["status"] in (Waybill.Status.DELIVERED, Waybill.Status.INVOICED)
                and (wb.pk not in settled_waybills_by_as_of if as_of else not wb.settlement_id)
            ),
            ZERO,
        )
        claims_qs = OwnerClaim.objects.filter(company=company, owner=owner)
        custodies_qs = DriverCustody.objects.filter(company=company, owner=owner)
        advances_qs = OwnerAdvance.objects.filter(company=company, owner=owner)
        if branch is not None:
            claims_qs = claims_qs.filter(branch=branch)
            custodies_qs = custodies_qs.filter(branch=branch)
            advances_qs = advances_qs.filter(branch=branch)
        claims_open = sum(
            (
                c.remaining
                for c in claims_qs.exclude(
                    status__in=(
                        OwnerClaim.Status.DRAFT,
                        OwnerClaim.Status.REJECTED,
                        OwnerClaim.Status.SETTLED,
                        OwnerClaim.Status.REVERSED,
                    )
                )
            ),
            ZERO,
        )
        custody_remaining = sum(
            (c.remaining for c in custodies_qs.exclude(status=DriverCustody.Status.REVERSED)),
            ZERO,
        )
        if as_of:
            claims_open = ZERO
            for claim in claims_qs.filter(claim_date__lte=as_of).exclude(
                status__in=(OwnerClaim.Status.DRAFT, OwnerClaim.Status.REJECTED, OwnerClaim.Status.REVERSED)
            ):
                if claim.deduction_source == OwnerClaim.Source.INSURANCE:
                    applied = money(claim.amount_applied)
                elif claim.pk in claims_with_rows:
                    applied = claim_deductions.get(claim.pk, ZERO)
                elif claim.pk in claims_with_settlements:
                    applied = claim_settlements_by_as_of.get(claim.pk, ZERO)
                else:
                    applied = money(claim.amount_applied)
                if (
                    claim.remainder_claims.filter(claim_date__lte=as_of)
                    .exclude(status__in=(OwnerClaim.Status.REVERSED, OwnerClaim.Status.REJECTED))
                    .exists()
                ):
                    continue
                claims_open += max(money(claim.amount - applied), ZERO)
            custody_remaining = sum(
                (
                    max(
                        money(
                            c.amount
                            - (
                                custody_deductions.get(c.pk, ZERO)
                                if c.pk in custodies_with_rows
                                else c.amount_recovered
                            )
                        ),
                        ZERO,
                    )
                    for c in custodies_qs.filter(custody_date__lte=as_of).exclude(status=DriverCustody.Status.REVERSED)
                ),
                ZERO,
            )
            advances_remaining = sum(
                (
                    max(
                        money(
                            a.amount
                            - (advance_deductions.get(a.pk, ZERO) if a.pk in advances_with_rows else a.amount_recovered)
                        ),
                        ZERO,
                    )
                    for a in advances_qs.filter(advance_date__lte=as_of).exclude(
                        status__in=(OwnerAdvance.Status.DRAFT, OwnerAdvance.Status.REVERSED)
                    )
                ),
                ZERO,
            )
        else:
            advances_remaining = sum(
                (
                    a.remaining
                    for a in advances_qs.exclude(status__in=(OwnerAdvance.Status.DRAFT, OwnerAdvance.Status.REVERSED))
                ),
                ZERO,
            )
        owner_balances.append(
            {
                "id": owner.pk,
                "owner_id": owner.pk,
                "name": owner.name,
                "unsettled_entitlement": str(money(unsettled)),
                "insurance_balance": str(insurance_balance(owner, company, as_of=date_to)),
                "savings_balance": str(
                    insurance_balance(owner, company, as_of=date_to, kind=InsuranceRelease.Kind.SAVINGS)
                ),
                "open_claims": str(money(claims_open)),
                "claims_remaining": str(money(claims_open)),
                "custody_remaining": str(money(custody_remaining)),
                "advances_remaining": str(money(advances_remaining)),
            }
        )
    return owner_balances


def _owner_balances_batched(
    *,
    owners,
    waybills,
    metrics,
    as_of,
    company,
    branch,
    date_to,
    settled_waybills_by_as_of,
    claims_with_rows,
    claim_deductions,
    claims_with_settlements,
    claim_settlements_by_as_of,
    custodies_with_rows,
    custody_deductions,
    advances_with_rows,
    advance_deductions,
):
    """نفس أرصدة الأصحاب في عدد ثابت من الاستعلامات بدل استعلام لكل صاحب.

    نفس أرقام المسار القديم حرفيًا: نفس الفلاتر، ونفس قواعد «تسوية قديمة
    بلا سطور = تأمين كله» ودلالة as_of، ونفس «الباقي انتقل لمطالبة مستقلة».
    """
    del date_to  # المسار المجمّع يقرأ balances من دالة واحدة بدل نداءين لكل صاحب
    unsettled_by_owner = defaultdict(lambda: ZERO)
    for wb in waybills:
        if metrics[wb.pk]["status"] not in (Waybill.Status.DELIVERED, Waybill.Status.INVOICED):
            continue
        settled = wb.pk in settled_waybills_by_as_of if as_of else bool(wb.settlement_id)
        if settled:
            continue
        unsettled_by_owner[wb.owner_id] += compute_waybill_amounts(wb)["owner_gross"]

    claim_rows = defaultdict(list)
    custody_rows_by_owner = defaultdict(list)
    advance_rows = defaultdict(list)
    remainder_claims: set = set()
    balances: dict = {}
    if owners:
        owner_pks = [owner.pk for owner in owners]
        claims_batch = OwnerClaim.objects.filter(company=company, owner_id__in=owner_pks)
        custodies_batch = DriverCustody.objects.filter(company=company, owner_id__in=owner_pks)
        advances_batch = OwnerAdvance.objects.filter(company=company, owner_id__in=owner_pks)
        if branch is not None:
            claims_batch = claims_batch.filter(branch=branch)
            custodies_batch = custodies_batch.filter(branch=branch)
            advances_batch = advances_batch.filter(branch=branch)
        if as_of:
            claims_batch = claims_batch.filter(claim_date__lte=as_of).exclude(
                status__in=(OwnerClaim.Status.DRAFT, OwnerClaim.Status.REJECTED, OwnerClaim.Status.REVERSED)
            )
            custodies_batch = custodies_batch.filter(custody_date__lte=as_of).exclude(
                status=DriverCustody.Status.REVERSED
            )
            advances_batch = advances_batch.filter(advance_date__lte=as_of).exclude(
                status__in=(OwnerAdvance.Status.DRAFT, OwnerAdvance.Status.REVERSED)
            )
        else:
            claims_batch = claims_batch.exclude(
                status__in=(
                    OwnerClaim.Status.DRAFT,
                    OwnerClaim.Status.REJECTED,
                    OwnerClaim.Status.SETTLED,
                    OwnerClaim.Status.REVERSED,
                )
            )
            custodies_batch = custodies_batch.exclude(status=DriverCustody.Status.REVERSED)
            advances_batch = advances_batch.exclude(
                status__in=(OwnerAdvance.Status.DRAFT, OwnerAdvance.Status.REVERSED)
            )
        for claim in claims_batch:
            claim_rows[claim.owner_id].append(claim)
        for custody in custodies_batch:
            custody_rows_by_owner[custody.owner_id].append(custody)
        for advance in advances_batch:
            advance_rows[advance.owner_id].append(advance)
        claim_ids = [claim.pk for rows in claim_rows.values() for claim in rows]
        if claim_ids:
            remainder_qs = OwnerClaim.objects.filter(remainder_of_id__in=claim_ids)
            if as_of:
                remainder_qs = remainder_qs.filter(claim_date__lte=as_of)
            remainder_claims = set(
                remainder_qs.exclude(status__in=(OwnerClaim.Status.REVERSED, OwnerClaim.Status.REJECTED)).values_list(
                    "remainder_of_id", flat=True
                )
            )
        balances = _insurance_balances_by_owner(company, owner_pks, as_of or clock_today())

    owner_balances = []
    for owner in owners:
        unsettled = unsettled_by_owner.get(owner.pk, ZERO)
        claims_open = ZERO
        custody_remaining = ZERO
        advances_remaining = ZERO
        if as_of:
            for claim in claim_rows.get(owner.pk, ()):
                # استثناء قديم مقصود: مطالبة التأمين تُخصم من رصيد ٢٣٢٠ وقت
                # اعتمادها، و`amount_applied` هنا قيمة تاريخية ثابتة (تاريخ
                # المطالبة نفسه) لا حالة النهاردة.
                if claim.deduction_source == OwnerClaim.Source.INSURANCE:
                    applied = money(claim.amount_applied)
                elif claim.pk in claims_with_rows:
                    applied = claim_deductions.get(claim.pk, ZERO)
                elif claim.pk in claims_with_settlements:
                    applied = claim_settlements_by_as_of.get(claim.pk, ZERO)
                else:
                    applied = money(claim.amount_applied)
                if claim.pk in remainder_claims:
                    continue
                claims_open += max(money(claim.amount - applied), ZERO)
            custody_remaining = sum(
                (
                    max(
                        money(
                            c.amount
                            - (
                                custody_deductions.get(c.pk, ZERO)
                                if c.pk in custodies_with_rows
                                else c.amount_recovered
                            )
                        ),
                        ZERO,
                    )
                    for c in custody_rows_by_owner.get(owner.pk, ())
                ),
                ZERO,
            )
            advances_remaining = sum(
                (
                    max(
                        money(
                            a.amount
                            - (advance_deductions.get(a.pk, ZERO) if a.pk in advances_with_rows else a.amount_recovered)
                        ),
                        ZERO,
                    )
                    for a in advance_rows.get(owner.pk, ())
                ),
                ZERO,
            )
        else:
            claims_open = sum(
                (
                    ZERO if claim.pk in remainder_claims else claim.amount - claim.amount_applied
                    for claim in claim_rows.get(owner.pk, ())
                ),
                ZERO,
            )
            custody_remaining = sum(
                (c.amount - c.amount_recovered for c in custody_rows_by_owner.get(owner.pk, ())), ZERO
            )
            # المسودة لم تُصرف بعد ولا قيد لها: عدّها مستحقًا كان يُظهر على
            # صاحب العربية دينًا لم يقبضه (T-06).
            advances_remaining = sum((a.amount - a.amount_recovered for a in advance_rows.get(owner.pk, ())), ZERO)
        insurance, savings = balances.get(owner.pk, (ZERO, ZERO))
        owner_balances.append(
            {
                "id": owner.pk,
                "owner_id": owner.pk,
                "name": owner.name,
                "unsettled_entitlement": str(money(unsettled)),
                # تقرير لفترة ماضية يعرض رصيد التأمين بتاريخ نهايتها لا رصيد
                # اليوم (T-06).
                "insurance_balance": str(insurance),
                # NT-2 (دفعة ٣): رصيد الادخار (2321) بجانب التأمين (2320).
                "savings_balance": str(savings),
                "open_claims": str(money(claims_open)),
                "claims_remaining": str(money(claims_open)),
                "custody_remaining": str(money(custody_remaining)),
                "advances_remaining": str(money(advances_remaining)),
            }
        )
    return owner_balances


def _legacy_withholding_split(company, owner, as_of):
    """تركيب احتجازات صاحب العربية حتى تاريخ: (قديم بلا سطور، تأمين بسطور، ادخار بسطور).

    التسويات القديمة بلا سطور حجزتها كلها على 2320 بلا نوع — فهي "الوعاء
    المختلط". التسويات اللي لها سطور هي الدليل على التركيب الحقيقي.
    """
    settlements = (
        OwnerSettlement.objects.filter(
            company=company, owner=owner, status=OwnerSettlement.Status.POSTED, settlement_date__lte=as_of
        )
        .prefetch_related("lines__waybill")
        .order_by("settlement_date", "id")
    )
    legacy = ZERO
    insurance = ZERO
    savings = ZERO
    for settlement in settlements:
        lines = [line for line in settlement.lines.all() if line.reversed_at is None]
        if not lines:
            legacy += money(settlement.withholding_total)
            continue
        for line in lines:
            if line.waybill.withholding_type == OwnerAgreement.WithholdingType.SAVINGS:
                savings += money(line.withholding)
            else:
                insurance += money(line.withholding)
    return money(legacy), money(insurance), money(savings)


def _legacy_savings_row(company, supplier, as_of):
    """صف معاينة إعادة تصنيف الادخار لصاحب واحد: المبلغ والاتجاه والتفسير.

    مصدر حساب واحد للمعاينة والترحيل: الترحيل يعيد استدعاءه تحت القفل قبل
    قبول أي صف، فلا يمرّ صف قديم بمبلغ أكبر من المتبقي ولا حركة مكررة.
    None = لا احتجاز قديم على هذا الصاحب، فلا صف ولا اقتراح.
    """
    legacy, insurance, savings = _legacy_withholding_split(company, supplier, as_of)
    if legacy <= 0:
        return None
    basis = money(insurance + savings)
    if basis <= 0:
        # لا دليل على التركيب: لا نسبة تُخترع. يُعرض الصف للمستخدم
        # بلا مبلغ مقترح ولا يُرحَّل.
        return {
            "owner_id": supplier.pk,
            "owner_name": supplier.name,
            "legacy_withheld": str(legacy),
            "legacy_released": "0",
            "savings_ratio": None,
            "savings_in_legacy": "0",
            "savings_released_from_2320": "0",
            "proposed_amount": "0",
            "direction": "none",
            "note": "لا تسويات بسطور لنوع الاحتجاز — التركيب غير معروف، لا اقتراح.",
        }
    ratio = savings / basis
    released = money(
        InsuranceRelease.objects.filter(
            company=company,
            owner=supplier,
            status=InsuranceRelease.Status.POSTED,
            release_date__lte=as_of,
            kind=InsuranceRelease.Kind.INSURANCE,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    savings_in_legacy = money(legacy * ratio)
    savings_released = money(released * ratio)
    # ما رُحّل فعلًا بإعادة تصنيف سابقة لنفس الصاحب: يُخصم حتى لا
    # تتكرر نفس الحركة كل مرة تُفتح فيها المعاينة.
    already = money(
        -sum(
            (
                _entry_amount(entry, ("2321",))
                for entry in JournalEntry.objects.filter(
                    company=company,
                    source_type="legacy_savings_reclass",
                    source_id=str(supplier.pk),
                    status=JournalEntry.Status.POSTED,
                )
            ),
            ZERO,
        )
    )
    net = money(savings_in_legacy - savings_released - already)
    return {
        "owner_id": supplier.pk,
        "owner_name": supplier.name,
        "legacy_withheld": str(legacy),
        "legacy_released": str(released),
        "savings_ratio": str(ratio.quantize(Decimal("0.0001"))),
        "savings_in_legacy": str(savings_in_legacy),
        "savings_released_from_2320": str(savings_released),
        "already_reclassified": str(already),
        "proposed_amount": str(abs(net)),
        # موجب: الادخار ناقص في 2321 فيُنقل إليه (مدين 2320 / دائن 2321).
        # سالب: الادخار خرج من 2320 أكثر مما فيه فيُرَدّ إليه (عكسه).
        "direction": "to_savings" if net > 0 else ("to_insurance" if net < 0 else "none"),
        "balance_2320": str(insurance_balance(supplier, company, as_of=as_of)),
        "balance_2321": str(insurance_balance(supplier, company, as_of=as_of, kind=InsuranceRelease.Kind.SAVINGS)),
        "note": "تقدير نسبي من تركيب التسويات — يُرحَّل فقط بعد تأكيد صريح.",
    }


def preview_legacy_savings_reclassification(company, *, owner=None, as_of=None):
    """بند ٦٥: معاينة إعادة تصنيف ادخار ما قبل فصل 2320/2321 — بلا ترحيل.

    قبل الفصل كان النوعان يُحجزَان ويُصرفان على 2320 واحد. النتيجة: الجزء
    الادخاري من الاحتجازات القديمة قاعد على 2320، و2321 فاضي، وأي صرف
    ادخار قديم خرج من 2320 فيبقى 2321 ما بينقصش أبدًا.

    التقدير نسبي من تركيب التسويات الحديثة (اللي لها سطور): نسبة الادخار
    من إجمالي الاحتجاز. يُطبَّق على:
    - احتجازات الوعاء القديم → نصيب ادخار مكانه 2321 مش 2320,
    - صرفات قديمة (kind=INSURANCE قبل الفصل) → نصيب ادخار خرج من 2320.
    الصافي هو المبلغ المقترح وقيده، واتجاهه بيحدده.

    لا تُرحّل شيء من هنا: المعاينة أرقام وتفسير فقط، والترحيل بعد تأكيد.
    """
    as_of = as_of or clock_today()
    from partners.models import Supplier

    owners = Supplier.objects.filter(company=company).order_by("name")
    if owner is not None:
        owners = owners.filter(pk=owner.pk)
    rows = []
    for supplier in owners:
        row = _legacy_savings_row(company, supplier, as_of)
        if row is not None:
            rows.append(row)
    return {
        "as_of": str(as_of),
        "basis": "proportional_from_settlements",
        "basis_note": (
            "المبلغ المقترح تقدير نسبي: نسبة الادخار من تركيب احتجازات التسويات المرحّلة "
            "تُطبَّق على الوعاء القديم بلا سطور وعلى الصرفات القديمة المسجّلة تأمينًا. "
            "المعاينة لا ترحّل شيئًا."
        ),
        "rows": rows,
        "totals": {
            "proposed_to_savings": str(
                money(sum((Decimal(r["proposed_amount"]) for r in rows if r["direction"] == "to_savings"), ZERO))
            ),
            "proposed_to_insurance": str(
                money(sum((Decimal(r["proposed_amount"]) for r in rows if r["direction"] == "to_insurance"), ZERO))
            ),
        },
    }


@transaction.atomic
def post_legacy_savings_reclassification(company, *, row, actor=None, entry_date=None, confirmed=False):
    """بند ٦٥: ترحيل قيد إعادة تصنيف الادخار القديم بعد تأكيد المستخدم.

    row: صف من مخرج المعاينة كما هو (بمبلغه واتجاهه) — لا يُعاد اختراع
    المبلغ، فما رآه المستخدم هو ما يُرحَّل.

    لكن الصف لا يُصدَّق على عماه: بعد قفل الصاحب تُعاد المعاينة داخل نفس
    المعاملة، ويُرفض الصف لو مبلغه أكبر من المتبقي أو اتجاهه اتغيّر. بذلك
    لا يتضاعف الرصيد المنقول حين يصل نفس الصف القديم مرة ثانية — ضغطتان
    على «ترحيل»، أو معاينة محفوظة عند المستخدم رحّلها غيره من قبله.
    """
    if not confirmed:
        raise ValueError("إعادة تصنيف الادخار القديم تحتاج معاينة وتأكيدًا صريحًا — اعرض المعاينة أولًا ثم أكّد.")
    amount = money(Decimal(str(row.get("proposed_amount") or 0)))
    direction = row.get("direction")
    if amount <= 0 or direction not in ("to_savings", "to_insurance"):
        raise ValueError("صف المعاينة بلا مبلغ أو اتجاه — لا قيد.")
    owner = _lock_owner(int(row["owner_id"]), company)
    # الحارس: المتبقي محسوب الآن وتحت القفل بنفس حساب المعاينة، لا بقيمة
    # الصف. صف سبق ترحيله كاملًا متبقّيه صفر، فيُرفض بدل أن يُكرَّر.
    fresh = _legacy_savings_row(company, owner, clock_today())
    remaining = money(Decimal(str(fresh["proposed_amount"]))) if fresh else ZERO
    fresh_direction = fresh["direction"] if fresh else "none"
    if remaining <= 0 or fresh_direction != direction:
        raise ValueError(
            "لا يوجد متبقٍ لإعادة تصنيفه لهذا الصاحب بالاتجاه المطلوب — القيد سبق ترحيله. "
            "افتح المعاينة من جديد قبل أي ترحيل تالٍ."
        )
    if amount > remaining:
        raise ValueError(
            f"المبلغ في صف المعاينة ({amount}) أكبر من المتبقي الآن ({remaining}) — "
            "أعد فتح المعاينة وارحّل المبلغ المعروض."
        )
    debit_account, credit_account = (
        (owner_insurance_account(company), owner_savings_account(company))
        if direction == "to_savings"
        else (owner_savings_account(company), owner_insurance_account(company))
    )
    entry = post_journal(
        company=company,
        entry_date=entry_date or clock_today(),
        description=f"إعادة تصنيف ادخار قديم — {owner.name}",
        lines=[
            {"account": debit_account, "debit": amount},
            {"account": credit_account, "credit": amount},
        ],
        source_type="legacy_savings_reclass",
        source_id=str(owner.pk),
        created_by=actor,
    )
    _log(
        actor,
        company,
        "reclassify_savings",
        "supplier",
        owner,
        owner.name,
        {"amount": str(amount), "direction": direction, "journal_entry_id": entry.pk},
    )
    return entry


def _settlement_withholding_by_kind(settlement) -> dict:
    """احتجاز التسوية مقسومًا بنوع البوليصة — بنفس تقسيم `insurance_balance`.

    التسوية القديمة بلا سطور تُحسب كلها تأمينًا كما في الرصيد، فلا يختلف
    الحارس عن الحساب الذي يحمي رصيده.
    """
    totals = {InsuranceRelease.Kind.INSURANCE: ZERO, InsuranceRelease.Kind.SAVINGS: ZERO}
    lines = [line for line in settlement.lines.select_related("waybill") if line.reversed_at is None]
    if not lines:
        totals[InsuranceRelease.Kind.INSURANCE] = money(settlement.withholding_total)
        return totals
    for line in lines:
        kind = (
            InsuranceRelease.Kind.SAVINGS
            if line.waybill.withholding_type == OwnerAgreement.WithholdingType.SAVINGS
            else InsuranceRelease.Kind.INSURANCE
        )
        totals[kind] = money(totals[kind] + line.withholding)
    return totals


def _lock_owner(owner_id, company):
    """قفل موحّد على صف صاحب العربية لكل عملية تخصم من رصيد تأمينه.

    الصرف واعتماد المطالبة وعكس التسوية تتسلسل على هذا القفل، فالثاني
    يقرأ الرصيد بعد التزام الأول ولا يتجاوز مجموع الخصم المتاح.
    """
    from partners.models import Supplier

    return Supplier.objects.select_for_update().get(pk=owner_id, company=company)


def _claim_destination_account(company, claim):
    # مطالبة لصالح الشركة على الشاحن: التزام مصروفات مستحقة (الربط ثم
    # ٢١٢٠)؛ وتعويض لنا: إيراد آخر ٤٢٠٠ (حساب داخلي بلا ربط).
    if claim.destination == OwnerClaim.Destination.SHIPPER:
        return accrued_expense_account(company)
    return bank_income_account(company)


@transaction.atomic
def approve_claim(claim_id, *, company, actor=None):
    claim = (
        OwnerClaim.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "waybill")
        .get(pk=claim_id, company=company)
    )
    if claim.status != OwnerClaim.Status.DRAFT:
        raise ValueError("المطالبة ليست مسودة.")
    # مطالبة على بوليصة فرع آخر: اعتمادها يرحّل قيدًا على فرع المطالبة عن
    # خصم يخص بوليصة فرع آخر، ثم تُخصم في تسوية لا تخص البوليصة.
    if claim.waybill_id and claim.branch_id and claim.waybill.branch_id and claim.waybill.branch_id != claim.branch_id:
        raise ValueError("بوليصة المطالبة في فرع آخر — لا تُعتمد مطالبة عابرة للفروع.")
    assert_not_self_approval(claim.company_id, claim.created_by_id, actor)
    if claim.amount <= 0 or not claim.reason.strip():
        raise ValueError("المطالبة تحتاج مبلغًا موجبًا وسببًا موثقًا.")
    if claim.deduction_source == OwnerClaim.Source.INSURANCE:
        claim.owner = _lock_owner(claim.owner_id, claim.company)
        # رصيد التأمين في **تاريخ المطالبة** لا اليوم (T-01): مطالبة بتاريخ
        # سابق للتسوية التي كوّنت الرصيد كانت تُخصم من رصيد لم يكن موجودًا
        # بعد، فيصير 2320 مدينًا في سنة سابقة (وتُقفل عليها) بدل أن تُخصم
        # من رصيد لاحق.
        balance = money(insurance_balance(claim.owner, claim.company, as_of=claim.claim_date))
        # المطالبة تُخصم من التأمين بقدر المتاح، لا كل شيء أو لا شيء: كان
        # رصيد أقل من المطالبة يرفض الاعتماد كله، فيبقى الخصم معلّقًا على
        # رصيد لا يزيد إلا بتسويات جديدة. الآن يُخصم المتاح من التأمين،
        # والباقي يُسجَّل مطالبة مستقلة مصدرها التسوية (نفس المبلغ والسبب
        # ومرجع المطالبة الأصلية) فتُخصم لاحقًا في تسوية صاحب العربية.
        applied = money(min(claim.amount, max(balance, ZERO)))
        if applied > 0:
            claim.journal_entry = post_journal(
                company=claim.company,
                entry_date=claim.claim_date,
                description=f"خصم مطالبة من تأمين صاحب العربية {claim.owner.name}: {claim.reason}",
                lines=[
                    {"account": owner_insurance_account(claim.company), "debit": applied},
                    {"account": _claim_destination_account(claim.company, claim), "credit": applied},
                ],
                source_type="owner_claim_insurance",
                source_id=str(claim.pk),
                created_by=actor,
                branch=claim.branch,
            )
        claim.amount_applied = applied
        if applied >= claim.amount:
            claim.status = OwnerClaim.Status.SETTLED
        elif applied > 0:
            claim.status = OwnerClaim.Status.PARTIAL
        else:
            # لا رصيد تأمين إطلاقًا: المطالبة كلها تتحول لمصدر التسوية
            # (معتمدة بلا قيد ولا مطالبة باقي منفصلة) — لا PARTIAL بلا قيد
            # وإلا استحال عكسها بحارس «بلا قيد مرحّل».
            claim.status = OwnerClaim.Status.APPROVED
            claim.deduction_source = OwnerClaim.Source.SETTLEMENT
        if 0 < applied < claim.amount:
            remainder = money(claim.amount - applied)
            OwnerClaim.objects.create(
                company=claim.company,
                branch=claim.branch,
                waybill=claim.waybill,
                owner=claim.owner,
                kind=claim.kind,
                amount=remainder,
                reason=f"{claim.reason} — باقي المطالبة #{claim.pk} بعد خصم {applied} من التأمين/الادخار",
                deduction_source=OwnerClaim.Source.SETTLEMENT,
                destination=claim.destination,
                claim_date=claim.claim_date,
                status=OwnerClaim.Status.APPROVED,
                remainder_of=claim,
                # اعتماد ذاتي مقروء: المنشئ هو منشئ الأصل، والمعتمد هو الفاعل.
                created_by=claim.created_by,
                approved_by=actor,
                approved_at=timezone.now(),
            )
    else:
        claim.status = OwnerClaim.Status.APPROVED
    claim.approved_by = actor
    claim.approved_at = timezone.now()
    claim.save()
    _log(actor, claim.company, "approve", "owner_claim", claim, str(claim.amount), {"owner": claim.owner_id})
    return claim


@transaction.atomic
def reject_claim(claim_id, *, company, actor=None):
    claim = OwnerClaim.objects.select_for_update().get(pk=claim_id, company=company)
    if claim.status != OwnerClaim.Status.DRAFT:
        raise ValueError("لا يمكن رفض مطالبة ليست مسودة.")
    claim.status = OwnerClaim.Status.REJECTED
    claim.save(update_fields=["status", "updated_at"])
    _log(actor, claim.company, "reject", "owner_claim", claim, str(claim.amount), {"owner": claim.owner_id})
    return claim


def _deduction_in_settlement(**filters):
    """أول خصم مسجَّل على المستند في تسوية — الدليل الدائم على الخصم.

    صف SettlementDeduction هو ما يزيد amount_recovered/amount_applied،
    ويبقى قائمًا ما دامت التسوية مرحّلة؛ عكس التسوية يوسمه reversed_at
    ويعيد الرصيد. الصف الموسوم يبقى للسجل فقط، فلا يُحتسب خصمًا قائمًا:
    الفلتر على حالة التسوية هو ما يمنع مطالبة عُكست تسويتها من الرفض
    الدائم بعدها (BUG-M068).
    """
    return (
        SettlementDeduction.objects.filter(**filters)
        # فلتر حالة التسوية هو اللي بيحسم النهاردة (واختبار العكس بيغطيه)؛
        # فلتر الوسم بيحفظ الشرط: الخصم الموسوم مش خصم قائم، لو اتفتح مسار
        # بيعكس خصمًا واحدًا بلا عكس التسوية.
        .filter(reversed_at__isnull=True, settlement__status=OwnerSettlement.Status.POSTED)
        .select_related("settlement")
        .order_by("id")
        .first()
    )


def _assert_not_deducted(label, *, deduction, amount_applied):
    """يرفض عكس مستند سبق خصمه في تسوية: الخصم أثر مستقل يُعكس أولًا."""
    if deduction is None and money(amount_applied) <= 0:
        return
    number = (deduction.settlement.number if deduction is not None else "") or ""
    suffix = f" في التسوية {number}" if number else " في تسوية"
    raise ValueError(f"{label} مخصومة{suffix} — اعكس التسوية أولًا ثم اعكسها.")


@transaction.atomic
def reverse_owner_claim(claim_id, *, company, actor=None, entry_date=None):
    """عكس مطالبة معتمدة — يُلغي اعتمادها ويردّ قيدها إن كان من التأمين.

    مطالبة التأمين تُرحّل عند الاعتماد Dr 2320 / Cr 2120 أو 4200 وتصبح
    SETTLED بلا مسار رجوع، فيبقى تأمين صاحب العربية محتجزًا في 2320؛
    العكس يردّ القيد ويُفرغ amount_applied فيعود الرصيد كما كان قبلها.
    """
    claim = (
        OwnerClaim.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "waybill", "journal_entry")
        .get(pk=claim_id, company=company)
    )
    if claim.status == OwnerClaim.Status.REVERSED:
        raise ValueError("المطالبة معكوسة بالفعل — لا يمكن عكسها مرة أخرى.")
    if claim.status in (OwnerClaim.Status.DRAFT, OwnerClaim.Status.REJECTED):
        raise ValueError("لا يمكن عكس مطالبة لم تُعتمد ولم يُرحَّل لها قيد.")
    # مطالبة باقي حية على هذه المطالبة: عكسها وحدها يترك صاحب العربية مدينًا
    # لمطالبة أُلغيت. تُعكس مطالبة الباقي أولًا (أو تُرفض/تُسوّى).
    live_remainder = claim.remainder_claims.exclude(
        status__in=(OwnerClaim.Status.REVERSED, OwnerClaim.Status.REJECTED)
    ).first()
    if live_remainder is not None:
        raise ValueError(
            f"لهذه المطالبة مطالبة باقي حية (#{live_remainder.pk}) — اعكس مطالبة الباقي أولًا ثم اعكس الأصلية."
        )
    # amount_applied لمطالبة التأمين يأتي من اعتمادها نفسه لا من تسوية،
    # فحارس التسوية يقرأ المخصوم فعلًا من التسويات لمطالبات التسوية فقط.
    posted_settlement = OwnerClaimSettlement.objects.filter(
        claim=claim, status=OwnerClaimSettlement.Status.POSTED
    ).first()
    if posted_settlement is not None:
        raise ValueError("المطالبة مسدَّدة للشركة المشحون لها — اعكس تسوية المطالبة أولًا ثم اعكسها.")
    applied_in_settlement = claim.amount_applied if claim.deduction_source == OwnerClaim.Source.SETTLEMENT else ZERO
    _assert_not_deducted(
        "المطالبة", deduction=_deduction_in_settlement(claim=claim), amount_applied=applied_in_settlement
    )
    if claim.deduction_source == OwnerClaim.Source.INSURANCE:
        claim.owner = _lock_owner(claim.owner_id, claim.company)
        # صرف نقدي لاحق من رصيد التأمين نفسه قد يكون دفع المبلغ المطالب به؛
        # يُعكس الصرف أولًا ثم تُعكس المطالبة — نفس قاعدة عكس التسوية/الصرف.
        later_release = (
            InsuranceRelease.objects.filter(
                company=claim.company,
                owner_id=claim.owner_id,
                status=InsuranceRelease.Status.POSTED,
                release_date__gte=claim.claim_date,
            )
            .order_by("release_date", "id")
            .first()
        )
        if later_release is not None:
            raise ValueError(
                "لا يمكن عكس المطالبة لأن رصيد التأمين/الادخار صُرف نقدًا بعدها "
                f"({later_release.release_date}) — اعكس صرف التأمين أولًا."
            )
        # مطالبة بصفر مخصوم (لا رصيد تأمين وقت الاعتماد) لا قيد لها: تُعكس
        # بلا قيد بدل أن تبقى PARTIAL للأبد.
        if claim.journal_entry_id is None:
            if money(claim.amount_applied) != ZERO:
                raise ValueError("مطالبة التأمين بلا قيد مرحّل — لا يوجد قيد لعكسه.")
        else:
            reverse_journal(
                claim.journal_entry,
                created_by=actor,
                entry_date=_reversal_entry_date(claim.journal_entry, entry_date, label="عكس المطالبة"),
            )
        claim.amount_applied = ZERO
    claim.status = OwnerClaim.Status.REVERSED
    claim.save(update_fields=["amount_applied", "status", "updated_at"])
    _log(actor, claim.company, "reverse", "owner_claim", claim, str(claim.amount), {"owner": claim.owner_id})
    return claim


def owner_claim_shipper_outstanding(claim, *, posted_settlements=None):
    """Deducted from the owner, less posted payments and explicit write-offs."""
    if claim.destination != OwnerClaim.Destination.SHIPPER:
        return ZERO
    if posted_settlements is None:
        queryset = OwnerClaimSettlement.objects.filter(claim=claim, status=OwnerClaimSettlement.Status.POSTED)
        totals = queryset.aggregate(amount=Sum("amount"), written_off=Sum("write_off"))
        consumed = (totals["amount"] or ZERO) + (totals["written_off"] or ZERO)
    else:
        consumed = sum((row.amount + row.write_off for row in posted_settlements), ZERO)
    return money(claim.amount_applied - consumed)


PAYOUT_APPROVAL_DEFAULT_THRESHOLD = Decimal("50000")


def payout_approval_threshold(company):
    """حد اعتماد صرف النقل للشركة — صفر تعني البوابة مطفية تمامًا."""
    from accounting.models import AccountingSettings

    value = (
        AccountingSettings.objects.filter(company=company)
        .values_list("logistics_payout_approval_threshold", flat=True)
        .first()
    )
    return money(value) if value is not None else PAYOUT_APPROVAL_DEFAULT_THRESHOLD


def _assert_payout_approval(
    company, *, doc_type, document_id, amounts, label, threshold, actor, resource, obj, permission_hint=""
):
    """بوابة الصرف/الشطب: فوق الحد يلزم اعتماد مالي معتمد، والقرار يُسجَّل.

    amounts: الأجزاء المطلوب تغطيتها (شطب/صرف) — يُغطّى أكبرها.
    """
    from approvals.services import approved_request_covering, require_approved_request

    needed = max([money(value) for value in amounts.values()] or [Decimal("0")])
    limit = money(threshold) if threshold is not None else ZERO
    gated = limit > 0 and needed >= limit
    request = None
    outcome = "below_threshold"
    if gated:
        request = approved_request_covering(company, doc_type, document_id, needed)
        outcome = "approved" if request is not None else "refused"
    # قرار البوابة يُسجَّل قبل التنفيذ: الرفض يرفع استثناءً يتراجع بالمعاملة،
    # فالكتابة هنا في مسار غير معامَلي كي يبقى أثر الرفض في التدقيق.
    _log(
        actor,
        company,
        "approval_gate",
        resource,
        obj,
        str(needed),
        {
            "gate": "payout_approval",
            "label": label,
            "amount": str(needed),
            "threshold": str(limit),
            "outcome": outcome,
            "request": request.pk if request is not None else None,
            "components": {key: str(money(value)) for key, value in amounts.items()},
            "permission": permission_hint or "approvals:approve",
        },
    )
    if not gated:
        return None
    return require_approved_request(company, doc_type, document_id, needed, label=label, threshold=limit)


def _guard_payout(doc, *, doc_type, amounts, label, actor, resource):
    """بوابة الحد لأي صرف/شطب — قبل أي معاملة (الفصل على فعل الاعتماد)."""
    _assert_payout_approval(
        doc.company,
        doc_type=doc_type,
        document_id=doc.pk,
        amounts=amounts,
        label=label,
        threshold=payout_approval_threshold(doc.company),
        actor=actor,
        resource=resource,
        obj=doc,
    )


def _guard_claim_settlement(claim, *, company, method, amount, write_off, actor):
    """فصل المهام وبوابة الاعتماد على تسوية المطالبة — قبل أي معاملة.

    تُستدعى خارج معاملة الترحيل كي يبقى أثر قرار الرفض في سجل التدقيق.
    """
    from approvals.models import FinancialApprovalRequest

    assert_not_self_approval(company.pk, claim.created_by_id, actor)
    threshold = payout_approval_threshold(company)
    payout_amount = money(amount) if method == OwnerClaimSettlement.Method.TREASURY else ZERO
    write_off_amount = ZERO
    if write_off:
        outstanding = owner_claim_shipper_outstanding(claim)
        write_off_amount = max(money(outstanding) - money(amount), ZERO)
    _assert_payout_approval(
        company,
        doc_type=FinancialApprovalRequest.DocType.OWNER_CLAIM_SETTLEMENT,
        document_id=claim.pk,
        amounts={"شطب فرق التسوية": write_off_amount, "صرف التسوية من الخزينة": payout_amount},
        label=f"تسوية المطالبة {getattr(claim, 'number', '') or claim.pk}",
        threshold=threshold,
        actor=actor,
        resource="owner_claim",
        obj=claim,
    )


def settle_owner_claim(
    claim_id,
    *,
    company,
    method,
    amount,
    settlement_date=None,
    treasury_account=None,
    invoice=None,
    write_off=False,
    notes="",
    actor=None,
) -> OwnerClaimSettlement:
    """تسوية مطالبة مستحقة للشركة المشحون لها — بعد فحص الفصل والاعتماد.

    الفحص (فصل الأدوار + بوابة الحد) يجري خارج معاملة الترحيل كي يبقى أثر
    قرار الرفض في سجل التدقيق، ثم ينتقل التنفيذ إلى المعاملة الذرية.
    """
    claim = OwnerClaim.objects.filter(pk=claim_id, company=company).select_related("owner", "waybill").first()
    if claim is None:
        raise ValueError("المطالبة غير موجودة.")
    _guard_claim_settlement(claim, company=company, method=method, amount=amount, write_off=write_off, actor=actor)
    return _settle_owner_claim_atomic(
        claim_id,
        company=company,
        method=method,
        amount=amount,
        settlement_date=settlement_date,
        treasury_account=treasury_account,
        invoice=invoice,
        write_off=write_off,
        notes=notes,
        actor=actor,
    )


@transaction.atomic
def _settle_owner_claim_atomic(
    claim_id,
    *,
    company,
    method,
    amount,
    settlement_date=None,
    treasury_account=None,
    invoice=None,
    write_off=False,
    notes="",
    actor=None,
) -> OwnerClaimSettlement:
    """تسوية مطالبة مستحقة للشركة المشحون لها — تقفل ٢١٢٠ بخصم أو صرف.

    الالتزام على ٢١٢٠ لا يُرحَّل إلا حين تُخصم المطالبة فعلًا من مستحقات
    صاحب العربية: خصمًا في تسويته (SETTLEMENT) أو من تأمينه عند الاعتماد
    (INSURANCE) — في هذه الحالة ``amount_applied`` هو الرصيد الدائن القائم
    على ٢١٢٠. لذلك لا تُسوَّى المطالبة قبل خصمها: التسوية قبل الخصم تخصم
    ٢١٢٠ بلا رصيد دائن فيصير مدينًا (أصلًا وهميًا) وتُقفل المطالبة بلا
    خصم فيُدفع لصاحب العربية كاملًا وتتحمل الشركة المبلغ.

    يُحسب المتاح بعد طرح صافي التسويات المرحّلة السابقة من المخصوم
    التراكمي. يمكن سداد خصم جديد بعد سداد سابق، لكن لا يُدفع المبلغ
    مرتين. حالة المطالبة نفسها تبقى تعبّر عن الخصم من صاحب العربية.
    """
    amount = money(amount)
    settlement_date = assert_not_future(settlement_date or clock_today(), label="تاريخ تسوية المطالبة")
    claim = (
        OwnerClaim.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "waybill")
        .get(pk=claim_id, company=company)
    )
    # نفس حارس الفصل والبوابة داخل المعاملة: أي مسار يتخطى الفحص الخارجي
    # (نداء مباشر للخدمة) يمرّ به هنا أيضًا.
    assert_not_self_approval(company.pk, claim.created_by_id, actor)
    if claim.destination != OwnerClaim.Destination.SHIPPER:
        raise ValueError("التسوية تخص المطالبات المستحقة للشركة المشحون لها (٢١٢٠) فقط.")
    if claim.status in (OwnerClaim.Status.DRAFT, OwnerClaim.Status.REJECTED, OwnerClaim.Status.REVERSED):
        raise ValueError("لا يمكن تسوية مطالبة مسودة أو مرفوضة أو معكوسة.")
    if amount <= 0:
        raise ValueError("مبلغ التسوية يجب أن يكون أكبر من صفر.")
    # المخصوم فعلًا هو الرصيد الدائن على ٢١٢٠ — لا مبلغ المطالبة كاملًا.
    deducted = money(claim.amount_applied)
    if deducted <= 0:
        raise ValueError(
            "المطالبة لم تُخصم بعد من مستحقات صاحب العربية — اخصمها في تسويته أولًا ثم سدّدها للشركة المشحون لها."
        )
    outstanding = owner_claim_shipper_outstanding(claim)
    if amount > outstanding:
        raise ValueError(f"مبلغ التسوية ({amount}) يتجاوز المخصوم المتاح للسداد بعد التسويات السابقة ({outstanding}).")
    difference = money(outstanding - amount)
    # السداد الجزئي مسموح: الباقي يبقى دائنًا على ٢١٢٠ (مال الشركة)، ولا
    # يُحوَّل إلى إيراد ٤٢٠٠ إلا بشطب صريح بسببه. اشتراط write_off لكل
    # سداد ناقص كان يحوّل فرقًا حقيقيًا إلى ربح بضغطة زر.
    # write_off على مبلغ يغطي المخصوم بالكامل لا فرق فيه: يُتجاهل بلا خطأ.
    write_off = bool(write_off and difference > 0)
    if write_off and not (notes or "").strip():
        raise ValueError("الشطب يحتاج سببًا مكتوبًا في الملاحظات — لا شطب صامت.")
    liability = accrued_expense_account(company)
    settlement = OwnerClaimSettlement(
        company=company,
        branch=claim.branch,
        claim=claim,
        owner=claim.owner,
        method=method,
        amount=amount,
        write_off=difference if write_off else Decimal("0"),
        settlement_date=settlement_date,
        notes=notes or "",
        created_by=actor,
    )
    if method == OwnerClaimSettlement.Method.DISCOUNT:
        if invoice is None:
            raise ValueError("اختر فاتورة نقل للخصم عليها.")
        invoice = SalesInvoice.objects.select_for_update(of=("self",)).get(pk=invoice.pk, company=company)
        if invoice.status != SalesInvoice.Status.POSTED:
            raise ValueError("فاتورة الخصم يجب أن تكون مرحّلة.")
        shipper_id = claim.waybill.shipper_id if claim.waybill_id else None
        if shipper_id is None:
            raise ValueError("المطالبة غير مربوطة ببوليصة — لا يُعرف المشحون له لخصم الفاتورة عليه.")
        if invoice.customer_id != shipper_id:
            raise ValueError("فاتورة الخصم ليست للشركة المشحون لها في المطالبة.")
        # الخصم على فاتورة نقل لنفس الفرع فقط: فاتورة مبيعات عادية أو فرع
        # آخر لا تخص ذمة النقل، وخصمها يقلب ذمة لا علاقة لها بالمطالبة.
        if not Waybill.objects.filter(company=company, sales_invoice=invoice).exists():
            raise ValueError("الخصم يكون على فاتورة نقل مرتبطة ببوليصة — هذه الفاتورة ليست فاتورة نقل.")
        if claim.branch_id and invoice.branch_id and claim.branch_id != invoice.branch_id:
            raise ValueError("فاتورة الخصم من فرع آخر غير فرع المطالبة.")
        # سقف الخصم = متبقي الفاتورة الصافي من خريطة السداد. الخريطة بقت
        # تشمل خصومات المطالبات المرحّلة (claim_discounts_by_invoice في
        # خطاف retail)، فتُطرح مرة واحدة هناك — لا طرح يدوي هنا وإلا
        # خُصمت مرتين. الشطب لا يخفّض ١١٠٠ فلا يدخل السقف.
        from retail.services import sales_invoice_payment_map

        available = money(
            sales_invoice_payment_map(company, [invoice]).get(invoice.pk, {}).get("remaining_amount", ZERO)
        )
        requested = money(amount + (difference if write_off else ZERO))
        if requested > available:
            raise ValueError(
                f"مبلغ الخصم ({requested}) يتجاوز متبقي الفاتورة القابل للخصم ({available}) — "
                "الخصم لا يسبق تحصيلًا ولا يقلب الذمة دائنة."
            )
        settlement.branch = invoice.branch or settlement.branch
        settlement.sales_invoice = invoice
        lines = [
            {"account": liability, "debit": amount + settlement.write_off, "credit": Decimal("0")},
            {"account": customer_control_account(company), "debit": Decimal("0"), "credit": amount},
        ]
        if settlement.write_off > 0:
            lines.append(
                {
                    "account": bank_income_account(company),
                    "debit": Decimal("0"),
                    "credit": settlement.write_off,
                }
            )
        settlement.journal_entry = post_journal(
            company=company,
            entry_date=settlement_date,
            description=f"تسوية مطالبة صاحب العربية {claim.owner.name} بخصم على فاتورة {invoice.number or invoice.pk}",
            lines=lines,
            source_type="owner_claim_settlement",
            source_id=str(claim.pk),
            created_by=actor,
            branch=settlement.branch,
        )
    elif method == OwnerClaimSettlement.Method.TREASURY:
        if treasury_account is None:
            raise ValueError("اختر حساب الخزينة للصرف منه.")
        assert_treasury_in_branch(treasury_account, claim.branch)
        settlement.treasury_account = treasury_account
        transaction = post_treasury_transaction(
            company=company,
            treasury_account=treasury_account,
            kind="PAYMENT",
            amount=amount,
            transaction_date=settlement_date,
            description=f"تسوية مطالبة صاحب العربية {claim.owner.name}: {claim.reason}"[:255],
            counterpart_account=liability,
            created_by=actor,
            branch=claim.branch,
            journal_source_type="owner_claim_settlement",
            journal_source_id=str(claim.pk),
        )
        settlement.treasury_transaction = transaction
        settlement.journal_entry = transaction.journal_entry
        if settlement.write_off > 0:
            settlement.write_off_journal_entry = post_journal(
                company=company,
                entry_date=settlement_date,
                description=f"فرق تسوية مطالبة صاحب العربية {claim.owner.name} على الفروقات",
                lines=[
                    {"account": liability, "debit": settlement.write_off, "credit": Decimal("0")},
                    {
                        "account": bank_income_account(company),
                        "debit": Decimal("0"),
                        "credit": settlement.write_off,
                    },
                ],
                source_type="owner_claim_settlement_writeoff",
                source_id=str(claim.pk),
                created_by=actor,
                branch=claim.branch,
            )
    else:
        raise ValueError("طريقة التسوية غير معروفة — خصم على فاتورة أو صرف من الخزينة.")
    settlement.save()
    # لا مساس بتقدّم الخصم في المطالبة: status/amount_applied يخصّان خصمها من
    # صاحب العربية، ومستند التسوية نفسه هو إثبات إقفالها مع الشركة المشحون لها.
    _log(
        actor,
        company,
        "settle",
        "owner_claim",
        claim,
        str(amount),
        {"owner": claim.owner_id, "method": method, "settlement": settlement.pk},
    )
    return settlement


@transaction.atomic
def reverse_owner_claim_settlement(settlement_id, *, company, actor=None, entry_date=None) -> OwnerClaimSettlement:
    """عكس سداد مطالبة للشركة المشحون لها — يفتح المطالبة للسداد من جديد.

    التسوية تقفل ٢١٢٠ بمدين مقابل ١١٠٠ أو الخزينة (والفرق على ٤٢٠٠)؛ بلا
    عكس يبقى خطأ المبلغ أو الطريقة بلا إصلاح. العكس يردّ حركة الخزينة
    وقيدها (أو قيد الخصم)، ويردّ قيد فرق الشطب، ويوسم المستند REVERSED
    فيُسمح بتسوية جديدة صحيحة. لا يُعكس مستند معكوس، ولا يُعكس ما لم يبق
    خصمه قائمًا على صاحب العربية — وإلا صار ٢١٢٠ مدينًا بلا رصيد دائن.
    """
    from treasury.services import reverse_treasury_transaction

    settlement = (
        OwnerClaimSettlement.objects.select_for_update(of=("self",))
        .select_related("claim", "company", "treasury_transaction", "journal_entry", "write_off_journal_entry")
        .get(pk=settlement_id, company=company)
    )
    if settlement.status != OwnerClaimSettlement.Status.POSTED:
        raise ValueError("تسوية المطالبة معكوسة بالفعل — لا تُعكس مرتين.")
    claim = OwnerClaim.objects.select_for_update().get(pk=settlement.claim_id)
    needed = money(settlement.amount + settlement.write_off)
    if money(claim.amount_applied) < needed:
        raise ValueError(
            "لا يمكن عكس التسوية: خصم المطالبة من صاحب العربية لم يبق قائمًا "
            f"(المخصوم {claim.amount_applied} والمطلوب {needed}) — أعد الخصم أولًا."
        )
    if settlement.treasury_transaction_id:
        # الحركة تحمل قيدها؛ عكسها من مستندها يردّ النقد والقيد معًا.
        reverse_treasury_transaction(settlement.treasury_transaction, created_by=actor, from_document=True)
    elif settlement.journal_entry_id and settlement.journal_entry.status == "POSTED":
        reverse_journal(
            settlement.journal_entry,
            created_by=actor,
            entry_date=_reversal_entry_date(settlement.journal_entry, entry_date, label="عكس سداد المطالبة"),
        )
    if settlement.write_off_journal_entry_id and settlement.write_off_journal_entry.status == "POSTED":
        reverse_journal(
            settlement.write_off_journal_entry,
            created_by=actor,
            entry_date=_reversal_entry_date(settlement.write_off_journal_entry, entry_date, label="عكس شطب المطالبة"),
        )
    settlement.status = OwnerClaimSettlement.Status.REVERSED
    settlement.reversed_at = timezone.now()
    settlement.reversed_by = actor
    settlement.save(update_fields=["status", "reversed_at", "reversed_by"])
    _log(
        actor,
        company,
        "reverse",
        "owner_claim_settlement",
        settlement,
        str(settlement.amount),
        {"claim": claim.pk, "owner": claim.owner_id, "method": settlement.method},
    )
    return settlement


def _treasury_for(company, treasury_account_id, *, required=True):
    if not treasury_account_id:
        if required:
            raise ValueError("اختر حساب الخزينة.")
        return None
    account = TreasuryAccount.objects.filter(pk=treasury_account_id, company=company, is_active=True).first()
    if account is None:
        raise ValueError("حساب الخزينة غير موجود في هذه الشركة.")
    return account


@transaction.atomic
def issue_driver_custody(
    *, company, branch, waybill, driver, owner, amount, custody_date, treasury_account, notes="", actor=None
):
    amount = money(amount)
    if amount <= 0:
        raise ValueError("مبلغ العهدة يجب أن يكون أكبر من صفر.")
    custody_date = assert_not_future(custody_date, label="تاريخ عهدة السائق")
    if driver.company_id != company.pk or owner.company_id != company.pk:
        raise ValueError("السائق وصاحب العربية يجب أن يتبعا نفس الشركة.")
    if driver.owner_id and driver.owner_id != owner.pk:
        raise ValueError("السائق تابع لصاحب عربية آخر.")
    if waybill is not None and (waybill.company_id != company.pk or waybill.owner_id != owner.pk):
        raise ValueError("البوليصة لا تتبع صاحب العربية المحدد.")
    # عهدة على فرع غير فرع البوليصة تُخصم في تسوية فرع آخر؛ فرع البوليصة
    # هو المرجع عند وجود بوليصة.
    if waybill is not None and waybill.branch_id and branch is not None:
        branch_id = getattr(branch, "pk", branch)
        if branch_id != waybill.branch_id:
            raise ValueError("فرع العهدة لا يطابق فرع البوليصة — اختر فرع البوليصة أو بوليصة من نفس الفرع.")
    # حساب الخزينة من فرع المستند نفسه: الحركة تُنشئ قيدها على فرع المستند
    # بينما الرصيد يتغيّر في خزينة فرع آخر، فينفصل المستند عن حركته النقدية.
    assert_treasury_in_branch(treasury_account, branch)
    custody = DriverCustody.objects.create(
        company=company,
        branch=branch,
        waybill=waybill,
        driver=driver,
        owner=owner,
        amount=amount,
        custody_date=custody_date or clock_today(),
        treasury_account=treasury_account,
        notes=notes or "",
        created_by=actor,
    )
    custody.treasury_transaction = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=custody.custody_date,
        description=f"عهدة سائق {driver.name} — صاحب العربية {owner.name}"
        + (f" — بوليصة {waybill.number}" if waybill else ""),
        counterpart_account=driver_custody_account(company),
        created_by=actor,
    )
    custody.save(update_fields=["treasury_transaction", "updated_at"])
    _log(actor, company, "create", "driver_custody", custody, str(amount), {"driver": driver.pk})
    return custody


@transaction.atomic
def reverse_driver_custody(custody_id, *, company, actor=None, entry_date=None):
    """عكس عهدة سائق صُرفت بالخطأ: ردّ حركة الخزينة وقيدها وإلغاء العهدة.

    عهدة سبق خصم جزء منها في تسوية لا تُعكس: الخصم أثر محاسبي مستقل في
    التسوية، فيُعكس القيد أولًا ثم تُعكس العهدة نفسها.
    """
    custody = (
        DriverCustody.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "driver", "treasury_account", "treasury_transaction")
        .get(pk=custody_id, company=company)
    )
    if custody.status == DriverCustody.Status.REVERSED:
        raise ValueError("عهدة السائق معكوسة بالفعل — لا يمكن عكسها مرة أخرى.")
    _lock_owner(custody.owner_id, custody.company)
    _assert_not_deducted(
        "عهدة السائق", deduction=_deduction_in_settlement(custody=custody), amount_applied=custody.amount_recovered
    )
    if custody.treasury_transaction_id is None or custody.treasury_transaction.journal_entry_id is None:
        raise ValueError("عهدة السائق بلا حركة خزينة مرحّلة — لا يوجد قيد لعكسه.")
    # reverse_journal يردّ رصيد الخزينة في المعاملة نفسها.
    custody_journal = custody.treasury_transaction.journal_entry
    reverse_journal(
        custody_journal,
        created_by=actor,
        entry_date=_reversal_entry_date(custody_journal, entry_date, label="عكس عهدة السائق"),
    )
    custody.status = DriverCustody.Status.REVERSED
    custody.save(update_fields=["status", "updated_at"])
    _log(
        actor, custody.company, "reverse", "driver_custody", custody, str(custody.amount), {"driver": custody.driver_id}
    )
    return custody


@transaction.atomic
def create_owner_advance_draft(*, company, branch, owner, amount, advance_date, treasury_account, notes="", actor=None):
    """دفعة مقدمة مسودة — بلا حركة خزينة وبلا أي أثر محاسبي قبل الترحيل."""
    amount = money(amount)
    if amount <= 0:
        raise ValueError("مبلغ الدفعة المقدمة يجب أن يكون أكبر من صفر.")
    advance_date = assert_not_future(advance_date, label="تاريخ الدفعة المقدمة لصاحب العربية")
    assert_treasury_in_branch(treasury_account, branch)
    advance = OwnerAdvance.objects.create(
        company=company,
        branch=branch,
        owner=owner,
        amount=amount,
        advance_date=advance_date or clock_today(),
        treasury_account=treasury_account,
        notes=notes or "",
        created_by=actor,
        status=OwnerAdvance.Status.DRAFT,
    )
    _log(actor, company, "create_draft", "owner_advance", advance, str(amount), {"owner": owner.pk})
    return advance


def post_owner_advance(advance_id, *, company, actor=None):
    """ترحيل دفعة مقدمة مسودة: فصل الأدوار وبوابة الحد ثم حركة الخزينة.

    الفحص خارج معاملة الترحيل كي يبقى أثر قرار الرفض في سجل التدقيق.
    """
    advance = (
        OwnerAdvance.objects.filter(pk=advance_id, company=company).select_related("owner", "treasury_account").first()
    )
    from approvals.models import FinancialApprovalRequest

    if advance is None:
        raise ValueError("الدفعة المقدمة غير موجودة.")
    if advance.status != OwnerAdvance.Status.DRAFT:
        raise ValueError("الدفعة المقدمة مرحّلة بالفعل — لا يُرحَّل المستند مرتين.")
    _guard_payout(
        advance,
        doc_type=FinancialApprovalRequest.DocType.OWNER_ADVANCE,
        amounts={"الدفعة المقدمة لصاحب العربية": advance.amount},
        label=f"دفعة مقدمة لصاحب العربية {advance.owner.name}",
        actor=actor,
        resource="owner_advance",
    )
    return _post_owner_advance_atomic(advance.pk, company=company, actor=actor, checked_amount=advance.amount)


@transaction.atomic
def _post_owner_advance_atomic(advance_id, *, company, actor=None, checked_amount=None):
    advance = OwnerAdvance.objects.select_for_update(of=("self",)).get(pk=advance_id, company=company)
    if advance.status != OwnerAdvance.Status.DRAFT:
        raise ValueError("الدفعة المقدمة مرحّلة بالفعل — لا يُرحَّل المستند مرتين.")
    if checked_amount is not None and money(advance.amount) != money(checked_amount):
        # البوابة تُحسب على مبلغ الترحيل النهائي: مسودة زاد مبلغها بعد الفحص
        # لا تُرحَّل بأرقام قديمة — إعادة المحاولة تفحص المبلغ الجديد.
        raise ValueError("مبلغ المسودة تغيّر بعد فحص البوابة — أعد الترحيل ليُفحص المبلغ النهائي.")
    # تحت الحد لا اعتماد فلا فصل أدوار مطلوب: من أنشأ المسودة يترحّلها.
    # فوق الحد لا يمرّ الترحيل إلا بطلب اعتماد معتمد (والاعتماد نفسه لا
    # يعتمده منشئ الطلب) — الفصل قائم على فعل الاعتماد لا على الترحيل.
    advance.treasury_transaction = post_treasury_transaction(
        company=company,
        treasury_account=advance.treasury_account,
        kind="PAYMENT",
        amount=advance.amount,
        transaction_date=advance.advance_date,
        description=f"دفعة مقدمة لصاحب العربية {advance.owner.name}",
        counterpart_account=owner_advance_account(company),
        created_by=actor,
    )
    advance.status = OwnerAdvance.Status.OPEN
    advance.save(update_fields=["treasury_transaction", "status", "updated_at"])
    _log(actor, company, "post", "owner_advance", advance, str(advance.amount), {"owner": advance.owner_id})
    return advance


def issue_owner_advance(*, company, branch, owner, amount, advance_date, treasury_account, notes="", actor=None):
    """إصدار دفعة مقدمة في خطوة واحدة — مسودة ثم ترحيل بنفس الحارس.

    البوابة خارج المعاملة، والمسودة المرفوضة تُحذف في معاملة مستقلة.
    """
    draft = create_owner_advance_draft(
        company=company,
        branch=branch,
        owner=owner,
        amount=amount,
        advance_date=advance_date,
        treasury_account=treasury_account,
        notes=notes,
        actor=actor,
    )
    try:
        return post_owner_advance(draft.pk, company=company, actor=actor)
    except Exception:
        _discard_rejected_draft(OwnerAdvance, draft.pk)
        raise


@transaction.atomic
def reverse_owner_advance(advance_id, *, company, actor=None, entry_date=None):
    """عكس دفعة مقدمة صُرفت بالخطأ: ردّ حركة الخزينة وقيدها وإلغاء الدفعة.

    دفعة سبق خصم جزء منها في تسوية لا تُعكس: يُعكس القيد أولًا ثم الدفعة.
    """
    advance = (
        OwnerAdvance.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "treasury_account", "treasury_transaction")
        .get(pk=advance_id, company=company)
    )
    if advance.status == OwnerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة بالفعل — لا يمكن عكسها مرة أخرى.")
    _lock_owner(advance.owner_id, advance.company)
    _assert_not_deducted(
        "الدفعة المقدمة",
        deduction=_deduction_in_settlement(advance=advance),
        amount_applied=advance.amount_recovered,
    )
    if advance.treasury_transaction_id is None or advance.treasury_transaction.journal_entry_id is None:
        raise ValueError("الدفعة المقدمة بلا حركة خزينة مرحّلة — لا يوجد قيد لعكسه.")
    # reverse_journal يردّ رصيد الخزينة في المعاملة نفسها.
    advance_journal = advance.treasury_transaction.journal_entry
    reverse_journal(
        advance_journal,
        created_by=actor,
        entry_date=_reversal_entry_date(advance_journal, entry_date, label="عكس الدفعة المقدمة"),
    )
    advance.status = OwnerAdvance.Status.REVERSED
    advance.save(update_fields=["status", "updated_at"])
    _log(actor, advance.company, "reverse", "owner_advance", advance, str(advance.amount), {"owner": advance.owner_id})
    return advance


def _allocation_items(raw_items, model, company, owner):
    """تطبيع [{id, amount?}] مع قفل الصفوف والتحقق من الملكية."""
    items = []
    seen = set()
    for raw in raw_items or []:
        if isinstance(raw, dict):
            pk, amount = raw.get("id"), raw.get("amount")
        else:
            pk, amount = raw, None
        pk = int(pk)
        if pk in seen:
            raise ValueError("عنصر خصم مكرر في التسوية.")
        seen.add(pk)
        obj = model.objects.select_for_update(of=("self",)).filter(pk=pk, company=company, owner=owner).first()
        if obj is None:
            raise ValueError("أحد عناصر الخصم غير موجود لصاحب العربية هذا.")
        requested = money(amount) if amount not in (None, "") else obj.remaining
        if requested <= 0 or requested > obj.remaining:
            raise ValueError("مبلغ خصم غير صحيح أو أكبر من المتبقي.")
        items.append((obj, requested))
    return items


class PartialDeductionConfirmationRequired(Exception):
    """سقف المستحق لا يكفي كل الخصومات — يحتاج تأكيدًا صريحًا للخصم الجزئي.

    ليس ValueError عمدًا: ValueError يُترجم 400 نصيًا فيضيع الهيكل، والواجهة
    تحتاج قائمة البنود الناقصة ومبالغها لتعرضها في نافذة تأكيد وتعيد الطلب
    مع العلم. يصل إلى معالج الاستثناءات الموحد فيرجع 409 بكود
    ``partial_deduction_confirmation_required`` وقائمة النقص.
    """

    code = "partial_deduction_confirmation_required"

    def __init__(self, shortfalls):
        self.shortfalls = shortfalls
        self.warnings = shortfalls
        parts = [f"{item['name']}: مطلوب {item['requested']} والمطبق {item['applied']}" for item in shortfalls]
        super().__init__(
            "المستحق المتاح لا يكفي كل الخصومات المطلوبة — "
            + "، ".join(parts)
            + ". هل تُرحَّل التسوية بالخصم الجزئي ويبقى الباقي رصيدًا؟"
        )


@transaction.atomic
def create_owner_settlement(
    *,
    company,
    branch,
    owner,
    waybill_ids,
    settlement_date=None,
    treasury_account=None,
    claim_items=None,
    custody_items=None,
    advance_items=None,
    notes="",
    actor=None,
    allow_partial_deductions=False,
    deduction_priority=None,
    wht_rate=None,
):
    """تسوية مرحّلة ذرية؛ الخصومات الزائدة تبقى أرصدة موثقة لا تختفي.

    سقف المستحق كان يقتطع الخصومات صامتًا بأولوية ثابتة (مطالبات ← عهد ←
    دفعات) والباقي يبقى رصيدًا بلا إخبار أحد: التسوية تُرحَّل بمبالغ أقل من
    المطلوب ويظن المستخدم أنها خُصمت كلها. الآن: أي بند لم يُخصم كاملًا
    يوقف الترحيل بقائمة (المطلوب/المطبق/غير المطبق) بأسماء البنود، ولا يمرّ
    إلا بتأكيد صريح (allow_partial_deductions أو ترويسة
    X-Confirm-Partial-Deductions من نافذة التأكيد في الشاشة)، والترتيب
    المختار يُسجَّل في التدقيق لأن ترتيبين مختلفين يوزّعان مبالغ مختلفة.
    مرجع النقص الدائم هو تفاصيل السجل التدقيقي (`shortfalls`)، لأن
    `deduction_shortfalls` على الاستجابة مؤقت ويضيع لو قُرئ المستند تاني.
    """
    settlement_date = assert_not_future(settlement_date or clock_today(), label="تاريخ تسوية صاحب العربية")
    ids = sorted({int(i) for i in (waybill_ids or [])})
    if not ids:
        raise ValueError("اختر بوليصة واحدة على الأقل للتسوية.")
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .select_related("branch", "shipper", "owner")
        .prefetch_related("extra_charges")
        .filter(pk__in=ids, company=company, owner=owner)
        .order_by("id")
    )
    if len(waybills) != len(ids):
        raise ValueError("إحدى البوالص غير موجودة لصاحب العربية هذا.")
    # حسابات المستحق والتكلفة مربوطة بالشركة لا محفورة هنا.
    owner_payable_account = linked_account(company, "owner_payable_account")
    transport_cost_link = linked_account(company, "transport_cost_account")
    lines_data = []
    gross = withholding = owner_extras = commission = ZERO
    # احتجاز التأمين والادخار منفصلان في الدفاتر (T-07): كل بوليصة تحمل
    # نوع احتجازها، فيُقيَّد نصيب كل نوع على حسابه بدل خلط الاثنين في 2320.
    withholding_insurance = ZERO
    withholding_savings = ZERO
    posted_payable_total = ZERO
    netted_extras = ZERO
    for waybill in waybills:
        if waybill.branch_id != (branch.pk if branch else None):
            raise ValueError("كل بوالص التسوية يجب أن تكون من نفس الفرع.")
        if waybill.status not in (Waybill.Status.DELIVERED, Waybill.Status.INVOICED) or waybill.settlement_id:
            raise ValueError(f"البوليصة {waybill.number} ليست مسلمة غير مسوّاة.")
        # T-02: تسوية بتاريخ يسبق تسليم البوليصة تُرحّل خصومات ونقدًا قبل
        # وقوع الخدمة، وتقلب أرصدة سنة سابقة.
        if waybill.delivery_date is not None and settlement_date < waybill.delivery_date:
            raise ValueError(
                f"تاريخ التسوية ({settlement_date}) يسبق تسليم البوليصة {waybill.number} "
                f"({waybill.delivery_date}) — سوِّ بتاريخ التسليم أو بعده."
            )
        # حارس احتياطي: بوليصة بتاريخ بعد التجميد لا تُصفّى أصلًا — المنع
        # الأساسي عند الإدخال، وهذا يمنع تسريب بوليصة أُنشئت قبل التجميد
        # بتاريخ لاحق له أو أُنشئت من مسار لم يمر على الحارس.
        assert_owner_not_frozen(company, owner, waybill.pickup_date or settlement_date, document="استمارة صرف")
        amounts = compute_waybill_amounts(waybill)
        gross += amounts["owner_gross"]
        withholding += money(waybill.withholding_amount)
        if waybill.withholding_type == OwnerAgreement.WithholdingType.INSURANCE:
            withholding_insurance += money(waybill.withholding_amount)
        elif waybill.withholding_type == OwnerAgreement.WithholdingType.SAVINGS:
            withholding_savings += money(waybill.withholding_amount)
        owner_extras += amounts["extras"]["OWNER"]
        commission += money(waybill.commission_amount)
        # الالتزام المقيّد فعلًا في 2000 عند التسليم: بوالص ما قبل تخفيض
        # التكلفة عند التسليم قُيّدت بالإجمالي، والجديدة بالصافي. التسوية
        # تُقفل ما قُيّد فعلًا لا ما يُحسب نظريًا، فلا يبقى رصيد معلق
        # في 2000 على بوالص قديمة.
        posted_payable = amounts["net_owner_entitlement"]
        if waybill.owner_journal_id:
            posted_payable = money(
                sum(
                    (
                        money(line.credit - line.debit)
                        for line in waybill.owner_journal.lines.select_related("account").all()
                        if line.account_id == owner_payable_account.pk
                    ),
                    ZERO,
                )
            )
        posted_payable_total += posted_payable
        netted_extras += money(amounts["owner_gross"] - posted_payable)
        lines_data.append((waybill, amounts))
    claims = _allocation_items(claim_items, OwnerClaim, company, owner)
    for claim, _amount in claims:
        if claim.deduction_source != OwnerClaim.Source.SETTLEMENT or claim.status not in (
            OwnerClaim.Status.APPROVED,
            OwnerClaim.Status.PARTIAL,
        ):
            raise ValueError("المطالبة يجب أن تكون معتمدة ومصدر خصمها التسوية.")
    custodies = _allocation_items(custody_items, DriverCustody, company, owner)
    advances = _allocation_items(advance_items, OwnerAdvance, company, owner)
    for obj, _amount in custodies + advances:
        if obj.status not in ("OPEN", "PARTIAL"):
            raise ValueError("عهدة/دفعة مقدمة ليست مفتوحة للخصم.")
    # عناصر خصم من فرع آخر: تُخصم من تسوية فرع لا يخصها فينخفض التزام/رصيد
    # فرع مقابل صرف فرع آخر.
    if branch is not None:
        for obj, _amount in claims + custodies + advances:
            if obj.branch_id not in (None, branch.pk):
                raise ValueError("عنصر خصم من فرع آخر — لا يُخصم في تسوية هذا الفرع.")

    # خصم المنبع على مستحقات المقاول (١٪ قياسًا على م.٥٩): أساسه إجمالي
    # مستحق صاحب العربية قبل التأمين/الادخار وقبل أي خصم آخر — الخصم على
    # قيمة الخدمة لا على ما تبقّى منها. النسبة من إعدادات الشركة ويمكن
    # تجاوزها للتسوية الواحدة (٠ = بلا خصم)، وتُثبَّت على المستند لأن
    # تغيير النسبة لاحقًا لا يغيّر مستندًا صادرًا.
    wht_rate_applied = money(accounting_settings(company).owner_wht_rate if wht_rate is None else wht_rate)
    if wht_rate_applied < 0 or wht_rate_applied > 100:
        raise ValueError("نسبة خصم المنبع يجب أن تكون بين 0 و100.")
    wht_base = money(gross)
    wht_amount = money(wht_base * wht_rate_applied / Decimal("100"))
    available = money(gross - withholding - wht_amount - owner_extras)
    if available < 0:
        raise ValueError("الاحتجاز وخصم المنبع ومصروفات صاحب العربية أكبر من مستحقه — راجع البوالص قبل التسوية.")
    # أولوية الخصم: افتراضيًا مطالبات ← عهد ← دفعات، وقابلة للاختيار الصريح
    # (ترتيب كامل للنطاقات الثلاثة بلا تكرار أو نقص).
    order = ("claims", "custodies", "advances")
    if deduction_priority is not None:
        chosen = tuple(str(key).strip() for key in deduction_priority)
        if sorted(chosen) != sorted(order):
            raise ValueError("ترتيب أولوية الخصم يجب أن يشمل المطالبات والعهد والدفعات مرة واحدة لكل نوع.")
        order = chosen
    # التكرار مرفوض قبل هنا في _allocation_items، فكل بند يظهر مرة واحدة.
    items_by_key = {"claims": claims, "custodies": custodies, "advances": advances}
    # تطبيق الخصومات المطلوبة حتى حد المستحق؛ الباقي يبقى رصيدًا صريحًا.
    applied = {"claims": [], "custodies": [], "advances": []}
    remaining_available = available
    for key in order:
        for obj, requested in items_by_key[key]:
            amount = min(requested, remaining_available)
            if amount > 0:
                applied[key].append((obj, money(amount)))
                remaining_available = money(remaining_available - amount)

    # بند لم يُخصم كاملًا: يُبلَّغ باسمه صراحةً لا صامتًا.
    def _label(key, obj):
        if key == "claims":
            return obj.reason.strip() or f"مطالبة #{obj.pk}"
        if key == "custodies":
            return f"عهدة سائق {obj.driver.name} (#{obj.pk})"
        return f"دفعة مقدمة (#{obj.pk})"

    shortfalls = []
    for key in order:
        applied_map = {obj.pk: amount for obj, amount in applied[key]}
        for obj, requested in items_by_key[key]:
            got = applied_map.get(obj.pk, ZERO)
            if got < requested:
                shortfalls.append(
                    {
                        "kind": key,
                        "id": obj.pk,
                        "name": _label(key, obj),
                        "requested": str(money(requested)),
                        "applied": str(money(got)),
                        "unapplied": str(money(requested - got)),
                    }
                )
    if shortfalls and not allow_partial_deductions:
        raise PartialDeductionConfirmationRequired(shortfalls)
    claims_total = sum((a for _o, a in applied["claims"]), ZERO)
    custody_total = sum((a for _o, a in applied["custodies"]), ZERO)
    advances_total = sum((a for _o, a in applied["advances"]), ZERO)
    net_paid = money(remaining_available)
    if net_paid > 0 and treasury_account is None:
        raise ValueError("اختر حساب الخزينة لصرف صافي التسوية.")
    assert_treasury_in_branch(treasury_account, branch)
    # التسوية تُرحَّل لحظة إنشائها: لا تُقبل بتاريخ أقدم من آخر تسوية
    # مرحّلة، فلا تُدسّ تسوية قديمة بين تسويات أحدث.
    assert_not_before_last_numbered(
        company,
        OwnerSettlement,
        "settlement_date",
        settlement_date,
        label="تسوية صاحب عربية",
    )

    settlement = OwnerSettlement.objects.create(
        company=company,
        branch=branch,
        number=next_settlement_number(company),
        owner=owner,
        settlement_date=settlement_date,
        treasury_account=treasury_account,
        gross_entitlement=money(gross),
        commission_total=money(commission),
        withholding_total=money(withholding),
        insurance_total=money(withholding_insurance),
        savings_total=money(withholding_savings),
        wht_rate=wht_rate_applied,
        wht_base=wht_base,
        wht_amount=wht_amount,
        custody_total=money(custody_total),
        claims_total=money(claims_total),
        advances_total=money(advances_total),
        owner_extras_total=money(owner_extras),
        net_paid=net_paid,
        notes=notes or "",
        created_by=actor,
    )
    for waybill, amounts in lines_data:
        OwnerSettlementLine.objects.create(
            settlement=settlement,
            waybill=waybill,
            entitlement=amounts["owner_gross"],
            withholding=waybill.withholding_amount,
            owner_extras=amounts["extras"]["OWNER"],
        )
        waybill.settlement = settlement
        waybill.settled_at = timezone.now()
        waybill.status = Waybill.Status.SETTLED if waybill.sales_invoice_id else Waybill.Status.DELIVERED
        waybill.save(update_fields=["settlement", "settled_at", "status", "updated_at"])

    # حسابات المستحق والتكلفة مربوطة بالشركة لا محفورة هنا.
    journal_lines = []
    # الخصم من 2000 يُقفل الالتزام المقيّد عند التسليم ناقص الصافي المدفوع؛
    # والرصيد المتبقي يُوزّع: احتجاز إلى 2320، ومصروف على صاحب العربية
    # دفعناه نحن يُخفَّض به المصروف المسجل، والمطالبات/العهد/الدفعات
    # المقدمة إلى حساباتها. المصروف الذي دفعه هو لم يُقيَّد في 2000 أصلًا.
    cost_credit = money(owner_extras - netted_extras)
    debit_2000 = money(posted_payable_total - net_paid)
    if debit_2000 > 0:
        journal_lines.append({"account": owner_payable_account, "debit": debit_2000})
        if withholding_insurance > 0:
            journal_lines.append(
                {
                    "account": linked_account(company, "owner_insurance_account"),
                    "credit": withholding_insurance,
                }
            )
        if withholding_savings > 0:
            journal_lines.append(
                {
                    "account": linked_account(company, "owner_savings_account"),
                    "credit": withholding_savings,
                }
            )
        # خصم المنبع على مستحقات المقاول: التزام للمصلحة، لا إيراد ولا
        # تخفيض تكلفة. يُقيَّد على حسابه المربوط فيدخل تقرير وتسوية خصم
        # المنبع مع بقية ما احتُجز من الغير.
        if wht_amount > 0:
            journal_lines.append({"account": linked_account(company, "owner_wht_account"), "credit": wht_amount})
        if cost_credit > 0:
            # مصروف على صاحب العربية دفعناه نحن: خرج من الخزينة على التكلفة
            # فعلًا، فيُسترد من مستحقه ويُخفَّض به المصروف المسجل — لا إيراد
            # وهمي في 4200.
            journal_lines.append({"account": transport_cost_link, "credit": cost_credit})
        # تجميع المطالبات حسب وجهتها حتى لا تتكرر سطور الحساب نفسه بلا داع.
        claim_by_destination = {}
        for claim, amount in applied["claims"]:
            claim_by_destination[claim.destination] = claim_by_destination.get(claim.destination, ZERO) + amount
        for destination, amount in claim_by_destination.items():
            # التزام الشاحن على حساب المصروفات المستحقة المربوط (٢١٢٠)،
            # وتعويضنا إيراد آخر ٤٢٠٠.
            claim_account = (
                accrued_expense_account(company)
                if destination == OwnerClaim.Destination.SHIPPER
                else bank_income_account(company)
            )
            journal_lines.append({"account": claim_account, "credit": amount})
        if custody_total > 0:
            journal_lines.append({"account": driver_custody_account(company), "credit": custody_total})
        if advances_total > 0:
            journal_lines.append({"account": owner_advance_account(company), "credit": advances_total})
        settlement.journal_entry = post_journal(
            company=company,
            entry_date=settlement_date,
            description=f"خصومات تسوية صاحب العربية {owner.name} — {settlement.number}",
            lines=journal_lines,
            source_type="owner_settlement_deductions",
            source_id=str(settlement.pk),
            created_by=actor,
            branch=settlement.branch,
        )
        settlement.save(update_fields=["journal_entry", "updated_at"])

    for claim, amount in applied["claims"]:
        SettlementDeduction.objects.create(
            settlement=settlement, kind=SettlementDeduction.Kind.CLAIM, claim=claim, amount=amount
        )
        claim.amount_applied = money(claim.amount_applied + amount)
        claim.status = OwnerClaim.Status.SETTLED if claim.remaining == 0 else OwnerClaim.Status.PARTIAL
        claim.save(update_fields=["amount_applied", "status", "updated_at"])
    for custody, amount in applied["custodies"]:
        SettlementDeduction.objects.create(
            settlement=settlement, kind=SettlementDeduction.Kind.CUSTODY, custody=custody, amount=amount
        )
        custody.amount_recovered = money(custody.amount_recovered + amount)
        custody.status = DriverCustody.Status.RECOVERED if custody.remaining == 0 else DriverCustody.Status.PARTIAL
        custody.save(update_fields=["amount_recovered", "status", "updated_at"])
    for advance, amount in applied["advances"]:
        SettlementDeduction.objects.create(
            settlement=settlement, kind=SettlementDeduction.Kind.ADVANCE, advance=advance, amount=amount
        )
        advance.amount_recovered = money(advance.amount_recovered + amount)
        advance.status = OwnerAdvance.Status.RECOVERED if advance.remaining == 0 else OwnerAdvance.Status.PARTIAL
        advance.save(update_fields=["amount_recovered", "status", "updated_at"])

    if net_paid > 0:
        settlement.treasury_transaction = post_treasury_transaction(
            company=company,
            treasury_account=treasury_account,
            kind="PAYMENT",
            amount=net_paid,
            transaction_date=settlement_date,
            description=f"صافي تسوية صاحب العربية {owner.name} — {settlement.number}",
            counterpart_account=owner_payable_account,
            created_by=actor,
        )
        settlement.save(update_fields=["treasury_transaction", "updated_at"])
    settlement.deduction_shortfalls = shortfalls
    _log(
        actor,
        company,
        "post",
        "owner_settlement",
        settlement,
        settlement.number,
        {
            "owner": owner.pk,
            "waybills": ids,
            "net_paid": str(net_paid),
            "wht_rate": str(wht_rate_applied),
            "wht_base": str(wht_base),
            "wht_amount": str(wht_amount),
            "insurance_total": str(money(withholding_insurance)),
            "savings_total": str(money(withholding_savings)),
            # الترتيب المختار جزء من أثر التسوية: ترتيبان مختلفان يوزّعان
            # المبالغ المتاحة على بنود مختلفة.
            "deduction_priority": list(order),
            "shortfalls": shortfalls,
        },
    )
    return settlement


@transaction.atomic
def create_custody_advance_refund(
    *,
    company,
    kind,
    amount,
    refund_date=None,
    treasury_account,
    custody_id=None,
    advance_id=None,
    notes="",
    actor=None,
):
    """رد نقدي لعهدة سائق أو دفعة مقدمة (BUG-M067).

    مدين خزينة / دائن 1170 للعهدة أو 1180 للدفعة المقدمة — عكس قيد الصرف
    بالضبط، فينزل المتبقي في نفس الحساب الذي حمّله الصرف. النوع هو اللي
    يحدد المستند: عهدة مع نوع CUSTODY، دفعة مقدمة مع نوع ADVANCE، وأي
    خلط يُرفض قبل أي أثر.
    """
    amount = money(amount)
    if amount <= 0:
        raise ValueError("مبلغ الرد يجب أن يكون أكبر من صفر.")
    refund_date = assert_not_future(refund_date or clock_today(), label="تاريخ الرد")
    if kind == CustodyAdvanceRefund.Kind.CUSTODY:
        if custody_id is None or advance_id is not None:
            raise ValueError("رد العهدة يحتاج عهدة سائق فقط، بلا دفعة مقدمة.")
        custody = (
            DriverCustody.objects.select_for_update(of=("self",))
            .select_related("driver", "owner", "company")
            .get(pk=custody_id, company=company)
        )
        if custody.status in (DriverCustody.Status.REVERSED,):
            raise ValueError("العهدة معكوسة — لا يُرد عليها.")
        remaining = money(custody.amount - custody.amount_recovered)
        if amount > remaining:
            raise ValueError(f"مبلغ الرد ({amount}) يتجاوز المتبقي من العهدة ({remaining}).")
        branch = custody.branch
        custody_account = driver_custody_account(company)
        label = f"رد عهدة السائق {custody.driver.name}"
        document = custody
    elif kind == CustodyAdvanceRefund.Kind.ADVANCE:
        if advance_id is None or custody_id is not None:
            raise ValueError("رد الدفعة المقدمة يحتاج دفعة مقدمة فقط، بلا عهدة.")
        advance = (
            OwnerAdvance.objects.select_for_update(of=("self",))
            .select_related("owner", "company")
            .get(pk=advance_id, company=company)
        )
        if advance.status in (OwnerAdvance.Status.REVERSED,):
            raise ValueError("الدفعة المقدمة معكوسة — لا يُرد عليها.")
        remaining = money(advance.amount - advance.amount_recovered)
        if amount > remaining:
            raise ValueError(f"مبلغ الرد ({amount}) يتجاوز المتبقي من الدفعة المقدمة ({remaining}).")
        branch = advance.branch
        custody_account = owner_advance_account(company)
        label = f"رد دفعة مقدمة لصاحب العربية {advance.owner.name}"
        document = advance
    else:
        raise ValueError("نوع الرد غير معروف.")

    assert_treasury_in_branch(treasury_account, branch)
    refund = CustodyAdvanceRefund(
        company=company,
        branch=branch,
        kind=kind,
        custody=document if kind == CustodyAdvanceRefund.Kind.CUSTODY else None,
        advance=document if kind == CustodyAdvanceRefund.Kind.ADVANCE else None,
        amount=amount,
        refund_date=refund_date,
        treasury_account=treasury_account,
        notes=notes or "",
        created_by=actor,
    )
    refund.treasury_transaction = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=refund_date,
        description=label[:255],
        counterpart_account=custody_account,
        created_by=actor,
        branch=branch,
    )
    refund.journal_entry = refund.treasury_transaction.journal_entry
    refund.save()
    document.amount_recovered = money(document.amount_recovered + amount)
    fully_recovered = document.amount_recovered >= document.amount
    if kind == CustodyAdvanceRefund.Kind.CUSTODY:
        document.status = DriverCustody.Status.RECOVERED if fully_recovered else DriverCustody.Status.PARTIAL
    else:
        document.status = OwnerAdvance.Status.RECOVERED if fully_recovered else OwnerAdvance.Status.PARTIAL
    document.save(update_fields=["amount_recovered", "status", "updated_at"])
    _log(actor, company, "create", "custody_advance_refund", refund, str(amount), {"kind": kind})
    return refund


@transaction.atomic
def reverse_custody_advance_refund(refund_id, *, company, actor=None):
    """عكس رد نقدي: يردّ حركة الخزينة وقيدها ويرجّع المتبقي على المستند."""
    from treasury.services import reverse_treasury_transaction

    refund = CustodyAdvanceRefund.objects.select_for_update(of=("self",)).get(pk=refund_id, company=company)
    if refund.status != CustodyAdvanceRefund.Status.POSTED:
        raise ValueError("الرد معكوس بالفعل — لا يُعكس مرتين.")
    if refund.treasury_transaction_id:
        reverse_treasury_transaction(refund.treasury_transaction, created_by=actor, from_document=True)
    if refund.kind == CustodyAdvanceRefund.Kind.CUSTODY:
        document = DriverCustody.objects.select_for_update().get(pk=refund.custody_id)
        document.amount_recovered = money(document.amount_recovered - refund.amount)
        document.status = DriverCustody.Status.OPEN if document.amount_recovered == 0 else DriverCustody.Status.PARTIAL
    else:
        document = OwnerAdvance.objects.select_for_update().get(pk=refund.advance_id)
        document.amount_recovered = money(document.amount_recovered - refund.amount)
        document.status = OwnerAdvance.Status.OPEN if document.amount_recovered == 0 else OwnerAdvance.Status.PARTIAL
    document.save(update_fields=["amount_recovered", "status", "updated_at"])
    refund.status = CustodyAdvanceRefund.Status.REVERSED
    refund.reversed_at = timezone.now()
    refund.save(update_fields=["status", "reversed_at"])
    _log(actor, company, "reverse", "custody_advance_refund", refund, str(refund.amount))
    return refund


@transaction.atomic
def reverse_owner_settlement(settlement_id, *, company, actor=None):
    settlement = (
        OwnerSettlement.objects.select_for_update(of=("self",))
        .select_related("company", "owner", "treasury_account", "treasury_transaction", "journal_entry")
        .prefetch_related("lines__waybill", "deductions__claim", "deductions__custody", "deductions__advance")
        .get(pk=settlement_id, company=company)
    )
    if settlement.status != OwnerSettlement.Status.POSTED:
        raise ValueError("التسوية ليست مرحّلة.")
    # احجز نفس صفوف المطالبات التي يُقفل عليها السداد، فلا يُسدَّد
    # الخصم بعد فحص العكس وقبل إزالة رصيده من 2120.
    deductions = list(settlement.deductions.all())
    claims = {
        claim.pk: claim
        for claim in OwnerClaim.objects.select_for_update()
        .filter(pk__in={deduction.claim_id for deduction in deductions if deduction.claim_id})
        .order_by("pk")
    }
    paid_claim = next(
        (
            deduction.claim_id
            for deduction in deductions
            if deduction.claim_id
            and OwnerClaimSettlement.objects.filter(
                claim_id=deduction.claim_id, status=OwnerClaimSettlement.Status.POSTED
            ).exists()
        ),
        None,
    )
    if paid_claim is not None:
        # عكس الخصم بعد سداد المطالبة للشركة المشحون لها يزيل الرصيد الدائن
        # من ٢١٢٠ ويترك مدين السداد وحده — أصلًا وهميًا.
        raise ValueError(f"مطالبة هذه التسوية (#{paid_claim}) سُدّدت للشركة المشحون لها — اعكس تسوية المطالبة أولًا.")
    if settlement.withholding_total > 0:
        settlement.owner = _lock_owner(settlement.owner_id, settlement.company)
        # الحارس كان يقارن إجمالي احتجاز التسوية (تأمين + ادخار) برصيد
        # **التأمين** وحده: تسوية ادخار صُرف رصيدها تمرّ لأن رصيد التأمين
        # سليم فيصبح 2321 مدينًا، وتسوية ادخار لم يُصرف منها شيء تُرفض بلا
        # سبب. الفحص صار لكل نوع على رصيده هو.
        withheld_by_kind = _settlement_withholding_by_kind(settlement)
        for kind, label in (
            (InsuranceRelease.Kind.INSURANCE, "التأمين"),
            (InsuranceRelease.Kind.SAVINGS, "الادخار"),
        ):
            withheld = withheld_by_kind[kind]
            if withheld <= 0:
                continue
            remaining = money(insurance_balance(settlement.owner, settlement.company, kind=kind) - withheld)
            if remaining < 0:
                raise ValueError(
                    f"لا يمكن عكس هذه التسوية لأن {label} صاحب العربية المحتجَز فيها "
                    "استُخدم لاحقًا في صرف أو مطالبة؛ اعكس الصرف/المطالبة أولًا حتى لا يصبح رصيد الحساب مدينًا."
                )
    if settlement.treasury_transaction_id and settlement.treasury_transaction.journal_entry_id:
        # reverse_journal يردّ رصيد الخزينة في المعاملة نفسها.
        treasury_journal = settlement.treasury_transaction.journal_entry
        reverse_journal(
            treasury_journal,
            created_by=actor,
            entry_date=_reversal_entry_date(treasury_journal, label="عكس التسوية"),
        )
    if settlement.journal_entry_id:
        reverse_journal(
            settlement.journal_entry,
            created_by=actor,
            entry_date=_reversal_entry_date(settlement.journal_entry, label="عكس التسوية"),
        )
    for deduction in deductions:
        if deduction.claim_id:
            claim = claims[deduction.claim_id]
            claim.amount_applied = money(claim.amount_applied - deduction.amount)
            claim.status = OwnerClaim.Status.APPROVED if claim.amount_applied == 0 else OwnerClaim.Status.PARTIAL
            claim.save(update_fields=["amount_applied", "status", "updated_at"])
        elif deduction.custody_id:
            custody = deduction.custody
            custody.amount_recovered = money(custody.amount_recovered - deduction.amount)
            custody.status = (
                DriverCustody.Status.OPEN if custody.amount_recovered == 0 else DriverCustody.Status.PARTIAL
            )
            custody.save(update_fields=["amount_recovered", "status", "updated_at"])
        elif deduction.advance_id:
            advance = deduction.advance
            advance.amount_recovered = money(advance.amount_recovered - deduction.amount)
            advance.status = OwnerAdvance.Status.OPEN if advance.amount_recovered == 0 else OwnerAdvance.Status.PARTIAL
            advance.save(update_fields=["amount_recovered", "status", "updated_at"])
    # BUG-M068: السطور والخصومات تبقى موسومة بالعكس بدل الحذف، فالتسوية
    # المعكوسة تحتفظ بهويتها (أي بوالص، وأي مطالبات/عهد/سلف خُصمت) ولا
    # يعود المبلغ يُدفع مرتين لأن المستند نفسه صار REVERSED وقيده معكوس.
    reversed_at = timezone.now()
    for line in settlement.lines.select_related("waybill").all():
        waybill = line.waybill
        waybill.settlement = None
        waybill.settled_at = None
        waybill.status = Waybill.Status.INVOICED if waybill.sales_invoice_id else Waybill.Status.DELIVERED
        waybill.save(update_fields=["settlement", "settled_at", "status", "updated_at"])
    settlement.lines.filter(reversed_at__isnull=True).update(reversed_at=reversed_at)
    settlement.deductions.filter(reversed_at__isnull=True).update(reversed_at=reversed_at)
    settlement.status = OwnerSettlement.Status.REVERSED
    settlement.save(update_fields=["status", "updated_at"])
    _log(actor, settlement.company, "reverse", "owner_settlement", settlement, settlement.number)
    return settlement


def _assert_release_date_allowed(owner, company, kind, release_date):
    """موعد الصرف المتفق عليه يصبح ملزمًا عند تفعيله (T-07).

    الحقلان كانا يُحفظان ولا يقرأهما أحد. عند تفعيل ``enforce_release_date``
    على اتفاق صاحب العربية الساري، لا يُصرف تأمين/ادخار قبل يوم الصرف
    المتفق عليه في سنة الصرف — برسالة تذكر الموعد.
    """
    if release_date is None:
        return
    agreement = effective_owner_agreement(company, owner, release_date)
    if agreement is None or not agreement.enforce_release_date:
        return
    month = min(max(int(agreement.release_month or 12), 1), 12)
    last_day = calendar.monthrange(release_date.year, month)[1]
    day = min(max(int(agreement.release_day or last_day), 1), last_day)
    due = datetime.date(release_date.year, month, day)
    if release_date < due:
        raise ValueError(
            f"موعد صرف التأمين/الادخار المتفق عليه {due} — لا يُصرف قبل موعده. عدّل تاريخ الصرف أو موعد الاتفاق."
        )


@transaction.atomic
def create_insurance_release_draft(
    *,
    company,
    branch,
    owner,
    amount,
    release_date,
    treasury_account,
    notes="",
    actor=None,
    kind=InsuranceRelease.Kind.INSURANCE,
):
    """صرف تأمين/ادخار مسودة — بلا حركة خزينة وبلا أثر محاسبي قبل الترحيل."""
    amount = money(amount)
    if amount <= 0:
        raise ValueError("مبلغ صرف التأمين/الادخار يجب أن يكون أكبر من صفر.")
    if kind not in (InsuranceRelease.Kind.INSURANCE, InsuranceRelease.Kind.SAVINGS):
        raise ValueError("نوع الصرف يجب أن يكون تأمينًا أو ادخارًا.")
    release_date = assert_not_future(release_date, label="تاريخ صرف التأمين/الادخار")
    _assert_release_date_allowed(owner, company, kind, release_date or clock_today())
    assert_treasury_in_branch(treasury_account, branch)
    # RISK-013: نفس قفل صاحب العربية الموحّد — العمليات المتزامنة
    # تتسلسل والثانية ترى الرصيد بعد الأولى فيُرفض ما يتجاوز المتبقي.
    owner = _lock_owner(owner.pk, company)
    # الرصيد بتاريخ الصرف لا اليوم (T-01)، ولنوع الصرف نفسه (T-07).
    balance = insurance_balance(owner, company, as_of=release_date or clock_today(), kind=kind)
    if amount > balance:
        label = "التأمين" if kind == InsuranceRelease.Kind.INSURANCE else "الادخار"
        raise ValueError(f"رصيد {label} ({balance}) لا يكفي للصرف ({amount}).")
    release = InsuranceRelease.objects.create(
        company=company,
        branch=branch,
        owner=owner,
        kind=kind,
        amount=amount,
        release_date=release_date or clock_today(),
        treasury_account=treasury_account,
        notes=notes or "",
        created_by=actor,
        status=InsuranceRelease.Status.DRAFT,
    )
    _log(actor, company, "create_draft", "insurance_release", release, str(amount), {"owner": owner.pk})
    return release


def post_insurance_release(release_id, *, company, actor=None):
    """ترحيل صرف تأمين/ادخار مسودة: فصل الأدوار وبوابة الحد ثم حركة الخزينة."""
    release = (
        InsuranceRelease.objects.filter(pk=release_id, company=company)
        .select_related("owner", "treasury_account")
        .first()
    )
    from approvals.models import FinancialApprovalRequest

    if release is None:
        raise ValueError("مستند صرف التأمين غير موجود.")
    if release.status != InsuranceRelease.Status.DRAFT:
        raise ValueError("مستند صرف التأمين مرحّل بالفعل — لا يُرحَّل مرتين.")
    _guard_payout(
        release,
        doc_type=FinancialApprovalRequest.DocType.INSURANCE_RELEASE,
        amounts={"صرف تأمين/ادخار صاحب العربية": release.amount},
        label=f"صرف تأمين صاحب العربية {release.owner.name}",
        actor=actor,
        resource="insurance_release",
    )
    return _post_insurance_release_atomic(release.pk, company=company, actor=actor, checked_amount=release.amount)


@transaction.atomic
def _post_insurance_release_atomic(release_id, *, company, actor=None, checked_amount=None):
    release = InsuranceRelease.objects.select_for_update(of=("self",)).get(pk=release_id, company=company)
    if release.status != InsuranceRelease.Status.DRAFT:
        raise ValueError("مستند صرف التأمين مرحّل بالفعل — لا يُرحَّل مرتين.")
    if checked_amount is not None and money(release.amount) != money(checked_amount):
        raise ValueError("مبلغ المسودة تغيّر بعد فحص البوابة — أعد الترحيل ليُفحص المبلغ النهائي.")
    # الفحص عند إنشاء المسودة لا يكفي: مسودتان متزامنتان تمرّان معًا لأن
    # المسودة لا تستهلك الرصيد. القفل وإعادة الفحص هنا (داخل معاملة الترحيل)
    # هما ما يمنع صرفًا يتجاوز الرصيد تحت التزامن — RISK-013.
    owner = _lock_owner(release.owner_id, company)
    balance = insurance_balance(owner, company, as_of=release.release_date, kind=release.kind)
    if money(release.amount) > balance:
        label = "التأمين" if release.kind == InsuranceRelease.Kind.INSURANCE else "الادخار"
        raise ValueError(f"رصيد {label} ({balance}) لا يكفي للصرف ({release.amount}).")
    # تحت الحد لا اعتماد فلا فصل أدوار مطلوب (نفس قاعدة الدفعة المقدمة).
    release.treasury_transaction = post_treasury_transaction(
        company=company,
        treasury_account=release.treasury_account,
        kind="PAYMENT",
        amount=release.amount,
        transaction_date=release.release_date,
        description=f"صرف تأمين/ادخار صاحب العربية {release.owner.name}",
        counterpart_account=(
            owner_insurance_account(company)
            if release.kind == InsuranceRelease.Kind.INSURANCE
            else owner_savings_account(company)
        ),
        created_by=actor,
    )
    release.status = InsuranceRelease.Status.POSTED
    release.save(update_fields=["treasury_transaction", "status", "updated_at"])
    _log(actor, company, "post", "insurance_release", release, str(release.amount), {"owner": release.owner_id})
    return release


def release_insurance(
    *,
    company,
    branch,
    owner,
    amount,
    release_date,
    treasury_account,
    notes="",
    actor=None,
    kind=InsuranceRelease.Kind.INSURANCE,
):
    """صرف تأمين/ادخار في خطوة واحدة — مسودة ثم ترحيل بنفس الحارس.

    البوابة تبقى خارج أي معاملة (أثر الرفض يُكتب في سجل التدقيق ولا يتراجع)،
    والمسودة تُحذف في معاملة مستقلة عند رفض الترحيل فلا تبقى معلّقة.
    """
    draft = create_insurance_release_draft(
        company=company,
        branch=branch,
        owner=owner,
        amount=amount,
        release_date=release_date,
        treasury_account=treasury_account,
        notes=notes,
        actor=actor,
        kind=kind,
    )
    try:
        return post_insurance_release(draft.pk, company=company, actor=actor)
    except Exception:
        _discard_rejected_draft(InsuranceRelease, draft.pk)
        raise


def _discard_rejected_draft(model, pk):
    """حذف مسودة رُفض ترحيلها — معاملة مستقلة بعد تثبّت أثر قرار البوابة."""
    try:
        with transaction.atomic():
            model.objects.filter(pk=pk, status=model.Status.DRAFT).delete()
    except Exception:  # noqa: BLE001 — التنظيف لا يحجب خطأ الرفض الأصلي
        pass


@transaction.atomic
def reverse_insurance_release(release_id, *, company, actor=None, entry_date=None):
    release = (
        InsuranceRelease.objects.select_for_update(of=("self",))
        .select_related("treasury_account", "treasury_transaction")
        .get(pk=release_id, company=company)
    )
    if release.status != InsuranceRelease.Status.POSTED:
        raise ValueError("صرف التأمين/الادخار ليس مرحّلًا.")
    _lock_owner(release.owner_id, release.company)
    if release.treasury_transaction_id and release.treasury_transaction.journal_entry_id:
        # reverse_journal يردّ رصيد الخزينة في المعاملة نفسها.
        release_journal = release.treasury_transaction.journal_entry
        reverse_journal(
            release_journal,
            created_by=actor,
            entry_date=_reversal_entry_date(release_journal, entry_date, label="عكس صرف التأمين"),
        )
    release.status = InsuranceRelease.Status.REVERSED
    release.save(update_fields=["status", "updated_at"])
    _log(
        actor,
        company,
        "reverse",
        "insurance_release",
        release,
        str(release.amount),
        {"owner": release.owner_id},
    )
    return release


def _deducted_by_as_of(*, company, branch, as_of, field):
    """{رقم المستند: المخصوم منه فعليًا حتى تاريخ} من خصومات التسويات المرحّلة.

    بند ٦٣: التقارير كانت بتقرأ حقل `amount_recovered`/`amount_applied`
    الحالي (حالة النهارده) وتقدمه بتاريخ فترة ماضية. الخصم التاريخي هو
    صف SettlementDeduction على تسوية مرحّلة تاريخها <= as_of ولم يُعكس.
    """
    base = SettlementDeduction.objects.filter(
        settlement__company=company,
        settlement__status=OwnerSettlement.Status.POSTED,
    )
    if branch is not None:
        base = base.filter(settlement__branch=branch)
    key = f"{field}_id"
    # مستندات لها صفوف خصم مرحّلة أصلًا (بأي تاريخ) — وحدها يُعتمد عليها.
    # مستند قديم بلا صفوف خصم (مرحّل قبل وجود الصفوف) لا تاريخ لخصمه،
    # فمرجعه حقله المحفوظ نفسه، وإلا ظهر «مفتوحًا» في تقرير ماضي وهو مسوّى.
    with_rows = set(base.exclude(**{f"{field}__isnull": True}).values_list(key, flat=True))
    qs = base.filter(settlement__settlement_date__lte=as_of, reversed_at__isnull=True)
    totals = {
        row[key]: money(row["total"]) for row in qs.values(key).annotate(total=Sum("amount")) if row[key] is not None
    }
    return totals, with_rows


def logistics_reports(company, *, branch=None, date_from=None, date_to=None):
    """تقارير نقل مطابقة للدفاتر.

    الإيراد/التكلفة/الربح (client_total/owner_gross/profit) لا تُحسب
    إلا لبوليصة فاتورتها مرحّلة وقيدها سارٍ، بعد بنود الإضافة/الخصم
    المرنة والمرتجعات المرحّلة سارية القيد. البوليصة في الطريق أو
    المسلمة غير المفوترة (ومنها فاتورة معكوسة لم تُحرَّر بعد) تظهر في
    أعمدة منفصلة، لا إيرادًا وربحًا وهميين.
    """
    _assert_report_period(date_from, date_to)
    waybills_qs = (
        Waybill.objects.filter(company=company)
        .select_related(
            "shipper",
            "owner",
            "delegate",
            "sales_invoice",
            "sales_invoice__journal_entry",
            "owner_journal",
            "cost_recognition_journal",
            "unbilled_revenue_journal",
        )
        .prefetch_related(
            # بنود البوليصة وبنود قيد صاحب العربية (مع حساباتها) تُقرأ مرة واحدة
            # للتقرير كله بدل استعلام لكل بوليصة (N+1 في تقارير تمر على مئات البوالص).
            "extra_charges",
            "owner_journal__lines__account",
        )
    )
    # بند ٢٣٠: كل قراءة للفاتورة أو للحالة تكون **حتى نهاية الفترة**
    # المطلوبة، لا حتى اليوم. تقرير شهر قديم لا يتغير لأن مستندًا تحرك
    # اليوم. وبلا تاريخ نهاية (تقرير مفتوح) المرجع هو اليوم.
    as_of = date_to
    if branch is not None:
        waybills_qs = waybills_qs.filter(branch=branch)
    if date_from:
        waybills_qs = waybills_qs.filter(pickup_date__gte=date_from)
    if date_to:
        waybills_qs = waybills_qs.filter(pickup_date__lte=date_to)
    waybills = list(
        waybills_qs.prefetch_related(
            "extra_charges",
            "owner_journal__lines__account",
            "sales_invoice__transport_adjustments",
            "sales_invoice__adjustments",
            "sales_invoice__returns__journal_entry",
        )
    )

    def invoice_is_effective(wb, as_of=None):
        """فاتورة سارية **حتى تاريخ الفترة**، لا حتى اليوم.

        بند ٢٣٠: بوليصة سُوّيت أو فُوترت بعد نهاية الفترة كانت تخرج من
        تقرير الشهر القديم بأثر رجعي، لأن القراءة كانت بحالة النهارده.
        """
        invoice = wb.sales_invoice
        if not (
            invoice
            and invoice.status == SalesInvoice.Status.POSTED
            and journal_entry_is_effective(invoice.journal_entry)
        ):
            return False
        if as_of is not None and invoice.journal_entry.entry_date > as_of:
            return False
        return True

    def effective_status(wb, as_of=None):
        if wb.status == Waybill.Status.CANCELLED:
            return wb.status
        if invoice_is_effective(wb, as_of):
            return Waybill.Status.SETTLED if wb.settlement_id else Waybill.Status.INVOICED
        if wb.status in (Waybill.Status.DELIVERED, Waybill.Status.INVOICED, Waybill.Status.SETTLED):
            # فاتورة معكوسة/مسودة لا تجعلها مفوترة أو مسوّاة في التقرير.
            return Waybill.Status.DELIVERED
        return wb.status

    # توزيع مبالغ الفاتورة (بنود مرنة ومرتجعات) على بوالصها بنسبة
    # قيمة كل بوليصة من إجمالي بوالص الفاتورة كلها، لا المختارة فقط.
    effective_invoice_ids = {wb.sales_invoice_id for wb in waybills if invoice_is_effective(wb, as_of)}
    invoice_weights = {}
    document_weight_waybills = 0
    if effective_invoice_ids:
        # قيود التسليم تُقرأ مرة واحدة لكل بوالص الفواتير السارية، وأوزانها
        # تُحسب من خريطة جاهزة بدل استعلام بنود لكل بوليصة (N+1).
        other_waybills = list(
            Waybill.objects.filter(company=company, sales_invoice_id__in=effective_invoice_ids)
            .select_related("unbilled_revenue_journal")
            .prefetch_related("extra_charges")
        )
        ledger_by_entry = _delivery_revenue_by_entry(
            wb.unbilled_revenue_journal_id for wb in other_waybills if wb.status != Waybill.Status.CANCELLED
        )
        for other in other_waybills:
            if other.status == Waybill.Status.CANCELLED:
                continue
            weight, weight_source = _waybill_weight(
                other,
                as_of=as_of,
                ledger_revenue=ledger_by_entry.get(other.unbilled_revenue_journal_id, ZERO),
            )
            if weight_source == "document":
                document_weight_waybills += 1
            invoice_weights.setdefault(other.sales_invoice_id, {})[other.pk] = weight

    def allocate(invoice_id, total):
        """{waybill_id: share} بمليم مضبوط حين كل بوالص الفاتورة مختارة."""
        weights = invoice_weights.get(invoice_id) or {}
        selected = [wb.pk for wb in waybills if wb.sales_invoice_id == invoice_id and wb.pk in weights]
        denominator = sum(weights.values(), ZERO)
        shares = {}
        for pk in selected:
            weight = weights[pk]
            shares[pk] = money(total * weight / denominator) if denominator > 0 else money(total / len(selected))
        if selected and set(selected) == set(weights):
            residual = money(total - sum(shares.values(), ZERO))
            if residual:
                shares[selected[-1]] = money(shares[selected[-1]] + residual)
        return shares

    # مبالغ كل فاتورة سارية: صافي قبل الضريبة شامل البنود المرنة،
    # والبنود وحدها، والمرتجعات قبل الضريبة وبإجماليها.
    invoice_amounts = {}
    for wb in waybills:
        invoice = wb.sales_invoice
        if not invoice_is_effective(wb, as_of) or invoice.pk in invoice_amounts:
            continue
        adjustments = list(invoice.transport_adjustments.all()) + list(invoice.adjustments.all())
        rate = Decimal(str(invoice.exchange_rate or "1"))
        adjustments_total = sum(
            (money(adj.signed_amount * rate) for adj in adjustments),
            ZERO,
        )
        returns = [
            ret
            for ret in invoice.returns.all()
            if ret.status == SalesReturn.Status.POSTED and journal_entry_is_effective(ret.journal_entry)
        ]
        invoice_amounts[invoice.pk] = {
            "net_pretax": money(invoice.subtotal - invoice.discount_total),
            "adjustments": money(adjustments_total),
            "returns_pretax": money(sum((ret.subtotal - ret.discount_total for ret in returns), ZERO)),
            "returns_total": money(sum((ret.total for ret in returns), ZERO)),
        }
    allocated = {
        invoice_id: {key: allocate(invoice_id, amounts[key]) for key in ("net_pretax", "adjustments", "returns_pretax")}
        for invoice_id, amounts in invoice_amounts.items()
    }

    metrics = {}
    for wb in waybills:
        amounts = compute_waybill_amounts(wb)
        status = effective_status(wb, as_of)
        deferred = _deferred_waybill_cost(wb)
        cost_recognized = bool(wb.cost_recognition_journal_id and wb.cost_recognition_journal.status == "POSTED")
        row = {
            "status": status,
            "client_total": ZERO,
            "owner_gross": ZERO,
            "profit": ZERO,
            "adjustments_total": ZERO,
            "returns_total": ZERO,
            "additions_subtotal": ZERO,
            "in_transit_client_total": ZERO,
            "in_transit_owner_gross": ZERO,
            "in_transit_profit": ZERO,
            "uninvoiced_client_total": ZERO,
            "deferred_cost": ZERO,
        }
        if status == Waybill.Status.CANCELLED:
            pass
        elif invoice_is_effective(wb, as_of):
            shares = allocated.get(wb.sales_invoice_id, {})
            row["adjustments_total"] = shares.get("adjustments", {}).get(wb.pk, ZERO)
            row["returns_total"] = shares.get("returns_pretax", {}).get(wb.pk, ZERO)
            row["client_total"] = money(shares.get("net_pretax", {}).get(wb.pk, ZERO) - row["returns_total"])
            # التكلفة المثبتة في 6100 فعلًا؛ بوليصة قديمة بلا قيد
            # تسليم تأخذ مستحقها الاسمي حتى لا يختفي الربح.
            if cost_recognized:
                row["owner_gross"] = deferred
            elif wb.owner_journal_id and deferred > 0:
                # بوليصة قديمة: تكلفتها ما زالت مؤجلة في 1220 حتى الفوترة.
                row["deferred_cost"] = deferred
            else:
                row["owner_gross"] = amounts["owner_gross"]
            row["additions_subtotal"] = amounts["additions_subtotal"]
            row["profit"] = money(row["client_total"] - row["owner_gross"])
        elif status == Waybill.Status.DELIVERED:
            row["uninvoiced_client_total"] = amounts["client_total"]
            # التكلفة غير المفوترة: المؤجلة فعلًا في 1220 (بوالص قديمة)
            # أو المثبتة في 6100 عند التسليم (البوالص الجديدة). الرقم نفسه
            # الذي كان يظهر قبل نقل الاعتراف، فلا يتغير تقرير قائم.
            row["deferred_cost"] = deferred if deferred > 0 else amounts["owner_gross"]
        elif status == Waybill.Status.IN_TRANSIT:
            row["in_transit_client_total"] = amounts["client_total"]
            row["in_transit_owner_gross"] = amounts["owner_gross"]
            row["in_transit_profit"] = amounts["profit_amount"]
        metrics[wb.pk] = row

    money_keys = (
        "client_total",
        "owner_gross",
        "profit",
        "adjustments_total",
        "returns_total",
        "additions_subtotal",
        "in_transit_client_total",
        "in_transit_owner_gross",
        "in_transit_profit",
        "uninvoiced_client_total",
        "deferred_cost",
    )

    def grouped(key_fn, name_fn):
        rows = {}
        for wb in waybills:
            if wb.status == Waybill.Status.CANCELLED:
                continue
            key = key_fn(wb)
            row = rows.setdefault(
                key,
                {"id": key, "name": name_fn(wb), "waybills": 0, **{k: ZERO for k in money_keys}},
            )
            row["waybills"] += 1
            for key_name in money_keys:
                row[key_name] += metrics[wb.pk][key_name]
        return [
            {**row, **{k: str(money(row[k])) for k in money_keys}}
            for row in sorted(rows.values(), key=lambda r: str(r["name"]))
        ]

    uninvoiced = [
        {
            "id": wb.pk,
            "number": wb.number,
            "shipper": wb.shipper.name,
            "shipper_name": wb.shipper.name,
            "delegate": wb.delegate_name,
            "owner": wb.owner.name,
            "owner_name": wb.owner.name,
            "route": f"{wb.origin} → {wb.destination}",
            "status": Waybill.Status.DELIVERED,
            "status_display": Waybill.Status.DELIVERED.label,
            "client_total": str(metrics[wb.pk]["uninvoiced_client_total"]),
            "grand_total": str(metrics[wb.pk]["uninvoiced_client_total"]),
            "deferred_cost": str(metrics[wb.pk]["deferred_cost"]),
            "unbilled_revenue": str(compute_waybill_amounts(wb)["client_total"]),
            "accrued_cost": str(compute_waybill_amounts(wb)["owner_gross"]),
            "additions_subtotal": str(compute_waybill_amounts(wb)["additions_subtotal"]),
            "profit": str(wb.profit_amount),
        }
        for wb in waybills
        if metrics[wb.pk]["status"] == Waybill.Status.DELIVERED
    ]

    # مستحقات الشركات من فواتير النقل السارية فقط، بعد المرتجعات.
    from retail.services import sales_invoice_payment_map

    invoices = []
    seen_invoices = set()
    for wb in waybills:
        if invoice_is_effective(wb, as_of) and wb.sales_invoice_id not in seen_invoices:
            seen_invoices.add(wb.sales_invoice_id)
            invoices.append(wb.sales_invoice)
    payments = sales_invoice_payment_map(company, invoices)
    company_rows = {}
    for invoice in invoices:
        row = company_rows.setdefault(
            invoice.customer_id,
            {
                "id": invoice.customer_id,
                "name": invoice.customer.name if invoice.customer else "",
                "invoiced": ZERO,
                "returns": ZERO,
                "collected": ZERO,
                "outstanding": ZERO,
            },
        )
        paid = payments.get(invoice.pk, {}).get("paid_amount", ZERO)
        remaining = payments.get(invoice.pk, {}).get("remaining_amount")
        returns_total = invoice_amounts.get(invoice.pk, {}).get("returns_total", ZERO)
        net_total = invoice.total - (invoice.wht_amount or ZERO) - returns_total
        row["invoiced"] += net_total
        row["returns"] += returns_total
        row["collected"] += paid
        row["outstanding"] += remaining if remaining is not None else max(net_total - paid, ZERO)

    # تعداد الأصحاب = اتحاد البوالص + المطالبات + العهد + الدفعات داخل
    # النطاق: صاحب عربية له مطالبة/عهدة/دفعة في الفرع بلا بوليصة فيه كان
    # يسقط من التقرير كليًا وتُفقد أرقامه صامتة.
    from partners.models import Supplier

    # branch=NULL يعني «غير منسوب»: يظهر في تقرير كل الفروع فقط ولا
    # يتوزّع على فرع بعينه (نفس قاعدة فلتر البوالص القائم).
    owner_ids = {wb.owner_id for wb in waybills}
    for model in (
        OwnerClaim,
        DriverCustody,
        OwnerAdvance,
        OwnerSettlement,
        OwnerClaimSettlement,
        InsuranceRelease,
    ):
        scoped = model.objects.filter(company=company)
        if branch is not None:
            scoped = scoped.filter(branch=branch)
        owner_ids.update(scoped.values_list("owner_id", flat=True))
    owners = list(Supplier.objects.filter(pk__in=owner_ids))
    # بند ٦٣: التقارير كانت بتقرأ أرصدة المطالبات والعهد والدفعات "النهارده"
    # وتقدمها بتاريخ فترة ماضية. لما يكون في تاريخ نهاية فترة، كل رقم
    # يُقرأ من مستنداته ومخصوماته حتى ذلك التاريخ. وبلا تاريخ (تقرير مفتوح)
    # المرجع اليوم، والنتيجة زي ما كانت بالحرف.
    as_of = date_to
    claim_deductions, claims_with_rows = (
        _deducted_by_as_of(company=company, branch=branch, as_of=as_of, field="claim") if as_of else ({}, set())
    )
    custody_deductions, custodies_with_rows = (
        _deducted_by_as_of(company=company, branch=branch, as_of=as_of, field="custody") if as_of else ({}, set())
    )
    advance_deductions, advances_with_rows = (
        _deducted_by_as_of(company=company, branch=branch, as_of=as_of, field="advance") if as_of else ({}, set())
    )
    # المطالبة لها مصدر تاريخ ثانٍ غير صفوف الخصم: مستند تسويتها
    # (`OwnerClaimSettlement`) بتاريخ `settlement_date`. مستند قديم بلا
    # صفوف خصم لا يُقرأ بحقله المحفوظ قبل التأكد أنه بلا تسوية مرحّلة أصلًا،
    # وإلا ظهرت مطالبة اتسوّت في مارس «مسوّاة» في تقرير يناير.
    claims_with_settlements: set = set()
    claim_settlements_by_as_of: dict = {}
    if as_of:
        claim_settlements = OwnerClaimSettlement.objects.filter(
            claim__company=company, status=OwnerClaimSettlement.Status.POSTED
        )
        if branch is not None:
            claim_settlements = claim_settlements.filter(claim__branch=branch)
        claims_with_settlements = set(claim_settlements.values_list("claim_id", flat=True))
        claim_settlements_by_as_of = {
            row["claim_id"]: money(row["total"])
            for row in claim_settlements.filter(settlement_date__lte=as_of, reversed_at__isnull=True)
            .values("claim_id")
            .annotate(total=Sum("amount"))
        }
    settled_waybills_by_as_of = set()
    if as_of:
        settled_waybills_by_as_of = set(
            OwnerSettlementLine.objects.filter(
                settlement__company=company,
                settlement__status=OwnerSettlement.Status.POSTED,
                settlement__settlement_date__lte=as_of,
                reversed_at__isnull=True,
            ).values_list("waybill_id", flat=True)
        )
        # تسوية قديمة بلا سطور: البوليصة مربوطة بها (`settlement_id`) وهي
        # مسوّاة قبل التاريخ، فتُعدّ مسوّاة كما كان يقرأها المسار القديم.
        settled_waybills_by_as_of |= set(
            Waybill.objects.filter(
                company=company,
                settlement__status=OwnerSettlement.Status.POSTED,
                settlement__settlement_date__lte=as_of,
            ).values_list("pk", flat=True)
        )
    owner_balances = (_owner_balances_per_owner if _OWNER_BALANCES_LEGACY else _owner_balances_batched)(
        owners=owners,
        waybills=waybills,
        metrics=metrics,
        as_of=as_of,
        company=company,
        branch=branch,
        date_to=date_to,
        settled_waybills_by_as_of=settled_waybills_by_as_of,
        claims_with_rows=claims_with_rows,
        claim_deductions=claim_deductions,
        claims_with_settlements=claims_with_settlements,
        claim_settlements_by_as_of=claim_settlements_by_as_of,
        custodies_with_rows=custodies_with_rows,
        custody_deductions=custody_deductions,
        advances_with_rows=advances_with_rows,
        advance_deductions=advance_deductions,
    )

    custody_rows = {}
    custody_query = DriverCustody.objects.filter(company=company).exclude(status=DriverCustody.Status.REVERSED)
    if branch is not None:
        custody_query = custody_query.filter(branch=branch)
    if as_of:
        custody_query = custody_query.filter(custody_date__lte=as_of)
    for custody in custody_query.select_related("driver", "owner"):
        row = custody_rows.setdefault(
            custody.driver_id,
            {"id": custody.driver_id, "name": custody.driver.name, "owner": custody.owner.name, "balance": ZERO},
        )
        row["balance"] += (
            max(
                money(
                    custody.amount
                    - (
                        custody_deductions.get(custody.pk, ZERO)
                        if custody.pk in custodies_with_rows
                        else custody.amount_recovered
                    )
                ),
                ZERO,
            )
            if as_of
            else custody.remaining
        )

    period_rows = {}
    for wb in waybills:
        if wb.status == Waybill.Status.CANCELLED or not wb.pickup_date:
            continue
        period = wb.pickup_date.strftime("%Y-%m")
        row = period_rows.setdefault(period, {"period": period, "waybills": 0, **{k: ZERO for k in money_keys}})
        row["waybills"] += 1
        for key_name in money_keys:
            row[key_name] += metrics[wb.pk][key_name]

    by_status = grouped(
        lambda wb: metrics[wb.pk]["status"],
        lambda wb: Waybill.Status(metrics[wb.pk]["status"]).label,
    )
    for row in by_status:
        row["status"] = row["id"]
        row["status_display"] = row["name"]

    summary = {
        key_name: str(
            money(
                sum(
                    (metrics[wb.pk][key_name] for wb in waybills if wb.status != Waybill.Status.CANCELLED),
                    ZERO,
                )
            )
        )
        for key_name in money_keys
    }
    return {
        "summary": summary,
        # بند ٢٣٠: إفصاح الأساس — الحالة والوزن يُقرآن حتى نهاية الفترة لا حتى اليوم،
        # فما هنا رقم دفتر بتاريخه لا صورة الحالة الحالية. البوالص القديمة
        # بلا قيد تسليم وزنها من سعر المستند (تقديري) وعددها معلن.
        "basis_note": (
            "التقرير يُقرأ حتى نهاية الفترة المطلوبة: الفاتورة السارية تاريخ قيدها، "
            "ووزن توزيع إيراد الفاتورة من قيد التسليم لا من سعر المستند الحالي. "
            "تقرير شهر مضى لا يتغير لأن مستندًا تحرك اليوم."
        ),
        "weight_basis": {
            "document_fallback_waybills": document_weight_waybills,
            "note": (
                "document_fallback_waybills = بوالص قديمة بلا قيد تسليم، وزن توزيعها من سعر "
                "المستند وهو تقديري لا رقم دفتر."
            ),
        },
        "by_shipper": grouped(lambda wb: wb.shipper_id, lambda wb: wb.shipper.name),
        "by_delegate": grouped(lambda wb: wb.delegate_id or 0, lambda wb: wb.delegate_name or "بدون مندوب"),
        "by_owner": grouped(lambda wb: wb.owner_id, lambda wb: wb.owner.name),
        "by_route": grouped(lambda wb: f"{wb.origin}→{wb.destination}", lambda wb: f"{wb.origin} → {wb.destination}"),
        "by_status": by_status,
        "profit_by_period": [
            {**row, **{k: str(money(row[k])) for k in money_keys}}
            for row in sorted(period_rows.values(), key=lambda r: r["period"])
        ],
        "uninvoiced_delivered": uninvoiced,
        "uninvoiced_total": str(money(sum((Decimal(r["client_total"]) for r in uninvoiced), ZERO))),
        "uninvoiced_deferred_cost_total": str(money(sum((Decimal(r["deferred_cost"]) for r in uninvoiced), ZERO))),
        "uninvoiced_accrued_cost_total": str(money(sum((Decimal(r["accrued_cost"]) for r in uninvoiced), ZERO))),
        "shipper_receivables": [
            {**row, **{k: str(money(row[k])) for k in ("invoiced", "returns", "collected", "outstanding")}}
            for row in sorted(company_rows.values(), key=lambda r: r["name"])
        ],
        "owner_balances": sorted(owner_balances, key=lambda r: r["name"]),
        # أقسام على مستوى الشركة لا تتبع الفرع المختار (تُعرض معنونة كذلك).
        # مع تقرير مقيّد بفرع صارت هذه الأقسام مصفّاة بالفرع، فلا تُعنون
        # «على مستوى الشركة» بعد الآن.
        "company_level_sections": ([] if branch is not None else ["owner_balances", "driver_custody_balances"]),
        "driver_custody_balances": [
            {**row, "balance": str(money(row["balance"]))}
            for row in sorted(custody_rows.values(), key=lambda r: r["name"])
            if row["balance"] != 0
        ],
    }


@transaction.atomic
def release_waybills_of_deleted_invoice(invoice):
    """تحرير بوالص فاتورة مسودة حُذفت: ترجع «مسلمة غير مفوترة» بلا فاتورة.

    الحذف يُفرغ ربط الفاتورة في البوليصة (SET_NULL) ويتركها INVOICED،
    فتخرج من قائمة المسلمة غير المفوترة ولا يمكن فوترتها أبدًا.
    """
    waybills = list(
        Waybill.objects.select_for_update(of=("self",))
        .filter(company=invoice.company, sales_invoice=invoice)
        .order_by("id")
    )
    for waybill in waybills:
        waybill.sales_invoice = None
        waybill.invoiced_at = None
        waybill.status = Waybill.Status.SETTLED if waybill.settlement_id else Waybill.Status.DELIVERED
        waybill.save(update_fields=["sales_invoice", "invoiced_at", "status", "updated_at"])
        _log(
            None,
            waybill.company,
            "update",
            "waybill",
            waybill,
            waybill.number,
            {"event": "release_after_invoice_delete", "invoice": invoice.number, "status": waybill.status},
        )
    return waybills


def shipper_collections_report(company, *, branch=None, date_from=None, date_to=None) -> dict:
    """تحصيل الشركات المشحون لها + مطابقة 2120 (BUG-M064).

    قسمان:
    - الشحّانون: الأعمار والكشف على أساس تاريخ الاعتراف (تاريخ قيد فاتورة
      النقل المرحّلة السارية)، لا تاريخ التحميل. تقرير النقل كان يفلتر
      `pickup_date`، فبوليصة تحميلها في نوفمبر وفاتورتها في ديسمبر تسقط من
      الاثنين. الأرصدة من خريطة السداد، والأعمار من `ar_aging` بنفس التاريخ.
    - 2120: الحركة من الدفتر أولًا — `general_ledger` على الحساب نفسه،
      والختامي = الافتتاحي + مدين − دائن، ويُقارن بالميزان لنفس التاريخ.
      التفصيل لكل صاحب عربية مشتق من مستندات القيود (source_type/source_id)
      لأن الحساب بلا بُعد شريك؛ وكل سطر بلا مستند يظهر في «غير مُخصَّص»
      بالرقم ولا يُوزَّع. لا يُعاد حساب أي مبلغ من المستندات.
    """
    _assert_report_period(date_from, date_to)
    from accounting.models import JournalEntry, JournalLine
    from reports.services import ar_aging, general_ledger, trial_balance
    from retail.models import CustomerReceipt, SalesInvoice
    from retail.services import sales_invoice_payment_map

    as_of = date_to or clock_today()
    start = date_from or as_of.replace(month=1, day=1)

    def _fmt(value):
        return str(money(value or Decimal("0")))

    # ---------- قسم الشحّانين ----------
    invoices_by_shipper: dict[int, set[int]] = {}
    unbilled_by_shipper: dict[int, int] = {}
    billed_by_shipper: dict[int, Decimal] = {}
    names: dict[int, str] = {}

    waybills = Waybill.objects.filter(company=company).select_related(
        "shipper", "sales_invoice", "sales_invoice__journal_entry"
    )
    if branch is not None:
        waybills = waybills.filter(branch=branch)
    for waybill in waybills:
        invoice = waybill.sales_invoice
        names[waybill.shipper_id] = waybill.shipper.name
        recognized = None
        if (
            invoice is not None
            and invoice.status == SalesInvoice.Status.POSTED
            and invoice.journal_entry_id
            and journal_entry_is_effective(invoice.journal_entry)
        ):
            recognized = invoice.journal_entry.entry_date
        if recognized is None:
            unbilled_by_shipper[waybill.shipper_id] = unbilled_by_shipper.get(waybill.shipper_id, 0) + 1
            continue
        if date_from and recognized < date_from:
            continue
        if recognized > as_of:
            continue
        invoices_by_shipper.setdefault(waybill.shipper_id, set()).add(invoice.pk)
        billed_by_shipper[waybill.shipper_id] = billed_by_shipper.get(waybill.shipper_id, Decimal("0")) + money(
            invoice.total - (invoice.wht_amount or Decimal("0"))
        )

    invoice_ids = [pk for ids in invoices_by_shipper.values() for pk in ids]
    payment_map = (
        sales_invoice_payment_map(company, list(SalesInvoice.objects.filter(pk__in=invoice_ids))) if invoice_ids else {}
    )
    discount_by_shipper: dict[int, Decimal] = {}
    for shipper_id, ids in invoices_by_shipper.items():
        for pk in ids:
            row = payment_map.get(pk) or {}
            discount_by_shipper[shipper_id] = discount_by_shipper.get(shipper_id, Decimal("0")) + money(
                row.get("discount_amount") or Decimal("0")
            )

    receipts_qs = CustomerReceipt.objects.filter(company=company, receipt_date__lte=as_of).select_related(
        "treasury_transaction__journal_entry"
    )
    if branch is not None:
        receipts_qs = receipts_qs.filter(branch=branch)
    if date_from:
        receipts_qs = receipts_qs.filter(receipt_date__gte=date_from)
    collected_by_shipper: dict[int, Decimal] = {}
    for receipt in receipts_qs:
        if receipt.customer_id not in invoices_by_shipper:
            continue
        if receipt.treasury_transaction_id and not journal_entry_is_effective(
            receipt.treasury_transaction.journal_entry
        ):
            continue
        collected_by_shipper[receipt.customer_id] = collected_by_shipper.get(receipt.customer_id, Decimal("0")) + money(
            receipt.amount
        )

    aging = ar_aging(company, as_of, branch)
    aging_by_customer = {row["customer_id"]: row for row in aging["customers"]}

    # «متبقٍ» هو الرصيد المفتوح كما في التاريخ، لا متبقي فواتير الفترة وحدها:
    # شحّان فواتيره كلها قبل الفترة كان يسقط من الجدول ومن الإجماليات معًا،
    # فيظهر متبقٍ أقل من الحقيقة (والأعمار بترجع من ar_aging أصلًا). النطاق
    # يبقى الشحّانين — أي عميل ظهر على بوليصة — لا كل عملاء الشركة.
    remaining_by_shipper: dict[int, Decimal] = {}
    for shipper_id in set(invoices_by_shipper) | set(names):
        buckets = aging_by_customer.get(shipper_id)
        if buckets is None:
            if shipper_id in invoices_by_shipper:
                remaining_by_shipper[shipper_id] = ZERO
            continue
        remaining_by_shipper[shipper_id] = money(Decimal(str(buckets.get("total") or "0")))
    # الشحّان اللي رصيده صفر ومفيش له فواتير في الفترة ماله لازمة في التقرير.
    shipper_ids = {
        shipper_id
        for shipper_id, balance in remaining_by_shipper.items()
        if shipper_id in invoices_by_shipper or money(balance) != ZERO
    }

    shippers = []
    for shipper_id in sorted(
        shipper_ids,
        key=lambda pk: (
            -billed_by_shipper.get(pk, Decimal("0")),
            -remaining_by_shipper.get(pk, Decimal("0")),
        ),
    ):
        buckets = aging_by_customer.get(shipper_id) or {}
        shippers.append(
            {
                "shipper_id": shipper_id,
                "shipper_name": names.get(shipper_id, ""),
                "billed": _fmt(billed_by_shipper.get(shipper_id)),
                "collected": _fmt(collected_by_shipper.get(shipper_id)),
                "remaining": _fmt(remaining_by_shipper.get(shipper_id)),
                "discount": _fmt(discount_by_shipper.get(shipper_id)),
                "unbilled_waybills": unbilled_by_shipper.get(shipper_id, 0),
                "aging": {
                    "current": buckets.get("current", "0.00"),
                    "1_30": buckets.get("1_30", "0.00"),
                    "31_60": buckets.get("31_60", "0.00"),
                    "61_90": buckets.get("61_90", "0.00"),
                    "over_90": buckets.get("over_90", "0.00"),
                    "total": buckets.get("total", "0.00"),
                    "overdue": buckets.get("overdue", "0.00"),
                },
                "statement": {"partner_type": "customer", "partner_id": shipper_id},
            }
        )

    # ---------- قسم المصروفات المستحقة: الدفتر أولًا ----------
    # الحساب من الربط (الربط ثم ٢١٢٠): تقرير يقرأ ٢١٢٠ وحده يعرض صفرًا
    # لشركة ربطت مستحقاتها على حساب فرعي من شجرتها.
    try:
        account = accrued_expense_account(company)
    except ValueError:
        # ربط غير صالح (حساب شركة أخرى أو موقوف): لا يُسقط التقرير كله،
        # والقسم يظهر فارغًا كما كان قبل الترحيل.
        account = None
    accrued_code = account.code if account is not None else "2120"
    empty_section = {
        "account": accrued_code,
        "account_name": account.name_ar if account is not None else "مصروفات مستحقة",
        "opening_balance": "0.00",
        "totals": {"debit": "0.00", "credit": "0.00"},
        "closing_balance": "0.00",
        "movement": "0.00",
        "trial_balance": "0.00",
        "ties": True,
        "lines": [],
        "owners": [],
        "unassigned": {"amount": "0.00", "lines": 0},
        "open_claims": {"amount": "0.00", "count": 0},
        "write_off_reference": "0.00",
    }
    if account is None:
        section = dict(empty_section)
    else:
        # التوزيع والأعمار من كل سطور الحساب لحد as_of، والحركة من الفترة.
        # لو التوزيع اتبنى من سطور الفترة بس، الافتتاحي يبقى بره والمساواة
        # اللي بتتحقق تبقى «حركة الفترة» لا «الختامي»، ومطالبة قديمة ما
        # تظهرش في +90 خالص.
        full = general_ledger(company, account, datetime.date.min, as_of, branch)
        ledger = general_ledger(company, account, start, as_of, branch)
        entry_ids = [row["entry_id"] for row in full["lines"]]
        entries = {
            row["id"]: row
            for row in JournalEntry.objects.filter(pk__in=entry_ids).values("id", "source_type", "source_id", "number")
        }
        claim_ids = {
            int(row["source_id"])
            for row in entries.values()
            if row["source_type"] == "owner_claim" and str(row["source_id"]).isdigit()
        }
        settlement_ids = {
            int(row["source_id"])
            for row in entries.values()
            if row["source_type"] == "owner_claim_settlement" and str(row["source_id"]).isdigit()
        }
        claims = {c.pk: c for c in OwnerClaim.objects.filter(pk__in=claim_ids).select_related("owner")}
        settlements = {
            s.pk: s for s in OwnerClaimSettlement.objects.filter(pk__in=settlement_ids).select_related("owner", "claim")
        }
        counter_lines: dict[int, list[str]] = {}
        for line in (
            JournalLine.objects.filter(entry_id__in=entry_ids).exclude(account=account).select_related("account")
        ):
            counter_lines.setdefault(line.entry_id, []).append(line.account.code)

        lines = []
        per_owner: dict[int, Decimal] = {}
        owner_names: dict[int, str] = {}
        credits: dict[int, list[list]] = {}
        debits: dict[int, list[list]] = {}
        unassigned_amount = Decimal("0")
        unassigned_lines = 0
        for row in full["lines"]:
            entry = entries.get(row["entry_id"]) or {}
            source_type = entry.get("source_type") or ""
            source_id = entry.get("source_id")
            debit = Decimal(row["debit"])
            credit = Decimal(row["credit"])
            delta = credit - debit
            owner_id = None
            document_type = ""
            document_number = ""
            document_date = None
            if source_type == "owner_claim" and str(source_id).isdigit() and int(source_id) in claims:
                claim = claims[int(source_id)]
                owner_id = claim.owner_id
                document_type = "claim"
                document_number = getattr(claim, "number", "") or f"CLAIM-{claim.pk}"
                document_date = claim.claim_date
            elif source_type == "owner_claim_settlement" and str(source_id).isdigit() and int(source_id) in settlements:
                settlement = settlements[int(source_id)]
                owner_id = settlement.owner_id
                document_type = "settlement"
                document_number = getattr(settlement, "number", "") or f"SETTLE-{settlement.pk}"
                document_date = settlement.settlement_date
            if owner_id is None:
                unassigned_amount += delta
                unassigned_lines += 1
            else:
                owner_names[owner_id] = (claims.get(int(source_id)) or settlements.get(int(source_id))).owner.name
                per_owner[owner_id] = per_owner.get(owner_id, Decimal("0")) + delta
                if delta > 0:
                    credits.setdefault(owner_id, []).append([document_date, delta])
                elif delta < 0:
                    debits.setdefault(owner_id, []).append([document_date, -delta])
            if row["date"] < str(start):
                continue
            lines.append(
                {
                    "date": row["date"],
                    "entry_id": row["entry_id"],
                    "entry_number": row["entry_number"],
                    "debit": _fmt(debit),
                    "credit": _fmt(credit),
                    "source_type": source_type,
                    "source_id": source_id,
                    "document_type": document_type,
                    "document_number": document_number,
                    "document_date": str(document_date) if document_date else None,
                    "counter_accounts": counter_lines.get(row["entry_id"], []),
                    "owner_id": owner_id,
                    "owner_name": owner_names.get(owner_id, ""),
                    "assigned": owner_id is not None,
                }
            )

        # أعمار الرصيد المفتوح لكل صاحب عربية: مدين التسويات يستهلك أقدم دائن أولًا.
        owners = []
        for owner_id, net in sorted(per_owner.items(), key=lambda item: -item[1]):
            open_items = [[d, a] for d, a in credits.get(owner_id, [])]
            for _debit_date, amount in sorted(debits.get(owner_id, []), key=lambda item: item[0]):
                left = amount
                for item in open_items:
                    if left <= 0:
                        break
                    take = min(item[1], left)
                    item[1] -= take
                    left -= take
            buckets = {
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
            }
            for doc_date, amount in open_items:
                if amount <= 0:
                    continue
                age = (as_of - doc_date).days
                if age <= 0:
                    buckets["current"] += amount
                elif age <= 30:
                    buckets["1_30"] += amount
                elif age <= 60:
                    buckets["31_60"] += amount
                elif age <= 90:
                    buckets["61_90"] += amount
                else:
                    buckets["over_90"] += amount
            owners.append(
                {
                    "owner_id": owner_id,
                    "owner_name": owner_names.get(owner_id, ""),
                    "net_2120": _fmt(net),
                    "state": "credit" if net > 0 else ("debit" if net < 0 else "settled"),
                    "state_note": (
                        "" if net >= 0 else "رصيد مدين: مسوّى بأكثر من المطالبات المسجّلة عليه — راجع تسوياته"
                    ),
                    "aging": {key: _fmt(value) for key, value in buckets.items()},
                }
            )

        trial_rows = trial_balance(company, date_to=as_of, branch=branch)["rows"]
        trial_row = next((row for row in trial_rows if row["code"] == accrued_code), None)
        trial_balance_value = (
            Decimal(str(trial_row["credit"] or "0")) - Decimal(str(trial_row["debit"] or "0"))
            if trial_row
            else Decimal("0")
        )
        closing = Decimal(ledger["closing_balance"])
        opening = Decimal(ledger["opening_balance"])

        open_claims = OwnerClaim.objects.filter(
            company=company,
            destination=OwnerClaim.Destination.SHIPPER,
            status__in=(OwnerClaim.Status.APPROVED, OwnerClaim.Status.PARTIAL),
        )
        if branch is not None:
            open_claims = open_claims.filter(branch=branch)
        open_claims_amount = Decimal("0")
        open_claims_count = 0
        for claim in open_claims:
            settled = sum(
                (
                    s.amount + s.write_off
                    for s in claim.settlements.all()
                    if s.status == OwnerClaimSettlement.Status.POSTED
                ),
                Decimal("0"),
            )
            remaining = money(claim.amount - settled)
            if remaining > 0:
                open_claims_amount += remaining
                open_claims_count += 1

        write_off_lines = JournalLine.objects.filter(
            entry__in=JournalEntry.objects.filter(
                pk__in=[s.write_off_journal_entry_id for s in settlements.values() if s.write_off_journal_entry_id]
            ),
            account=bank_income_account(company),
        )
        write_off_reference = sum((line.credit - line.debit for line in write_off_lines), Decimal("0"))

        section = {
            "account": account.code,
            "account_name": account.name_ar,
            "opening_balance": _fmt(opening),
            "totals": {"debit": ledger["totals"]["debit"], "credit": ledger["totals"]["credit"]},
            "closing_balance": _fmt(closing),
            "movement": _fmt(closing - opening),
            "trial_balance": _fmt(trial_balance_value),
            "ties": money(trial_balance_value) == money(closing),
            "lines": lines,
            "owners": owners,
            "owners_total": _fmt(sum(per_owner.values(), Decimal("0"))),
            "unassigned": {"amount": _fmt(unassigned_amount), "lines": unassigned_lines},
            "open_claims": {"amount": _fmt(open_claims_amount), "count": open_claims_count},
            "write_off_reference": _fmt(write_off_reference),
        }

    header = (
        "حركة حساب 2120 «مصروفات مستحقة» من الدفتر لحد {date}، مطابقة للميزان، والتفصيل مشتق من "
        "مستندات القيود لأن الحساب بلا بُعد شريك. الهوية المتحققة: مجموع أرصدة أصحاب العربيات "
        "({owners}) + غير مُخصَّص ({unassigned}) = رصيد الحساب ({total})."
    ).format(
        date=as_of,
        owners=section["owners_total"],
        unassigned=section["unassigned"]["amount"],
        total=section["closing_balance"],
    )

    return {
        "company": company.id,
        "basis": "recognition_date",
        "date_from": str(date_from) if date_from else None,
        "date_to": str(as_of),
        "header": header,
        "shippers": shippers,
        "totals": {
            "billed": _fmt(sum(billed_by_shipper.values(), Decimal("0"))),
            "collected": _fmt(sum(collected_by_shipper.values(), Decimal("0"))),
            "remaining": _fmt(sum(remaining_by_shipper.values(), Decimal("0"))),
            "unbilled_waybills": sum(unbilled_by_shipper.values()),
        },
        "claim_liability_2120": section,
    }


def unbilled_revenue_report(company, *, as_of_date=None, branch=None):
    """الإيراد غير المفوتر والتكلفة المستحقة كما في تاريخ.

    السطور: بوالص سُلّمت في التاريخ المطلوب أو قبله ولم تُفوتر بفاتورة
    مرحّلة سارية بتاريخ فاتورتها نفسه أو قبله (فاتورة معكوسة لا تُخرج
    البوليصة من الاستحقاق). المبالغ قبل الضريبة: إيراد غير مفوتر =
    إجمالي الشركة، تكلفة مستحقة = مستحق صاحب العربية.

    المطابقة: رصيدا حسابي الإيراد غير المفوتر والذمم غير المفوترة
    المربوطين للشركة كما في التاريخ، والفرق بينهما وبين المستندات
    يظهر صريحًا (بوالص قديمة بلا استحقاق تُفسّره).
    """
    from accounting.services import accounting_settings

    as_of = as_of_date or clock_today()
    qs = (
        Waybill.objects.filter(
            company=company,
            status__in=(Waybill.Status.DELIVERED, Waybill.Status.INVOICED, Waybill.Status.SETTLED),
            delivery_date__lte=as_of,
        )
        .select_related(
            "shipper",
            "owner",
            "sales_invoice",
            "sales_invoice__journal_entry",
            "unbilled_revenue_journal",
        )
        .prefetch_related("extra_charges", "unbilled_revenue_journal__lines__account")
        .order_by("delivery_date", "number")
    )
    if branch is not None:
        qs = qs.filter(branch=branch)
    rows = []
    for waybill in qs:
        invoice = waybill.sales_invoice
        invoiced = bool(
            invoice
            and invoice.status == SalesInvoice.Status.POSTED
            and journal_entry_is_effective(invoice.journal_entry)
            and invoice.invoice_date <= as_of
        )
        if invoiced:
            continue
        amounts = compute_waybill_amounts(waybill)
        accrued = _unbilled_revenue(waybill)
        rows.append(
            {
                "id": waybill.pk,
                "number": waybill.number,
                "shipper_name": waybill.shipper.name,
                "owner_name": waybill.owner.name,
                "route": f"{waybill.origin} → {waybill.destination}",
                "delivery_date": str(waybill.delivery_date),
                "unbilled_revenue": str(amounts["client_total"]),
                "accrued_cost": str(amounts["owner_gross"]),
                "profit": str(amounts["profit_amount"]),
                "accrued_revenue": str(accrued),
                "accrued_by_journal": accrued > 0,
                "invoice_number": invoice.number if invoice else "",
                "invoice_status": invoice.status if invoice else "",
            }
        )
    totals = {
        key: money(sum((Decimal(row[key]) for row in rows), ZERO))
        for key in ("unbilled_revenue", "accrued_cost", "profit", "accrued_revenue")
    }

    lines = effective_journal_lines(company).filter(entry__entry_date__lte=as_of)
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))

    def account_balance(account):
        agg = lines.filter(account=account).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((agg["debit"] or ZERO) - (agg["credit"] or ZERO))

    settings_row = accounting_settings(company)
    revenue_account = settings_row.unbilled_revenue_account
    receivable_account = settings_row.unbilled_receivable_account
    if revenue_account is not None and receivable_account is not None:
        revenue_balance = money(-account_balance(revenue_account))
        receivable_balance = account_balance(receivable_account)
        gl = {
            "available": True,
            "revenue_account": {
                "code": revenue_account.code,
                "name": revenue_account.name_ar,
                "balance": str(revenue_balance),
            },
            "receivable_account": {
                "code": receivable_account.code,
                "name": receivable_account.name_ar,
                "balance": str(receivable_balance),
            },
            "revenue_difference": str(money(totals["accrued_revenue"] - revenue_balance)),
            "receivable_difference": str(money(totals["accrued_revenue"] - receivable_balance)),
        }
    else:
        gl = {
            "available": False,
            "detail": "حسابا الإيراد غير المفوتر والذمم غير المفوترة غير مربوطين لهذه الشركة.",
        }
    return {
        "as_of": str(as_of),
        "waybills": len(rows),
        "rows": rows,
        "totals": {**{key: str(value) for key, value in totals.items()}, "waybills": len(rows)},
        "gl": gl,
    }


# ---------------------------------------------------------------------------
# مصروفات الرحلات وربحيتها
# ---------------------------------------------------------------------------
TRIP_EXPENSE_SOURCE = "trip_expense"
MAINTENANCE_SOON_KM = Decimal("500")
VEHICLE_SOON_DAYS = 30


def trip_expense_default_account(company):
    """حساب المصروف الافتراضي: الربط «مصروفات الرحلات» للشركة إن وُجد وساريًا."""
    from accounting.services import accounting_settings

    account = accounting_settings(company).trip_expense_account
    if account is not None and account.company_id == company.pk and account.is_active:
        return account
    return None


def _check_expense_account(company, account):
    if account.company_id != company.pk:
        raise ValueError("حساب المصروف يتبع شركة أخرى — اختر حسابًا من دليل حسابات الشركة.")
    if account.kind != ChartOfAccount.Kind.EXPENSE:
        raise ValueError(
            f"الحساب {account.code} ({account.name_ar}) نوعه {account.get_kind_display()} — "
            "مصروف الرحلة يُرحَّل على حساب مصروفات."
        )
    if not account.is_active:
        raise ValueError(f"حساب المصروف {account.code} غير نشط — اختر حسابًا نشطًا.")


def _refresh_vehicle_reading(vehicle, *, odometer_km, kind):
    """تحديث عدّاد العربية وآخر صيانة من قراءة المصروف.

    العدّاد لا ينزل أبدًا: إيصال قديم بتاريخ أسبق يحمل قراءة أقل من قراءة
    العربية الحالية يبقى مسجلًا على المصروف ولا يُرجع عدّاد العربية للخلف.
    """
    fields = []
    if odometer_km is not None and odometer_km > vehicle.odometer_km:
        vehicle.odometer_km = odometer_km
        fields.append("odometer_km")
    if kind == TripExpense.Kind.MAINTENANCE and odometer_km is not None and odometer_km > vehicle.last_maintenance_km:
        vehicle.last_maintenance_km = odometer_km
        fields.append("last_maintenance_km")
    if fields:
        vehicle.save(update_fields=fields)


@transaction.atomic
def post_trip_expense(
    *,
    company,
    branch,
    trip,
    kind,
    amount,
    expense_date,
    account=None,
    payment_source=TripExpense.PaymentSource.TREASURY,
    treasury_account=None,
    description="",
    odometer_km=None,
    notes="",
    actor=None,
    owner=None,
):
    """تسجيل مصروف رحلة وترحيل قيده (خزينة أو مستحق) في معاملة واحدة.

    owner: من دفع المصروف فعلًا حين يكون مستحقًا. يُملأ افتراضيًا من صاحب
    عربية المركبة، ويُحفظ صراحةً فلا يبقى الالتزام بلا صاحب.
    """
    amount = money(amount)
    if amount <= 0:
        raise ValueError("مبلغ المصروف يجب أن يكون أكبر من صفر.")
    if trip is None or trip.company_id != company.pk:
        raise ValueError("الرحلة لا تتبع هذه الشركة.")
    if kind not in TripExpense.Kind.values:
        raise ValueError("نوع المصروف غير صحيح.")
    if payment_source not in TripExpense.PaymentSource.values:
        raise ValueError("طريقة الدفع غير صحيحة.")
    expense_date = expense_date or clock_today()
    if isinstance(expense_date, str):
        expense_date = datetime.date.fromisoformat(expense_date)
    if odometer_km in ("", None):
        odometer_km = None
    else:
        odometer_km = Decimal(str(odometer_km)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if odometer_km < 0:
            raise ValueError("قراءة العداد لا تكون سالبة.")
    # فرع المصروف هو فرع الرحلة: مصروف على فرع بغير رحلة فرعه يفصل
    # المستند عن تكلفته في تقارير الفرع.
    branch_id = getattr(branch, "pk", branch)
    if trip.branch_id and branch_id and branch_id != trip.branch_id:
        raise ValueError("فرع المصروف لا يطابق فرع الرحلة — سجّل المصروف على فرع الرحلة.")
    branch = trip.branch
    account = account or trip_expense_default_account(company)
    if account is None:
        raise ValueError(
            "حساب «مصروفات الرحلات» غير مربوط لهذه الشركة — اربطه من دليل الحسابات ← "
            "ربط الحسابات المحاسبية، أو اختر حساب المصروف من الدليل."
        )
    _check_expense_account(company, account)
    if payment_source == TripExpense.PaymentSource.TREASURY:
        if treasury_account is None:
            raise ValueError("اختر حساب الخزينة الذي دُفع منه المصروف.")
        assert_treasury_in_branch(treasury_account, branch)
    else:
        treasury_account = None

    # مصروف مستحق دفعه السائق/صاحب العربية يُربط بصاحبه، وصاحب عربية المركبة
    # هو الافتراضي. المركبة قد تكون بلا صاحب بالتصميم، فالغياب لا يوقف
    # التسجيل (وإلا انقفل مسار «مستحق» على كل مركبة بلا صاحب) — يُسجّل
    # بلا صاحب مع تحذير ظاهر في الاستجابة وسطر تدقيق.
    unowned_accrued = False
    if payment_source == TripExpense.PaymentSource.ACCRUED and owner is None:
        owner = trip.vehicle.owner
        unowned_accrued = owner is None
    expense = TripExpense.objects.create(
        company=company,
        branch=branch,
        trip=trip,
        vehicle=trip.vehicle,
        kind=kind,
        description=description or "",
        amount=amount,
        expense_date=expense_date,
        odometer_km=odometer_km,
        account=account,
        payment_source=payment_source,
        owner=owner,
        treasury_account=treasury_account,
        notes=notes or "",
        created_by=actor,
    )
    label = expense.get_kind_display()
    description_text = (
        f"مصروف رحلة — {label}"
        f"{(' — ' + description) if description else ''} — عربية {trip.vehicle.plate_number}"
        f" — {trip.origin} → {trip.destination}"
    )
    if payment_source == TripExpense.PaymentSource.TREASURY:
        expense.treasury_transaction = post_treasury_transaction(
            company=company,
            treasury_account=treasury_account,
            kind="PAYMENT",
            amount=amount,
            transaction_date=expense_date,
            description=description_text,
            counterpart_account=account,
            created_by=actor,
            branch=branch,
            journal_source_type=TRIP_EXPENSE_SOURCE,
            journal_source_id=str(expense.pk),
        )
        expense.journal_entry = expense.treasury_transaction.journal_entry
        expense.save(update_fields=["treasury_transaction", "journal_entry", "updated_at"])
    else:
        expense.journal_entry = post_journal(
            company=company,
            entry_date=expense_date,
            description=description_text,
            lines=[
                {"account": account, "debit": amount},
                {"account": linked_account(company, "accrued_expense_account"), "credit": amount},
            ],
            source_type=TRIP_EXPENSE_SOURCE,
            source_id=str(expense.pk),
            created_by=actor,
            branch=branch,
        )
        expense.save(update_fields=["journal_entry", "updated_at"])
    _refresh_vehicle_reading(trip.vehicle, odometer_km=odometer_km, kind=kind)
    _log(
        actor,
        company,
        "create",
        "trip_expense",
        expense,
        str(amount),
        {
            "trip": trip.pk,
            "kind": kind,
            "payment_source": payment_source,
            "owner": expense.owner_id,
            "unowned_accrued": unowned_accrued,
        },
    )
    return expense


@transaction.atomic
def reverse_trip_expense(expense_id, *, company, actor=None, entry_date=None):
    """عكس مصروف رحلة: قيد عكسي يردّ أثر المصروف (والخزينة إن كان مدفوعًا منها)."""
    expense = (
        TripExpense.objects.select_for_update(of=("self",))
        .select_related("journal_entry", "trip", "vehicle")
        .get(pk=expense_id, company=company)
    )
    if expense.status == TripExpense.Status.REVERSED:
        raise ValueError("مصروف الرحلة معكوس بالفعل — لا يمكن عكسه مرة أخرى.")
    if expense.journal_entry_id is None:
        raise ValueError("مصروف الرحلة بلا قيد مرحّل — لا يوجد قيد لعكسه.")
    reverse_journal(
        expense.journal_entry,
        created_by=actor,
        entry_date=_reversal_entry_date(expense.journal_entry, entry_date, label="عكس مصروف الرحلة"),
    )
    expense.status = TripExpense.Status.REVERSED
    expense.save(update_fields=["status", "updated_at"])
    _log(actor, company, "reverse", "trip_expense", expense, str(expense.amount), {"trip": expense.trip_id})
    return expense


def _ratio(numerator, denominator):
    if not denominator:
        return None
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _entry_amount(entry, prefixes):
    """صافي حركة قيد على حسابات ببادئة معينة: (مدين − دائن) للحسابات المطابقة.

    يستخدم لحساب الإيراد من قيد فاتورة (4xxx دائن) والتكلفة من قيد إثبات
    التكلفة (5xxx/6xxx مدين) — الرقم الذي في الدفتر فعلًا، لا المبلغ المحسوب
    من أسعار المستند.
    """
    if entry is None:
        return ZERO
    total = ZERO
    for line in entry.lines.select_related("account").all():
        if line.account.code.startswith(prefixes):
            total += line.debit - line.credit
    return money(total)


def claim_discounts_by_invoice(company, invoice_ids, *, as_of_date=None, branch=None) -> dict:
    """مبالغ خصم مطالبات الشركة المرحّلة على فواتير — سداد غير نقدي.

    تسوية المطالبة بطريقة DISCOUNT ترحّل مدين ٢١٢٠ / دائن ١١٠٠: تخفّض ذمة
    الفاتورة بلا نقد. خريطة سداد retail لا تعرف هذا القيد، فيبقى متبقي
    الفاتورة في الشاشات أعلى من رصيد ١١٠٠. هذه القراءة تُغذّي الخريطة
    (خطاف قراءة في retail) بلا موديل جديد ولا إيصال نقدي وهمي.

    - ``amount`` فقط: الشطب يخصم ٢١٢٠ ويدائن ٤٢٠٠ ولا يمس ١١٠٠.
    - فعّالية تاريخية: عكس التسوية من مستندها مؤرخ بتاريخ التسوية
      نفسه فيلغيها من يومها كالدفتر، أما عكس قيدها مباشرة بتاريخ
      لاحق فكانت التسوية تختفي من كل التواريخ (POSTED فقط) فينتفخ
      مستحق فاتورة في أعمار تسبق العكس عن رصيد ١١٠٠ وقتها.
    """
    from accounting.services import EFFECTIVE_STATUSES, entry_active_as_of, journal_reversal_flips
    from core.clock import today as _clock_today

    ids = [int(pk) for pk in (invoice_ids or [])]
    if not ids:
        return {}
    qs = OwnerClaimSettlement.objects.filter(
        company=company,
        method=OwnerClaimSettlement.Method.DISCOUNT,
        status__in=(OwnerClaimSettlement.Status.POSTED, OwnerClaimSettlement.Status.REVERSED),
        sales_invoice_id__in=ids,
        journal_entry__isnull=False,
        journal_entry__status__in=EFFECTIVE_STATUSES,
    ).select_related("journal_entry")
    if as_of_date is not None:
        qs = qs.filter(settlement_date__lte=as_of_date)
    if branch is not None:
        qs = qs.filter(sales_invoice__branch=branch)
    rows = list(qs)
    flips = journal_reversal_flips([row.journal_entry_id for row in rows])
    when = as_of_date or _clock_today()
    out = {}
    for row in rows:
        if not entry_active_as_of(
            row.journal_entry_id,
            flips,
            when,
            entry_status=row.journal_entry.status if row.journal_entry_id else None,
        ):
            continue
        out[row.sales_invoice_id] = money(out.get(row.sales_invoice_id, ZERO) + row.amount)
    return out


def _waybill_extras_entries(company, waybill_ids) -> dict:
    """{waybill_pk: قيد دفع الإضافات} لعدة بوالص باستعلام واحد.

    نفس اختيار ``_waybill_ledger_cost`` (آخر قيد مرحّل لكل بوليصة) لكن مرة
    واحدة بدل استعلام لكل بوليصة — تقرير بمئات البوالص كان يستعلم لكل صف.
    """
    ids = [str(pk) for pk in waybill_ids if pk]
    if not ids:
        return {}
    rows = JournalEntry.objects.filter(
        company=company,
        source_type="waybill_extras_payment",
        source_id__in=ids,
        status="POSTED",
    ).order_by("id")
    result = {}
    for entry in rows:
        try:
            result[int(entry.source_id)] = entry
        except (TypeError, ValueError):
            continue
    return result


def _entry_sums_by_prefix(entry_ids, prefixes) -> dict:
    """{entry_id: صافي (مدين − دائن) على الحسابات ذات البادئة} لعدة قيود مرة واحدة.

    نفس حساب ``_entry_amount`` بالحرف، لكن باستعلام واحد بدل استعلام بنود
    لكل قيد.
    """
    from accounting.models import JournalLine

    ids = [entry_id for entry_id in entry_ids if entry_id]
    if not ids:
        return {}
    query = Q()
    for prefix in prefixes:
        query |= Q(account__code__startswith=prefix)
    rows = (
        JournalLine.objects.filter(query, entry_id__in=ids)
        .values("entry_id")
        .annotate(total=Sum(F("debit") - F("credit")))
    )
    return {row["entry_id"]: money(row["total"] or ZERO) for row in rows}


def _waybill_ledger_cost(waybill, amounts, *, cost_sums=None, extras_entry=None) -> Decimal:
    """تكلفة البوليصة من قيودها: التسليم + الإضافات التي دفعناها − استرداد التسوية.

    البوالص القديمة (قبل نقل الاعتراف) تكلفتها في قيد إثبات التكلفة،
    والجديدة في قيد التسليم نفسه — قراءة قيد إثبات التكلفة وحده كانت
    تعطي تكلفة صفر لكل بوليصة جديدة، فيظهر ربحها = إيرادها كاملًا.
    """
    cost = ZERO
    for journal in (waybill.owner_journal, waybill.cost_recognition_journal):
        if journal is not None and journal_entry_is_effective(journal):
            cost += cost_sums.get(journal.pk, ZERO) if cost_sums is not None else _entry_amount(journal, ("5", "6"))
    if extras_entry is not None and journal_entry_is_effective(extras_entry):
        cost += (
            cost_sums.get(extras_entry.pk, ZERO) if cost_sums is not None else _entry_amount(extras_entry, ("5", "6"))
        )
    if waybill.settlement_id:
        # التسوية تدائن التكلفة بالاسترداد: البوالص القديمة قُيّدت بالإجمالي
        # فتُسترد كل إضافات المالك، والجديدة قُيّدت بالصافي فتُسترد فقط
        # الإضافات التي دفعناها نحن.
        old_style = _deferred_waybill_cost(waybill) > 0
        recovery = amounts["extras"]["OWNER"] if old_style else amounts["owner_paid_extras"]
        cost = money(cost - money(recovery))
    return money(cost)


def _waybill_delivery_revenue(waybill) -> Decimal:
    """إيراد البوليصة المقيد في الدفتر عند التسليم (دائن 4xxx).

    هذا هو الأساس التاريخي لتوزيع إيراد الفاتورة: القيد المُترحّل عند
    التسليم لا يتغير بعد ترحيله، بخلاف سعر المستند الحالي الذي يعيد كتابة
    تقرير شهر قديم كلما عُدّل. القيد المعكوس يبقى مرجعًا تاريخيًا لمبلغ
    التسليم وقت وقوعه.
    """
    entry = waybill.unbilled_revenue_journal
    if entry is None:
        return ZERO
    return money(-_entry_amount(entry, ("4",)))


def _delivery_revenue_by_entry(entry_ids):
    """{entry_id: إيراد 4xxx} لعدة قيود باستعلام واحد.

    نفس حساب ``_entry_amount(entry, ("4",))`` (مدين − دائن على الحسابات
    التي يبدأ كودها بـ4، معكوسًا)، لكن مرة واحدة لكل القيود بدل استعلام
    بنود لكل قيد. تقارير تمر على مئات البوالص كانت تستعلم بنود قيد
    التسليم لكل بوليصة على حدة (N+1).
    """
    from accounting.models import JournalLine

    ids = [entry_id for entry_id in entry_ids if entry_id]
    if not ids:
        return {}
    rows = (
        JournalLine.objects.filter(entry_id__in=ids, account__code__startswith="4")
        .values("entry_id")
        .annotate(total=Sum(F("debit") - F("credit")))
    )
    return {row["entry_id"]: money(-(row["total"] or ZERO)) for row in rows}


def _waybill_weight(waybill, *, as_of=None, ledger_revenue=None):
    """(وزن توزيع إيراد الفاتورة، مصدره) للبوليصة.

    بند ٢٣٠: الوزن من الدفتر (قيد التسليم) لا من سعر المستند الحالي. بوليصة
    قديمة بلا قيد تسليم (بيانات قبل نقل الاعتراف) ترجع لسعر المستند، والمصدر
    يُعاد مع الوزن حتى يُعلَن في مخرج التقرير بدل أن يُخلط برقم الدفتر.
    """
    ledger = _waybill_delivery_revenue(waybill) if ledger_revenue is None else ledger_revenue
    if ledger > 0 and (as_of is None or waybill.delivery_date is None or waybill.delivery_date <= as_of):
        return ledger, "ledger"
    return max(money(compute_waybill_amounts(waybill)["client_total"]), ZERO), "document"


def _waybill_has_delivery_effect(waybill) -> bool:
    """هل للبوليصة أثر دفتري من التسليم؟ (قيد مستحق أو إيراد غير مفوتر)"""
    for journal in (waybill.owner_journal, waybill.unbilled_revenue_journal, waybill.cost_recognition_journal):
        if journal is not None and journal_entry_is_effective(journal):
            return True
    return False


def _assert_report_period(date_from, date_to):
    if date_from and date_to and date_from > date_to:
        from django.core.exceptions import ValidationError

        raise ValidationError(f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}.")


def waybill_profit_report(company, *, branch=None, date_from=None, date_to=None):
    """تقرير ربح البوليصة: رقم الدفتر هو المعتمد، وربح المستند للمقارنة.

    ربح المستند (سعر الشركة − مستحق صاحب العربية من أسعار البوليصة) رقم
    تقديري يُحسب قبل الترحيل، وقد يختلف عن الدفتر بسبب بنود إضافية/خصومات
    أو مرتجعات أو احتجاز لم يُثبت. عرضه بجانب رقم الدفتر بلا تمييز يجعل
    التقرير يعطي رقمين متضاربين لنفس البوليصة.

    لذلك: الإيراد والتكلفة والربح المعتمدة تُقرأ من قيود الدفتر (قيد فاتورة
    الشركة وقيد إثبات التكلفة) بعد توزيع إيراد الفاتورة على بوالصها بقيمة
    كل بوليصة؛ وربح البوليصة من المستند يظهر في عمود مستقل معنون
    «للمقارنة» مع الفرق بينهما، ولا يُجمع في إجمالي الربح المعتمد.
    """
    _assert_report_period(date_from, date_to)
    waybills_qs = (
        Waybill.objects.filter(company=company)
        .select_related(
            "shipper",
            "owner",
            "sales_invoice",
            "sales_invoice__journal_entry",
            "cost_recognition_journal",
            "owner_journal",
            "unbilled_revenue_journal",
        )
        .prefetch_related("extra_charges")
    )
    # بند ٢٣٠: مرجع التقرير نهاية فترته لا اليوم.
    as_of = date_to
    if branch is not None:
        waybills_qs = waybills_qs.filter(branch=branch)
    if date_from:
        waybills_qs = waybills_qs.filter(pickup_date__gte=date_from)
    if date_to:
        waybills_qs = waybills_qs.filter(pickup_date__lte=date_to)
    waybills = list(waybills_qs.order_by("pickup_date", "id"))

    # توزيع إيراد كل فاتورة على بوالصها بقيمة كل بوليصة من إجمالي بوالص
    # الفاتورة كلها — نفس أساس توزيع البنود المرنة في تقرير النقل.
    # البوالص تُقرأ من الفاتورة كلها لا من الصفحة المفلترة: تقرير ببوليصة
    # واحدة من فاتورة بوليصتين كان يعطيها إيراد الفاتورة كاملًا.
    invoice_ids = {waybill.sales_invoice_id for waybill in waybills if waybill.sales_invoice_id}
    invoice_waybills = {}
    if invoice_ids:
        for row in (
            Waybill.objects.filter(company=company, sales_invoice_id__in=invoice_ids)
            .select_related("sales_invoice__journal_entry")
            .prefetch_related("sales_invoice__returns__journal_entry", "extra_charges")
        ):
            invoice_waybills.setdefault(row.sales_invoice_id, []).append(row)

    # قراءات الدفتر المجمّعة مرة واحدة لكل البوالص (كانت استعلامات لكل صف):
    # بنود قيود التكلفة (5/6) وقيود الإيراد (4)، وقيود دفع الإضافات.
    all_waybills = list(waybills) + [row for group in invoice_waybills.values() for row in group]
    extras_entries = _waybill_extras_entries(company, [wb.pk for wb in all_waybills])
    entry_ids = set()
    for wb in all_waybills:
        entry_ids.update(
            pk
            for pk in (
                wb.owner_journal_id,
                wb.cost_recognition_journal_id,
                wb.unbilled_revenue_journal_id,
            )
            if pk
        )
    entry_ids.update(entry.pk for entry in extras_entries.values())
    # إيراد التسليم = سالب (مدين − دائن) على 4xxx، بنفس إشارة _waybill_delivery_revenue.
    delivery_revenue = {pk: money(-total) for pk, total in _entry_sums_by_prefix(entry_ids, ("4",)).items()}
    cost_sums = _entry_sums_by_prefix(entry_ids, ("5", "6"))
    invoice_revenue = {}
    returns_by_waybill = {}
    for invoice_id, group in invoice_waybills.items():
        invoice = group[0].sales_invoice
        entry = invoice.journal_entry
        if entry is None or not journal_entry_is_effective(entry):
            continue
        # الإيراد في 4xxx دائن، و_entry_amount يعيد (مدين − دائن): يُقلب
        # الإشارة هنا وإلا ظهر الإيراد سالبًا وربح البوليصة سالبًا رغم أن
        # الدفتر سليم.
        total = money(-_entry_amount(entry, ("4",)))
        # المرتجعات المرحّلة تُخصم من الإيراد (قيد المرتجع مدين 4xxx)؛
        # إهمالها كان يجعل ربح البوليصة أعلى من الدفتر بعد أي مرتجع.
        # مرتجع بتاريخه: مرتجع 2026 كان يخصم من تقرير بوليصة 2024
        # بأثر رجعي. بلا date_to (as_of=None) كل المرتجعات كما كانت.
        returns_total = money(
            sum(
                (
                    money(ret.subtotal) - money(ret.discount_total)
                    for ret in invoice.returns.all()
                    if ret.status == SalesReturn.Status.POSTED
                    and journal_entry_is_effective(ret.journal_entry)
                    # مرتجع بعد نهاية الفترة لا يخصم من تقريرها (مرتجع
                    # 2026 كان يخفض تقرير بوليصة 2024 بأثر رجعي)؛
                    # ومرتجع بلا تاريخ لا يكسر المقارنة.
                    and (as_of is None or ret.return_date is None or ret.return_date <= as_of)
                ),
                ZERO,
            )
        )
        total = money(total - returns_total)
        # بند ٢٣٠: وزن التوزيع من الدفتر (قيد التسليم) لا من سعر المستند
        # الحالي، فلا يتغيّر نصيب بوليصة من إيراد فاتورة قديمة بعد تعديل سعرها.
        # البوليصة الملغاة لا وزن لها ولا تستهلك نصيبًا (بند ١٩٢).
        live = [wb for wb in group if wb.status != Waybill.Status.CANCELLED]
        weights = [
            _waybill_weight(
                wb,
                as_of=as_of,
                ledger_revenue=delivery_revenue.get(wb.unbilled_revenue_journal_id, ZERO)
                if wb.unbilled_revenue_journal_id
                else ZERO,
            )[0]
            for wb in live
        ]
        weight_total = sum(weights, ZERO)
        for waybill, weight in zip(live, weights):
            share = ZERO if weight_total == 0 else money(total * weight / weight_total)
            invoice_revenue[waybill.pk] = share
            returns_by_waybill[waybill.pk] = ZERO if weight_total == 0 else money(returns_total * weight / weight_total)
        if live and weight_total == 0 and len(live) == 1:
            invoice_revenue[live[0].pk] = total

    rows = []
    for waybill in waybills:
        # بند ٢٣٠: الحالة من أثرها الدفتري لا من الحالة الحالية — بوليصة
        # ملغاة بلا قيد تسليم ليس لها صف أصلًا (لا تختفي بوليصة كانت مسلّمة
        # في الفترة لأنها أُلغيت بعدها؛ الإلغاء بعد التسليم غير متاح أصلًا).
        if waybill.status == Waybill.Status.CANCELLED and not _waybill_has_delivery_effect(waybill):
            continue
        amounts = compute_waybill_amounts(waybill)
        ledger_revenue = invoice_revenue.get(waybill.pk, ZERO)
        # التكلفة من قيود البوليصة كلها (التسليم/الإثبات + إضافات دفعناها
        # − استرداد التسوية)، لا من قيد إثبات التكلفة وحده.
        ledger_cost = _waybill_ledger_cost(
            waybill, amounts, cost_sums=cost_sums, extras_entry=extras_entries.get(waybill.pk)
        )
        ledger_profit = money(ledger_revenue - ledger_cost)
        document_profit = money(amounts["profit_amount"])
        weight_value, weight_source = _waybill_weight(
            waybill,
            as_of=as_of,
            ledger_revenue=delivery_revenue.get(waybill.unbilled_revenue_journal_id, ZERO)
            if waybill.unbilled_revenue_journal_id
            else ZERO,
        )
        rows.append(
            {
                "id": waybill.pk,
                "number": waybill.number,
                "pickup_date": str(waybill.pickup_date) if waybill.pickup_date else "",
                "shipper_name": waybill.shipper.name if waybill.shipper_id else "",
                "owner_name": waybill.owner.name if waybill.owner_id else "",
                "route": f"{waybill.origin} → {waybill.destination}",
                "status": waybill.status,
                # المعتمد: من الدفتر
                "ledger_revenue": str(ledger_revenue),
                # نصيب البوليصة من مرتجعات فواتيرها: الإيراد ينقص وحده،
                # والتكلفة والمستحق يبقيان (قرار ١٨/١٢).
                "returns_total": str(returns_by_waybill.get(waybill.pk, ZERO)),
                "ledger_cost": str(ledger_cost),
                "ledger_profit": str(ledger_profit),
                # للمقارنة فقط: من مستند البوليصة
                "document_profit": str(document_profit),
                "document_profit_label": "للمقارنة",
                "difference": str(money(document_profit - ledger_profit)),
                # بند ٢٣٠: مصدر وزن التوزيع يُعلَن لكل صف. "document" يعني
                # بوليصة قديمة بلا قيد تسليم فوزنها تقديري، لا رقم دفتر.
                "revenue_weight_source": weight_source,
                "revenue_weight": str(weight_value),
            }
        )

    def _total(key):
        return money(sum((Decimal(row[key]) for row in rows), ZERO))

    return {
        "basis": "ledger",
        "basis_note": (
            "الرقم المعتمد هو رقم الدفتر (قيد الفاتورة وقيد إثبات التكلفة). "
            "ربح البوليصة من المستند يظهر للمقارنة فقط ولا يدخل في الإجمالي المعتمد. "
            "توزيع إيراد الفاتورة على بوالصها بوزن قيد التسليم لا بسعر المستند الحالي (بند ٢٣٠)، "
            "والحالة تُقرأ حتى نهاية الفترة المطلوبة لا حتى اليوم."
        ),
        "weight_basis": {
            "ledger": sum(1 for row in rows if row["revenue_weight_source"] == "ledger"),
            "document": sum(1 for row in rows if row["revenue_weight_source"] == "document"),
            "note": (
                "ledger = وزن من قيد التسليم في الدفتر. document = بوليصة قديمة بلا قيد تسليم، "
                "وزنها من سعر المستند وهو تقديري ولا يدخل في رقم معتمد."
            ),
        },
        "policy_note": (
            "سياسة ١٨ ديسمبر: مرتجع العميل يخفّض الإيراد وحده؛ تكلفة النقل ومستحق صاحب "
            "العربية المعترف بهما عند التسليم يبقيان كما هما ما لم يوجد مستند مطالبة "
            "موثق. الربح السالب بعد المرتجع خسارة فعلية لا خطأ، ولا تُعاد توزيع التكلفة "
            "أو الالتزام تلقائيًا."
        ),
        "rows": rows,
        "totals": {
            "ledger_revenue": str(_total("ledger_revenue")),
            "ledger_cost": str(_total("ledger_cost")),
            "ledger_profit": str(_total("ledger_profit")),
            "document_profit": str(_total("document_profit")),
            "difference": str(_total("difference")),
        },
    }


def trip_profitability_report(company, *, branch=None, date_from=None, date_to=None):
    """ربحية الرحلات: أساس واحد — الفترة — للرحلات والعربيات من نفس القيود.

    - الإيراد: إيراد الرحلة المسجّل على مستندها، لرحلات تاريخها داخل الفترة.
    - المصروفات: مصروفات الرحلات المرحّلة بتاريخ مصروفها داخل الفترة، لا
      بتاريخ الرحلة.
    - جدول الرحلات وجدول العربيات يقرآن نفس القيود، فمجموع أحدهما يساوي
      الآخر ويساوي الإجماليات لنفس الفترة. رحلة خارج الفترة لها مصروف
      داخلها تظهر بصف: إيرادها صفر (إيراده في فترته) وتكلفة مصروفها في
      هذه الفترة، فلا يختفي مصروف من التقرير ولا يختلف مجموع عن مجموع.
    """
    _assert_report_period(date_from, date_to)
    trips_qs = Trip.objects.filter(company=company).select_related("vehicle", "driver", "customer", "branch")
    if branch is not None:
        trips_qs = trips_qs.filter(branch=branch)
    if date_from:
        trips_qs = trips_qs.filter(trip_date__gte=date_from)
    if date_to:
        trips_qs = trips_qs.filter(trip_date__lte=date_to)
    trips = list(trips_qs.order_by("trip_date", "id"))
    period_trip_ids = {trip.pk for trip in trips}

    period_expenses = TripExpense.objects.filter(company=company, status=TripExpense.Status.POSTED)
    if branch is not None:
        period_expenses = period_expenses.filter(branch=branch)
    if date_from:
        period_expenses = period_expenses.filter(expense_date__gte=date_from)
    if date_to:
        period_expenses = period_expenses.filter(expense_date__lte=date_to)
    period_expenses = list(period_expenses.select_related("trip", "vehicle"))

    expenses_by_trip = {}
    for expense in period_expenses:
        expenses_by_trip.setdefault(expense.trip_id, []).append(expense)

    # رحلات خارج الفترة لها مصروف داخل الفترة: تظهر بصف حتى لا يسقط
    # مصروفها من جدول الرحلات فيختلف مجموعه عن جدول العربيات.
    outside_trip_ids = {expense.trip_id for expense in period_expenses} - period_trip_ids
    outside_trips = (
        Trip.objects.filter(pk__in=outside_trip_ids).select_related("vehicle", "driver", "customer")
        if outside_trip_ids
        else Trip.objects.none()
    )
    report_trips = trips + sorted(outside_trips, key=lambda trip: (trip.trip_date or datetime.date.min, trip.pk))

    def kind_totals(expenses):
        totals = {kind: ZERO for kind in TripExpense.Kind.values}
        for expense in expenses:
            totals[expense.kind] = money(totals[expense.kind] + money(expense.amount))
        return {kind: str(value) for kind, value in totals.items()}

    by_trip = []
    for trip in report_trips:
        in_period = trip.pk in period_trip_ids
        expenses = expenses_by_trip.get(trip.pk, [])
        expenses_total = money(sum((money(e.amount) for e in expenses), ZERO))
        # إيراد الرحلة يخص فترة تاريخها وحدها؛ صف رحلة خارج الفترة يحمل
        # مصروفها الواقع في الفترة وإيراده صفر، فلا يُحتسب الإيراد مرتين.
        # بند ١٩٣: إيراد الرحلة يُحتسب لرحلة وقعت فعلًا. رحلة ملغاة أو
        # مخططة (أو جارية لم تنته) إيرادها رقم إداري على مستندها بلا إيراد
        # دفتري مقابل، فإدخالها في التقرير ينتج ربحًا بلا إيراد.
        revenue = money(trip.revenue) if in_period and trip.status == Trip.Status.COMPLETED else money(ZERO)
        profit = money(revenue - expenses_total)
        distance = Decimal(trip.distance_km or 0)
        by_trip.append(
            {
                "id": trip.pk,
                "trip_date": str(trip.trip_date) if trip.trip_date else "",
                "in_period": in_period,
                "trip_revenue_document": str(money(trip.revenue)),
                "vehicle_id": trip.vehicle_id,
                "vehicle_plate": trip.vehicle.plate_number,
                "driver_name": trip.driver.name if trip.driver_id else (trip.driver_name or ""),
                "customer_name": trip.customer.name if trip.customer_id else "",
                "route": f"{trip.origin} → {trip.destination}",
                "status": trip.status,
                "status_display": trip.get_status_display(),
                "revenue": str(revenue),
                "expenses_total": str(expenses_total),
                "expenses_by_kind": kind_totals(expenses),
                "profit": str(profit),
                "margin_percent": str(_ratio(profit * Decimal("100"), revenue)) if revenue > 0 else None,
                "distance_km": str(distance),
                "cost_per_km": str(_ratio(expenses_total, distance)) if distance > 0 else None,
                "revenue_per_km": str(_ratio(revenue, distance)) if distance > 0 else None,
                "expenses_count": len(expenses),
            }
        )

    # تجميع العربية: إيراد رحلات الفترة ومصروفات الفترة معًا، من نفس
    # القيود التي يقرأها جدول الرحلات، فمجموع الصفين واحد.
    vehicles = {}
    for trip in trips:
        row = vehicles.setdefault(
            trip.vehicle_id,
            {
                "vehicle_id": trip.vehicle_id,
                "plate_number": trip.vehicle.plate_number,
                "model": trip.vehicle.model,
                "trips": 0,
                "revenue": ZERO,
                "expenses_total": ZERO,
                "distance_km": ZERO,
                "expenses_by_kind": {kind: ZERO for kind in TripExpense.Kind.values},
            },
        )
        row["trips"] += 1
        # نفس قاعدة صف الرحلة: إيراد مكتمل فقط (بند ١٩٣)، وإلا اختلف مجموع
        # جدول العربيات عن مجموع جدول الرحلات.
        if trip.status == Trip.Status.COMPLETED:
            row["revenue"] += money(trip.revenue)
        row["distance_km"] += Decimal(trip.distance_km or 0)
    for expense in period_expenses:
        row = vehicles.setdefault(
            expense.vehicle_id,
            {
                "vehicle_id": expense.vehicle_id,
                "plate_number": expense.vehicle.plate_number,
                "model": expense.vehicle.model,
                "trips": 0,
                "revenue": ZERO,
                "expenses_total": ZERO,
                "distance_km": ZERO,
                "expenses_by_kind": {kind: ZERO for kind in TripExpense.Kind.values},
            },
        )
        row["expenses_total"] += money(expense.amount)
        row["expenses_by_kind"][expense.kind] += money(expense.amount)
    by_vehicle = []
    for row in sorted(vehicles.values(), key=lambda r: r["plate_number"]):
        revenue = money(row["revenue"])
        expenses_total = money(row["expenses_total"])
        profit = money(revenue - expenses_total)
        distance = Decimal(row["distance_km"] or 0)
        by_vehicle.append(
            {
                "vehicle_id": row["vehicle_id"],
                "plate_number": row["plate_number"],
                "model": row["model"],
                "trips": row["trips"],
                "revenue": str(revenue),
                "expenses_total": str(expenses_total),
                "profit": str(profit),
                "margin_percent": str(_ratio(profit * Decimal("100"), revenue)) if revenue > 0 else None,
                "distance_km": str(distance),
                "cost_per_km": str(_ratio(expenses_total, distance)) if distance > 0 else None,
                "revenue_per_km": str(_ratio(revenue, distance)) if distance > 0 else None,
                "fuel_cost_per_km": (
                    str(_ratio(row["expenses_by_kind"][TripExpense.Kind.FUEL], distance)) if distance > 0 else None
                ),
                "expenses_by_kind": {kind: str(value) for kind, value in row["expenses_by_kind"].items()},
            }
        )

    # الإجماليات من جدول العربيات، وهو نفسه مجموع جدول الرحلات: نفس
    # مجموعة الإيرادات ونفس مجموعة المصروفات المرحّلة في الفترة.
    total_revenue = money(sum((Decimal(row["revenue"]) for row in by_vehicle), ZERO))
    total_expenses = money(sum((Decimal(row["expenses_total"]) for row in by_vehicle), ZERO))
    total_distance = sum((Decimal(row["distance_km"]) for row in by_vehicle), ZERO)
    total_profit = money(total_revenue - total_expenses)
    return {
        "date_from": str(date_from) if date_from else "",
        "date_to": str(date_to) if date_to else "",
        "totals": {
            "trips": len(trips),
            "vehicles": len(by_vehicle),
            "revenue": str(total_revenue),
            "expenses_total": str(total_expenses),
            "profit": str(total_profit),
            "margin_percent": str(_ratio(total_profit * Decimal("100"), total_revenue)) if total_revenue > 0 else None,
            "distance_km": str(total_distance),
            "cost_per_km": str(_ratio(total_expenses, total_distance)) if total_distance > 0 else None,
        },
        "by_trip": by_trip,
        "by_vehicle": by_vehicle,
        # قرار ٣/٩ (مراجعة ١٦/١٢): أساس واحد هو الفترة — مصروفات الفترة
        # بتاريخ المصروف وإيراد رحلات الفترة — فيتطابق مجموع الجدولين
        # والإجماليات لنفس الفترة، ويظهر صف رحلة خارج الفترة لمصروفها
        # الواقع فيها بإيراد صفر.
        "basis": "period",
        "basis_note": (
            "جدول «ربحية كل رحلة» وجدول «ربحية العربيات» والإجماليات كلهم على أساس الفترة: "
            "مصروفات الفترة بتاريخ المصروف، وإيراد رحلات الفترة. رحلة سابقة لها مصروف في "
            "هذه الفترة تظهر بصف بإيراد صفر وتكلفة مصروفها، فلا يختفي مصروف ولا يختلف مجموع. "
            "الإيراد لرحلات مكتملة فقط (بند ١٩٣): رحلة مخططة أو ملغاة أو جارية إيرادها رقم "
            "إداري على مستندها بلا إيراد دفتري، فلا تُحسب ربحًا."
        ),
    }


def vehicle_alerts(company, *, branch=None, today=None):
    """تنبيهات مستندات العربيات: رخصة، تأمين، صيانة دورية (قراءة فقط)."""
    today = today or clock_today()
    soon = today + datetime.timedelta(days=VEHICLE_SOON_DAYS)
    qs = Vehicle.objects.filter(company=company).exclude(status=Vehicle.Status.INACTIVE)
    if branch is not None:
        qs = qs.filter(branch=branch)
    rows = []

    def add(vehicle, kind, severity, title, detail, due=None, remaining_km=None):
        rows.append(
            {
                "kind": kind,
                "severity": severity,
                "vehicle_id": vehicle.pk,
                "plate_number": vehicle.plate_number,
                "title": title,
                "detail": detail,
                "due_date": str(due) if due else "",
                "remaining_km": str(remaining_km) if remaining_km is not None else None,
            }
        )

    for vehicle in qs.order_by("plate_number"):
        if vehicle.license_expiry is not None and vehicle.license_expiry <= soon:
            expired = vehicle.license_expiry < today
            add(
                vehicle,
                "vehicle_license_expiry",
                "danger" if expired else "warning",
                f"رخصة عربية {'منتهية' if expired else 'تنتهي قريبًا'}: {vehicle.plate_number}",
                f"تنتهي {vehicle.license_expiry}",
                vehicle.license_expiry,
            )
        if vehicle.insurance_expiry is not None and vehicle.insurance_expiry <= soon:
            expired = vehicle.insurance_expiry < today
            add(
                vehicle,
                "vehicle_insurance_expiry",
                "danger" if expired else "warning",
                f"تأمين عربية {'منتهٍ' if expired else 'ينتهي قريبًا'}: {vehicle.plate_number}",
                f"بوليصة {vehicle.insurance_policy_no or '—'} — تنتهي {vehicle.insurance_expiry}",
                vehicle.insurance_expiry,
            )
        interval = Decimal(vehicle.maintenance_interval_km or 0)
        if interval > 0:
            due_at = Decimal(vehicle.last_maintenance_km or 0) + interval
            remaining = due_at - Decimal(vehicle.odometer_km or 0)
            if remaining <= 0:
                add(
                    vehicle,
                    "vehicle_maintenance_due",
                    "danger",
                    f"صيانة دورية مستحقة: {vehicle.plate_number}",
                    f"العداد {vehicle.odometer_km} كم — استحقت عند {due_at} كم",
                    remaining_km=remaining,
                )
            elif remaining <= MAINTENANCE_SOON_KM:
                add(
                    vehicle,
                    "vehicle_maintenance_soon",
                    "warning",
                    f"صيانة دورية قريبة: {vehicle.plate_number}",
                    f"العداد {vehicle.odometer_km} كم — المتبقي {remaining} كم",
                    remaining_km=remaining,
                )
    return rows


# مفاتيح المال في صف تقرير أعمار أصحاب العربيات — تُشتق منها الإجماليات،
# وتوكيد داخلي يمنع إضافة مفتاح للصف بلا إجمالي (خطأ `KeyError: 'current'`).
OWNERS_AGING_MONEY_KEYS = (
    "balance",
    "overdue",
    "insurance",
    "claims",
    "custody",
    "advances",
)
OWNERS_AGING_BUCKET_KEYS = ("current", "1_30", "31_60", "61_90", "over_90")


def owners_aging_report(company, *, branch=None, date_from=None, date_to=None) -> dict:
    """أعمار أصحاب العربيات: رصيد 2120 وشرائحه لكل صاحب، مع بقية أرصدته.

    الأرقام لا تُحسب هنا من المستندات: الرصيد والشرائح من
    `shipper_collections_report(...)["claim_liability_2120"]` (نفس مصدر شاشة
    تحصيل الشحّانين)، والتأمين والمطالبات والعهد والدفعات من
    `logistics_reports(...)["owner_balances"]` — فالشاشتان تتطابقان على نفس
    الشركة بالضرورة. آخر حركة من أحدث سطر قيد على 2120 لذلك الصاحب.

    قائمة الأصحاب = ملفات أصحاب العربيات ∪ مالكو العربيات ∪ من له مستند في
    2120 أو رصيد في التقارير: صاحب بلا حركة يظهر بصف أصفار لا يختفي.
    """
    _assert_report_period(date_from, date_to)
    from partners.models import Supplier

    as_of = date_to or clock_today()
    collections = shipper_collections_report(company, branch=branch, date_from=date_from, date_to=as_of)
    section = collections["claim_liability_2120"]
    balances = {
        row["owner_id"]: row
        for row in logistics_reports(company, branch=branch, date_from=date_from, date_to=as_of)["owner_balances"]
    }
    aging_by_owner = {row["owner_id"]: row for row in section.get("owners", [])}

    # آخر حركة لكل صاحب: أحدث سطر قيد على 2120 نفسه.
    last_movement: dict[int, dict] = {}
    for line in section.get("lines", []):
        owner_id = line.get("owner_id")
        if owner_id is None:
            continue
        current = last_movement.get(owner_id)
        if current is None or line["date"] > current["date"]:
            last_movement[owner_id] = {
                "date": line["date"],
                "entry_number": line.get("entry_number") or "",
                "document": line.get("document_number") or line.get("document_type") or "",
            }

    owner_ids = set(aging_by_owner) | set(balances) | set(last_movement)
    if branch is None:
        owner_ids.update(OwnerProfile.objects.filter(company=company).values_list("owner_id", flat=True))
    # بفرع محدد: أصحاب فرع آخر كانوا يظهرون صفوف أصفار لأن قائمة
    # الأصحاب كل الشركة. من له رصيد/عربية في الفرع دخل أعلاه أصلًا.
    vehicles = Vehicle.objects.filter(company=company).exclude(owner__isnull=True)
    if branch is not None:
        vehicles = vehicles.filter(branch=branch)
    owner_ids.update(vehicles.values_list("owner_id", flat=True))
    names = dict(Supplier.objects.filter(company=company, pk__in=owner_ids).values_list("pk", "name"))

    zero = str(money(ZERO))
    rows = []
    for owner_id in sorted(owner_ids, key=lambda pk: names.get(pk, "")):
        aging_row = aging_by_owner.get(owner_id) or {}
        buckets = aging_row.get("aging") or {}
        balance_row = balances.get(owner_id) or {}
        buckets_out = {key: str(buckets.get(key, zero)) for key in OWNERS_AGING_BUCKET_KEYS}
        overdue = sum(
            (Decimal(buckets_out[key]) for key in OWNERS_AGING_BUCKET_KEYS if key != "current"),
            ZERO,
        )
        net = Decimal(aging_row.get("net_2120") or zero)
        state = aging_row.get("state") or ("credit" if net > 0 else ("debit" if net < 0 else "settled"))
        rows.append(
            {
                "owner_id": owner_id,
                "owner_name": names.get(owner_id, aging_row.get("owner_name") or ""),
                "balance": str(net),
                "state": state,
                "state_note": aging_row.get("state_note")
                or ("رصيد مدين: مسوّى بأكثر من المطالبات المسجّلة عليه — راجع تسوياته" if state == "debit" else ""),
                "aging": buckets_out,
                "overdue": str(money(overdue)),
                "insurance": balance_row.get("insurance_balance") or zero,
                "claims": balance_row.get("claims_remaining") or zero,
                "custody": balance_row.get("custody_remaining") or zero,
                "advances": balance_row.get("advances_remaining") or zero,
                "last_movement": last_movement.get(owner_id),
            }
        )

    # الإجماليات مشتقة من الصفوف نفسها: أي مفتاح مال جديد يظهر هنا تلقائيًا،
    # والتوكيد يمنع صفًا بمفتاح بلا إجمالي.
    for row in rows:
        missing = [key for key in OWNERS_AGING_MONEY_KEYS if key not in row]
        if missing:
            raise AssertionError(f"صف أعمار أصحاب العربيات بلا مفاتيح مال: {missing}")
    totals = {key: str(money(sum((Decimal(row[key]) for row in rows), ZERO))) for key in OWNERS_AGING_MONEY_KEYS}
    totals["aging"] = {
        key: str(money(sum((Decimal(row["aging"][key]) for row in rows), ZERO))) for key in OWNERS_AGING_BUCKET_KEYS
    }
    totals["owners"] = len(rows)
    totals["debit_owners"] = sum(1 for row in rows if row["state"] == "debit")
    totals["credit_owners"] = sum(1 for row in rows if row["state"] == "credit")

    return {
        "company": company.id,
        "date_from": str(date_from) if date_from else None,
        "date_to": str(as_of),
        "branch": branch.id if branch is not None else None,
        "rows": rows,
        "totals": totals,
        "sources": {
            "balance_2120": "shipper_collections_report.claim_liability_2120",
            "balances": "logistics_reports.owner_balances",
        },
    }
