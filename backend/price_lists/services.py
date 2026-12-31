"""حلّ السعر والخصم من قوائم الأسعار.

ترتيب الحلّ: قائمة صريحة على المستند → قوائم الشريك المخصّصة (الأحدث
سريانًا في تاريخ المستند) → قائمة الشريك القديمة (Customer.price_list /
Supplier.price_list) → القائمة الافتراضية للنوع → سعر المنتج.

القائمة نفسها يجب أن تكون نشطة وصالحة في التاريخ (valid_from/valid_to
عليها)، وداخلها: بنود المنتج الصالحة في التاريخ، والتي حدّها الأدنى
للكمية ≤ الكمية — وأعلاها حدًا أدنى أولًا (سعر الكمية الأكبر يغلب).
لا سعر = None (فيستخدم سعر المنتج).

الخصم ثلاثة مستويات (٢٣ ديسمبر ٢٠٢٦):
- على القائمة: نسبة أو مبلغ على إجمالي المستند (بعد خصومات البنود).
- على البند: نسبة أو مبلغ على قيمة البند.
- شريحة كمية على البند: نسبة أو مبلغ تُطبَّق حين تقع الكمية في نطاقها.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import F, Q

from core.clock import today as clock_today
from modules.services import get_active_modules

from .models import DiscountType, PriceList, PriceListLine, PriceListTier

CENT = Decimal("0.01")
ZERO = Decimal("0")


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def discount_amount_for(discount_type, discount_value, base) -> Decimal:
    """مبلغ الخصم على أساس معطى — النسبة منه أو المبلغ المقطوع، بلا تجاوز الأساس."""
    base = _money(base)
    if not discount_type or base <= 0:
        return ZERO
    value = Decimal(str(discount_value or 0))
    if value <= 0:
        return ZERO
    amount = base * value / Decimal("100") if discount_type == DiscountType.PERCENT else value
    return min(_money(amount), base)


def _valid_on(qs, on_date):
    if on_date is None:
        on_date = clock_today()
    return qs.filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=on_date),
        Q(valid_to__isnull=True) | Q(valid_to__gte=on_date),
    )


def list_valid_on(price_list, on_date=None) -> bool:
    """صلاحية القائمة الأم نفسها: قائمة انتهت في ٣٠ نوفمبر لا تُسعّر
    فاتورة ٨ ديسمبر ولو كان البند بلا انتهاء."""
    if price_list is None or not price_list.is_active:
        return False
    effective_date = on_date if on_date is not None else clock_today()
    if price_list.valid_from is not None and price_list.valid_from > effective_date:
        return False
    if price_list.valid_to is not None and price_list.valid_to < effective_date:
        return False
    return True


def line_from_list(price_list, product, on_date=None, quantity=Decimal("1")):
    """بند المنتج الصالح في القائمة — None إن لم يوجد."""
    if price_list is None or product is None or not list_valid_on(price_list, on_date):
        return None
    # كمية 0 صريحة تُحسب كما هي، لا كأنها 1: `quantity or "1"` كان
    # يحوّل الصفر إلى واحد فيسعّر بند الكمية الكبيرة بدل الصغيرة.
    quantity = Decimal("1") if quantity is None else Decimal(str(quantity))
    # بين بندين صالحين بنفس الحد الأدنى: الأحدث سريانًا (valid_from) يغلب
    # الأقدم، والبند غير المجدول (بلا تاريخ سريان) يغلب غيره عند تساوي
    # التاريخ؛ وأخيرًا الأحدث إنشاءً. كان الترتيب `-min_quantity, id`
    # فيأخذ البند الأقدم سريانًا ويسعّر بسعر انتهى (بند ٢/١١).
    return (
        _valid_on(
            PriceListLine.objects.filter(price_list=price_list, product=product, min_quantity__lte=quantity), on_date
        )
        .select_related("price_list")
        .prefetch_related("tiers")
        .order_by("-min_quantity", F("valid_from").desc(nulls_last=True), "-id")
        .first()
    )


def price_from_list(price_list, product, on_date=None, quantity=Decimal("1")):
    """سعر منتج من قائمة واحدة — None إن لم يوجد بند صالح."""
    line = line_from_list(price_list, product, on_date=on_date, quantity=quantity)
    return line.price if line is not None else None


def tier_for(line, quantity):
    """شريحة الكمية التي تقع فيها الكمية على بند — [من، إلى)."""
    if line is None or quantity is None:
        return None
    quantity = Decimal(str(quantity))
    for tier in line.tiers.all():
        if quantity >= tier.min_quantity and (tier.max_quantity is None or quantity < tier.max_quantity):
            return tier
    return None


def default_price_list(company, kind):
    """القائمة الافتراضية للشركة والنوع (بيع/شراء) — أو None."""
    return PriceList.objects.filter(
        company=company,
        kind=kind,
        is_default=True,
        is_active=True,
    ).first()


def partner_price_lists(company, kind, partner):
    """قوائم الشريك المخصّصة، الأحدث سريانًا أولًا (بلا تاريخ سريان آخرًا)."""
    if partner is None:
        return PriceList.objects.none()
    from partners.models import Customer

    field = "customer" if isinstance(partner, Customer) else "supplier"
    return PriceList.objects.filter(
        company=company,
        kind=kind,
        is_active=True,
        **{field: partner},
    ).order_by(F("valid_from").desc(nulls_last=True), "-id")


@dataclass(frozen=True)
class LinePricing:
    """نتيجة حلّ سطر: القائمة والبند والشريحة، ومعها حساب الخصم على أساس معطى."""

    price_list: PriceList | None = None
    unit_price: Decimal | None = None
    line: PriceListLine | None = None
    tier: PriceListTier | None = None
    conflict: str | None = None
    currency_mismatch: str | None = None

    def discounts_for(self, gross) -> tuple[Decimal, Decimal, Decimal]:
        """(خصم البند، خصم الشريحة، إجمالي خصم السطر) على قيمة سطر معطاة."""
        gross = _money(gross)
        line_discount = ZERO
        tier_discount = ZERO
        if self.line is not None and gross > 0:
            line_discount = discount_amount_for(self.line.discount_type, self.line.discount_value, gross)
            remaining = gross - line_discount
            if self.tier is not None and remaining > 0:
                tier_discount = discount_amount_for(self.tier.discount_type, self.tier.discount_value, remaining)
        total = min(gross, line_discount + tier_discount)
        return line_discount, tier_discount, total


EMPTY_PRICING = LinePricing()


def _document_currency_id(company, currency):
    if currency is not None:
        return getattr(currency, "pk", currency)
    return getattr(company, "currency_id", None)


def _list_currency_id(price_list, company):
    return price_list.currency_id or getattr(company, "currency_id", None)


def resolve_line_pricing(
    *,
    company,
    kind,
    product,
    price_list=None,
    partner=None,
    on_date=None,
    quantity=Decimal("1"),
    currency=None,
):
    """حلّ سطر كاملًا (سعر + خصومات) حسب ترتيب الأولوية.

    currency: عملة المستند — قائمة بعملة أخرى لا تُطبَّق عليه ويُعاد
    سبب صريح في currency_mismatch بدل تحويل صامت.
    conflict: قائمتان للشريك بنفس تاريخ السريان تُسعّران الصنف بسعرين
    مختلفين — لا تخمين، والمستدعي يرفع رسالة واضحة.
    """
    # إيقاف الموديول يوقف استخدام القوائم في المستندات أيضًا، لا الشاشات فقط.
    if not get_active_modules(company).filter(code="price_lists").exists():
        return EMPTY_PRICING

    doc_currency = _document_currency_id(company, currency)
    mismatch = None

    def usable(plist):
        nonlocal mismatch
        if plist is None or plist.company_id != company.pk or plist.kind != kind or not plist.is_active:
            return False
        if doc_currency is not None and _list_currency_id(plist, company) != doc_currency:
            mismatch = (
                f"قائمة الأسعار «{plist.name}» بعملة غير عملة المستند — اختر قائمة بعملة المستند أو غيّر عملة المستند."
            )
            return False
        return True

    candidates = []
    if usable(price_list):
        candidates.append(price_list)
    partner_lists = [pl for pl in partner_price_lists(company, kind, partner) if usable(pl)]
    candidates.extend(partner_lists)
    legacy = getattr(partner, "price_list", None) if partner is not None else None
    if legacy is not None and usable(legacy) and legacy not in candidates:
        candidates.append(legacy)
    default_list = default_price_list(company, kind)
    if default_list is not None and usable(default_list) and default_list not in candidates:
        candidates.append(default_list)

    for plist in candidates:
        line = line_from_list(plist, product, on_date=on_date, quantity=quantity)
        if line is None:
            continue
        # تعارض حقيقي: قائمتان للشريك بنفس تاريخ السريان تسعّران الصنف
        # بسعرين مختلفين — الاختيار بينهما تخمين، والرسالة تسمّي القائمتين.
        for other in partner_lists:
            if other.pk == plist.pk or other.valid_from != plist.valid_from:
                continue
            other_line = line_from_list(other, product, on_date=on_date, quantity=quantity)
            if other_line is not None and other_line.price != line.price:
                return LinePricing(
                    price_list=plist,
                    unit_price=None,
                    conflict=(
                        f"قائمتان ساريتان لنفس الشريك من نفس التاريخ: «{plist.name}» بسعر {line.price} "
                        f"و«{other.name}» بسعر {other_line.price} — حدّد القائمة على المستند أو غيّر تاريخ سريان إحداهما."
                    ),
                    currency_mismatch=mismatch,
                )
        return LinePricing(
            price_list=plist,
            unit_price=line.price,
            line=line,
            tier=tier_for(line, quantity),
            currency_mismatch=mismatch,
        )
    return LinePricing(currency_mismatch=mismatch)


def resolve_price(*, company, kind, product, price_list=None, partner=None, on_date=None, quantity=Decimal("1")):
    """سعر الوحدة من قوائم الأسعار حسب ترتيب الحلّ — أو None.

    kind: "SALE" أو "PURCHASE". partner: عميل أو مورّد له price_list.
    """
    pricing = resolve_line_pricing(
        company=company,
        kind=kind,
        product=product,
        price_list=price_list,
        partner=partner,
        on_date=on_date,
        quantity=quantity,
    )
    return pricing.unit_price


def document_discount(price_list, subtotal) -> Decimal:
    """خصم مستوى القائمة على إجمالي المستند بعد خصومات البنود."""
    if price_list is None or not price_list.has_list_discount:
        return ZERO
    return discount_amount_for(price_list.discount_type, price_list.discount_value, subtotal)


def effective_price_list(*, company, kind, partner=None, on_date=None, explicit=None):
    """القائمة التي تحكم المستند ككل (لخصم مستوى القائمة) — أو None.

    الصريحة على المستند → أحدث قائمة للشريك → قائمة الشريك القديمة →
    الافتراضية. تُعاد None إن كان الموديول موقوفًا.
    """
    if not get_active_modules(company).filter(code="price_lists").exists():
        return None
    if explicit is not None and explicit.company_id == company.pk and explicit.kind == kind and explicit.is_active:
        return explicit
    for plist in partner_price_lists(company, kind, partner):
        if list_valid_on(plist, on_date):
            return plist
    legacy = getattr(partner, "price_list", None) if partner is not None else None
    if (
        legacy is not None
        and legacy.company_id == company.pk
        and legacy.kind == kind
        and list_valid_on(legacy, on_date)
    ):
        return legacy
    default_list = default_price_list(company, kind)
    if default_list is not None and list_valid_on(default_list, on_date):
        return default_list
    return None


# المستندات والكيانات التي تحمل قائمة أسعار — حذف القائمة يفكّ ربطها بصمت.
PRICE_LIST_LINKS = (
    ("partners", "Customer", "عميل"),
    ("partners", "Supplier", "مورّد"),
    ("retail", "SalesInvoice", "فاتورة بيع"),
    ("retail", "SalesReturn", "مرتجع بيع"),
    ("retail", "SalesQuotation", "عرض سعر"),
    ("retail", "SalesOrder", "أمر بيع"),
    ("purchasing", "PurchaseOrder", "أمر شراء"),
    ("purchasing", "PurchaseInvoice", "فاتورة شراء"),
)


def price_list_usage(price_list) -> dict:
    """{التسمية: العدد} لكل كيان مربوط بالقائمة — فارغ يعني غير مستخدمة.

    التخصيص اتجاهه من القائمة إلى الشريك (`PriceList.customer/supplier`)،
    والروابط في `PRICE_LIST_LINKS` اتجاهها العكسي؛ فقائمة عميل بلا روابط
    عكسية كانت تُحذف بصمت ويعود العميل للتسعير الافتراضي.
    """
    from django.apps import apps

    usage = {}
    if price_list.customer_id:
        usage["تخصيص لعميل"] = 1
    if price_list.supplier_id:
        usage["تخصيص لمورّد"] = 1
    for app_label, model_name, label in PRICE_LIST_LINKS:
        model = apps.get_model(app_label, model_name)
        count = model.objects.filter(price_list=price_list).count()
        if count:
            usage[label] = count
    return usage
