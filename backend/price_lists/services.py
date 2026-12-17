"""حلّ السعر من قوائم الأسعار.

ترتيب الحلّ: قائمة صريحة على المستند → قائمة الشريك → القائمة
الافتراضية للنوع. القائمة نفسها يجب أن تكون صالحة في التاريخ
(valid_from/valid_to عليها)، وداخلها: بنود المنتج الصالحة في التاريخ،
والتي حدّها الأدنى للكمية ≤ الكمية — وأعلاها حدًا أدنى أولًا
(سعر الكمية الأكبر يغلب). لا سعر = None (فيستخدم سعر المنتج).
"""

from decimal import Decimal

from django.db.models import F, Q

from .models import PriceList, PriceListLine
from django.utils import timezone


def _valid_on(qs, on_date):
    if on_date is None:
        on_date = timezone.localdate()
    return qs.filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=on_date),
        Q(valid_to__isnull=True) | Q(valid_to__gte=on_date),
    )


def price_from_list(price_list, product, on_date=None, quantity=Decimal("1")):
    """سعر منتج من قائمة واحدة — None إن لم يوجد بند صالح."""
    if price_list is None or product is None:
        return None
    # صلاحية القائمة الأم نفسها قبل صلاحية البند: قائمة انتهت في
    # 30 نوفمبر لا تُسعّر فاتورة 8 ديسمبر ولو كان البند بلا انتهاء.
    effective_date = on_date if on_date is not None else timezone.localdate()
    if price_list.valid_from is not None and price_list.valid_from > effective_date:
        return None
    if price_list.valid_to is not None and price_list.valid_to < effective_date:
        return None
    # كمية 0 صريحة تُحسب كما هي، لا كأنها 1: `quantity or "1"` كان
    # يحوّل الصفر إلى واحد فيسعّر بند الكمية الكبيرة بدل الصغيرة.
    quantity = Decimal("1") if quantity is None else Decimal(str(quantity))
    # بين بندين صالحين بنفس الحد الأدنى: الأحدث سريانًا (valid_from) يغلب
    # الأقدم، والبند غير المجدول (بلا تاريخ سريان) يغلب غيره عند تساوي
    # التاريخ؛ وأخيرًا الأحدث إنشاءً. كان الترتيب `-min_quantity, id`
    # فيأخذ البند الأقدم سريانًا ويسعّر بسعر انتهى (بند ٢/١١).
    line = (
        _valid_on(
            PriceListLine.objects.filter(price_list=price_list, product=product, min_quantity__lte=quantity), on_date
        )
        .order_by("-min_quantity", F("valid_from").desc(nulls_last=True), "-id")
        .first()
    )
    return line.price if line is not None else None


def default_price_list(company, kind):
    """القائمة الافتراضية للشركة والنوع (بيع/شراء) — أو None."""
    return PriceList.objects.filter(
        company=company,
        kind=kind,
        is_default=True,
    ).first()


def resolve_price(*, company, kind, product, price_list=None, partner=None, on_date=None, quantity=Decimal("1")):
    """سعر الوحدة من قوائم الأسعار حسب ترتيب الحلّ — أو None.

    kind: "SALE" أو "PURCHASE". partner: عميل أو مورّد له price_list.

    موديول قوائم الأسعار الموقوف لا يسعّر: تعطيل الموديول كان يوقف الشاشات
    وحدها ويُبقي التسعير شغّالًا من الخلف (تقرير 16 ديسمبر، البند ٨٨).
    """
    from modules.services import is_module_active

    if not is_module_active(company, "price_lists"):
        return None
    candidates = []
    if price_list is not None:
        candidates.append(price_list)
    if partner is not None and getattr(partner, "price_list_id", None):
        candidates.append(partner.price_list)
    candidates.append(default_price_list(company, kind))
    for plist in candidates:
        if plist is None or plist.company_id != company.pk:
            continue
        if plist.kind != kind:
            continue
        price = price_from_list(plist, product, on_date=on_date, quantity=quantity)
        if price is not None:
            return price
    return None


# المستندات والكيانات التي تحمل قائمة أسعار — حذف القائمة يفكّ ربطها بصمت.
PRICE_LIST_LINKS = (
    ("partners", "Customer", "عميل"),
    ("partners", "Supplier", "مورّد"),
    ("retail", "SalesInvoice", "فاتورة بيع"),
    ("retail", "SalesQuotation", "عرض سعر"),
    ("retail", "SalesOrder", "أمر بيع"),
    ("purchasing", "PurchaseOrder", "أمر شراء"),
    ("purchasing", "PurchaseInvoice", "فاتورة شراء"),
)


def price_list_usage(price_list) -> dict:
    """{التسمية: العدد} لكل كيان مربوط بالقائمة — فارغ يعني غير مستخدمة."""
    from django.apps import apps

    usage = {}
    for app_label, model_name, label in PRICE_LIST_LINKS:
        model = apps.get_model(app_label, model_name)
        count = model.objects.filter(price_list=price_list).count()
        if count:
            usage[label] = count
    return usage
