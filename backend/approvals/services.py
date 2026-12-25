"""خدمات الاعتمادات المالية: سياسة الخصم + طلبات الاعتماد العامة.

- سياسة الخصم: حد نسبة وحد مبلغ لكل نوع مستند. بلا سياسة للشركة =
  بلا حد (لا حظر) — السياسة اختيارية تُفعَّل من صفحة الاعتمادات.
- بوابة الترحيل: `enforce_discount_cap` تُستدعى من إشارة pre_save في
  هذا التطبيق عند انتقال فاتورة بيع/شراء إلى POSTED أو أمر شراء إلى
  APPROVED؛ ترفع ValueError برسالة عربية واضحة (الحد المتجاوَز
  + أن الاعتماد مطلوب)، فتلتقطها واجهات الترحيل كـ 400.
- طلب الاعتماد: النمط مأخوذ من اعتماد فواتير المبيعات (retail): الحالة
  على الطلب، ولا يجوز لمنشئ الطلب أن يقرره، والرفض بسبب مكتوب.
- سجل التدقيق: إنشاء/إرسال/اعتماد/رفض/تعديل مسودة/حذف مسودة — كلها
  أحداث في سجل التدقيق. تعديل المسودة يسجل القيم القديمة والجديدة،
  والحذف يسجل من حذف وبيانات الطلب كاملة قبل الحذف، فلا يختفي أثر
  تغيير المبلغ أو السبب أو حذف الطلب بالكامل.
"""

import zlib
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP

from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from audit.services import audit_values, log_action, log_model_change

from .models import DiscountApprovalPolicy, FinancialApprovalRequest

CENT = Decimal("0.01")
DOC = FinancialApprovalRequest.DocType

# حقول الطلب التي تُقارَن في سجل التدقيق عند تعديل المسودة أو حذفها:
# ما يمكن تغييره فعلًا بعد الإنشاء (السبب والمبلغ المطلوب) مع رقم
# الطلب ومستنده وحالته — حتى يظل الأثر مفهومًا بعد حذف الطلب نفسه.
APPROVAL_REQUEST_AUDIT_FIELDS = (
    "doc_type",
    "document_id",
    "document_number",
    "requested_amount",
    "reason",
    "status",
)


def approval_request_snapshot(req: FinancialApprovalRequest) -> dict:
    """لقطة الطلب للمقارنة في سجل التدقيق (قديم ← جديد)."""
    return audit_values(req, APPROVAL_REQUEST_AUDIT_FIELDS)


# حدود سياسة الخصم — تغييرها يغيّر متى يلزم اعتماد مالي، فلازم أثر.
DISCOUNT_POLICY_AUDIT_FIELDS = (
    "sales_max_discount_pct",
    "sales_max_discount_amount",
    "purchase_max_discount_pct",
    "purchase_max_discount_amount",
    "order_max_discount_pct",
    "order_max_discount_amount",
    "payment_max_discount_pct",
    "payment_max_discount_amount",
    "sales_manager_discount_pct",
    "sales_manager_discount_amount",
    "line_max_discount_pct",
    "approval_validity_mode",
    "approval_validity_hours",
    "is_active",
)


def discount_policy_snapshot(policy: DiscountApprovalPolicy) -> dict:
    """لقطة سياسة الخصم للمقارنة في سجل التدقيق (الحدود نصًا)."""
    return audit_values(policy, DISCOUNT_POLICY_AUDIT_FIELDS)


def log_discount_policy_change(policy: DiscountApprovalPolicy, *, user=None, before: dict | None = None):
    """تسجيل إنشاء/تعديل سياسة الخصم: الحدود القديمة والجديدة.

    تغيير حد الخصم يحدد متى يلزم اعتماد مالي، فتعديله بلا أثر يفتح
    بابًا لتمرير خصومات بلا اعتماد. `before` لقطة قبل الحفظ، وNone
    تعني إنشاء أول سياسة للشركة.
    """
    return log_model_change(
        instance=policy,
        fields=DISCOUNT_POLICY_AUDIT_FIELDS,
        action="create" if before is None else "update",
        resource_type="discount_approval_policy",
        user=user,
        company=policy.company,
        label=f"سياسة خصم — {policy.company.name}",
        before=before,
    )


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _to_cents_up(value: Decimal) -> Decimal:
    """تقريب لأعلى: النسبة التي تُقارَن بحد الخصم لا تُبخس أبدًا.

    تقريب نصف-لأعلى كان يخفض 10.004% إلى 10.00% فتمرّ تحت حد 10% — كل
    مستند يبخس أقل من 0.005%، والقاعدة أن الحد لا يُتجاوز لا أن يُقارَب.
    """
    return Decimal(value).quantize(CENT, rounding=ROUND_CEILING)


# ------------------------------------------------------------- حساب الخصم
def discount_percentage(discount, gross) -> Decimal:
    """نسبة الخصم % بتقريب واحد موحّد: لأعلى، قرشين.

    البوابة في نقطة البيع كانت تقرّب لأقرب قرشين والفاتورة/المرتجع لأعلى،
    فالسلة الواحدة (15.004%) تُحسب 15.00% عند الكاشير و15.01% عند الاعتماد
    والمرتجع (L-017). التقريب هنا واحد للجميع: لأعلى، فلا تُخفَّض نسبة
    تجاوزت الحد ولو بكسر، ولا تُرفض نسبة مساوية له بالضبط.
    """
    gross = Decimal(gross or 0)
    if gross <= 0:
        return Decimal("0")
    return (Decimal(discount or 0) / gross * Decimal("100")).quantize(CENT, rounding=ROUND_CEILING)


def invoice_max_line_discount_pct(document) -> Decimal:
    """أعلى نسبة خصم على سطر واحد في المستند.

    سياسة الخصم تُقاس على إجمالي المستند، فخصم كبير على سطر صغير كان يمرّ
    تحت الحد لأن باقي السطور تكبر المقام. هذا المقياس يُقارن بحد خصم
    السطر في السياسة مستقلاً عن إجمالي المستند.
    """
    best = Decimal("0")
    for line in document.lines.all():
        price = getattr(line, "unit_price", None)
        if price is None:
            continue
        gross = (line.quantity or Decimal("0")) * (price or Decimal("0"))
        if gross <= 0:
            continue
        pct = discount_percentage(line.discount_amount or Decimal("0"), gross)
        if pct > best:
            best = pct
    return best


# ------------------------------------------------- صلاحية الاعتماد (انتهاء)
def active_discount_policy(company):
    """سياسة الخصم المفعّلة للشركة — أو None (بلا حد)."""
    return DiscountApprovalPolicy.objects.filter(company=company, is_active=True).first()


def approval_validity_window(policy, at=None):
    """نهاية صلاحية اعتماد يُمنح الآن — None = بلا انتهاء.

    SAME_DAY: آخر لحظة في يوم الاعتماد. HOURS: لحظة الاعتماد + ساعات
    السياسة.
    """
    at = at or timezone.now()
    if policy is None:
        return None
    mode = policy.approval_validity_mode
    if mode == DiscountApprovalPolicy.ValidityMode.SAME_DAY:
        local = timezone.localtime(at)
        return local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if mode == DiscountApprovalPolicy.ValidityMode.HOURS and policy.approval_validity_hours:
        return at + timedelta(hours=policy.approval_validity_hours)
    return None


def approval_is_live(request, at=None) -> bool:
    """اعتماد معتمد وصلاحيته لم تنتهِ بعد."""
    return request.status == FinancialApprovalRequest.Status.APPROVED and not request.is_expired(at)


def invoice_discount_components(invoice):
    """(إجمالي البنود قبل الخصم، إجمالي الخصم) بعملة الفاتورة — مصدر واحد.

    الإجمالي قبل الخصم = Σ(كمية × سعر البند) + فرق السعر اليدوي، والخصم =
    Σ خصم البند + خصم المستند + فرق السعر اليدوي. `subtotal` **لا** يصلح
    أساسًا للإجمالي قبل الخصم: هو بعد خصومات البنود، فإضافة خصم المستند
    وحده إليه تُسقط خصم البند (بند 10×100 بخصم 100 وخصم مستند 50 كان
    يُحسب 950 والصحيح 1000). النسبة والإجمالي قبل الخصم يُقرآن من هنا.

    بنود الإضافة/الخصم المرنة خارج الحسابين: ليست قيمة بيع ولا خصمًا على
    السعر (بند إضافة كان يكبر المقام فيُخفّض النسبة — L-017).
    """
    lines = list(invoice.lines.all())
    line_gross_fc = sum(
        ((line.quantity or Decimal("0")) * (line.unit_price or Decimal("0")) for line in lines), Decimal("0")
    )
    line_discount_fc = sum((line.discount_amount or Decimal("0")) for line in lines)
    # خصم تعديل السعر اليدوي (نقطة البيع): الفرق عن سعر الكتالوج، لا يظهر
    # في أي حقل خصم لأن السعر نفسه هو المخفَّض (LM-001).
    manual_fc = invoice.manual_price_discount or Decimal("0")
    # بنود الخصم المرنة للعميل خصم فعلي أيضًا (تُطرح من الإجمالي الفرعي في
    # compute_invoice_totals) — كانت خارج الحساب هنا بينما فحص نقطة البيع
    # يضمّها، فتختلف نسبة المعاينة عن نسبة الفاتورة لنفس السلة.
    adjustment_discount_fc = sum(
        (
            -adjustment.signed_amount
            for adjustment in invoice.adjustments.all()
            if (adjustment.signed_amount or Decimal("0")) < 0
        ),
        Decimal("0"),
    )
    gross_fc = line_gross_fc + manual_fc
    discount_fc = line_discount_fc + (invoice.discount_total_fc or Decimal("0")) + manual_fc + adjustment_discount_fc
    return gross_fc, discount_fc


def invoice_gross_before_discount(invoice) -> Decimal:
    """الإجمالي قبل الخصم بالعملة الأساسية — من نفس مكوّنات النسبة."""
    gross_fc, _discount_fc = invoice_discount_components(invoice)
    rate = invoice.exchange_rate or Decimal("1")
    return (gross_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)


def sales_invoice_discount(invoice):
    """خصم فاتورة بيع: (نسبة %، مبلغ بالعملة الأساسية).

    الخصم = خصم البنود (discount_amount) + خصم المستند (discount_total) +
    فرق السعر اليدوي + بنود الخصم المرن. النسبة من إجمالي البنود قبل أي
    خصم (بلا بنود الإضافة: الإضافة لا تُخفّف النسبة)، والمبلغ بالعملة
    الأساسية (خصم البنود بعملة الفاتورة يُحوَّل بسعر صرفها).
    """
    gross_fc, discount_fc = invoice_discount_components(invoice)
    # خصم قائمة الأسعار سياسة معتمدة على القائمة نفسها (تُحرَّر بصلاحية
    # تعديل القوائم وتُدقَّق)، لا خصمًا يدويًا على الفاتورة — يُطرح من
    # الفحص حتى لا تحتاج كل فاتورة بخصم قائمة فوق الحد اعتمادًا ماليًا.
    list_discount_fc = getattr(invoice, "price_list_discount_fc", None) or Decimal("0")
    policy_discount_fc = max(Decimal("0"), discount_fc - list_discount_fc)
    pct = discount_percentage(policy_discount_fc, gross_fc)
    rate = invoice.exchange_rate or Decimal("1")
    lines = list(invoice.lines.all())
    line_discount_fc = sum((line.discount_amount or Decimal("0")) for line in lines)
    manual_fc = invoice.manual_price_discount or Decimal("0")
    adjustment_discount_fc = sum(
        (
            -adjustment.signed_amount
            for adjustment in invoice.adjustments.all()
            if (adjustment.signed_amount or Decimal("0")) < 0
        ),
        Decimal("0"),
    )
    amount_base = _to_cents(
        (invoice.discount_total or Decimal("0")) + (line_discount_fc + manual_fc + adjustment_discount_fc) * rate
    )
    # مبلغ السياسة بعد طرح نصيب قائمة الأسعار (بالعملة الأساسية).
    list_discount_base = (list_discount_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    amount_base = max(Decimal("0"), amount_base - list_discount_base)
    return pct, amount_base


def sales_return_discount(sales_return):
    """خصم المرتجع وردّه النقدي: (نسبة %، المبلغ الذي تحكمه سياسة الشركة).

    المرتجع عكس البيع، فحدوده من سياسة خصم فاتورة البيع نفسها بلا إعداد
    جديد. والمبلغ الذي تحكمه السياسة هو الأكبر بين مبلغ الخصم والرد النقدي:
    كلاهما مال يخرج من الخزينة أو يقلّل الإيراد بلا بيع جديد يقابله، وكان
    الرد النقدي وحده (مرتجع بلا أي خصم) يمر بلا اعتماد (M-035).
    """
    lines = list(sales_return.lines.all())
    line_discount = sum((line.discount_amount or Decimal("0")) for line in lines)
    header = sales_return.discount_total or Decimal("0")
    gross = (sales_return.subtotal or Decimal("0")) + line_discount
    pct = discount_percentage(line_discount + header, gross)
    amount = _to_cents(line_discount + header)
    refund_cash = _to_cents(sales_return.refund_cash_amount or Decimal("0"))
    return pct, max(amount, refund_cash)


def restaurant_order_discount(order):
    """خصم طلب المطعم: (نسبة %، مبلغ).

    المطعم لا يخزّن حقل خصم: البند يُباع بأقل من سعر القائمة بسبب مكتوب
    (``price_override_reason``)، وهذا خصم فعلي كخصم فاتورة البيع تمامًا.
    المقياس = فرق سعر القائمة عن سعر البيع × الكمية. البند بلا صنف (سطر
    حر قديم) لا سعر قائمة له، فلا خصم يُقاس عليه ولا يُخترع.
    """
    gross = Decimal("0")
    discount = Decimal("0")
    for line in order.lines.select_related("menu_item"):
        if line.menu_item_id is None:
            continue
        quantity = line.quantity or Decimal("0")
        listed = Decimal(line.menu_item.price or 0) * quantity
        charged = Decimal(line.unit_price or 0) * quantity
        gross += listed
        if listed > charged:
            discount += listed - charged
    return discount_percentage(discount, gross), _to_cents(discount)


def restaurant_order_max_line_discount_pct(order) -> Decimal:
    """أعلى نسبة خصم على بند واحد في طلب المطعم.

    نفس منطق ``invoice_max_line_discount_pct``: خصم بند واحد كبير لا
    يمرّ لأن باقي البنود تكبر المقام. حدود الخصم للسطر هي حدود البيع.
    """
    best = Decimal("0")
    for line in order.lines.select_related("menu_item"):
        if line.menu_item_id is None:
            continue
        quantity = line.quantity or Decimal("0")
        listed = Decimal(line.menu_item.price or 0) * quantity
        charged = Decimal(line.unit_price or 0) * quantity
        if listed <= 0 or charged >= listed:
            continue
        pct = discount_percentage(listed - charged, listed)
        if pct > best:
            best = pct
    return best


def _zero_discount(invoice):
    """فواتير الشراء وأوامر الشراء والمدفوعات بلا حقل خصم في النظام
    اليوم — الخصم صفر، فحد السياسة لا يحظرها أبدًا (السياسة تظل
    سارية إن أُضيف حقل خصم لاحقًا)."""
    return Decimal("0"), Decimal("0")


_DISCOUNT_CALCULATORS = {
    DOC.SALES_INVOICE: sales_invoice_discount,
    DOC.SALES_RETURN: sales_return_discount,
    DOC.RESTAURANT_ORDER: restaurant_order_discount,
    DOC.MANUAL_JOURNAL: _zero_discount,
    DOC.PURCHASE_INVOICE: _zero_discount,
    DOC.PURCHASE_ORDER: _zero_discount,
    DOC.SUPPLIER_PAYMENT: _zero_discount,
    DOC.TREASURY_MOVEMENT: _zero_discount,
    DOC.TREASURY_TRANSFER: _zero_discount,
    DOC.ASSET_PURCHASE: _zero_discount,
}


# ---------------------------------------------------------- حلّ المستندات
def resolve_document(company, doc_type: str, document_id: int):
    """المستند + لقطته + المبلغ المطلوب + خصمه — ValueError إن لم يوجد
    أو لم ينتمِ إلى الشركة."""
    from accounting.models import JournalEntry
    from assets.models import Asset
    from purchasing.models import (
        PurchaseInvoice,
        PurchaseOrder,
        SupplierPayment,
    )
    from retail.models import SalesInvoice, SalesReturn
    from treasury.models import TreasuryTransaction, TreasuryTransfer

    if doc_type == DOC.OWNER_CLAIM_SETTLEMENT:
        # المطالبة المستحقة للشركة المشحون لها: الشطب وصرف التسوية يمرّان
        # ببوابة اعتماد إلزامية فوق الحد، فالمبلغ المحلول هو مبلغ المطالبة.
        from logistics.models import InsuranceRelease, OwnerAdvance, OwnerClaim

        doc = OwnerClaim.objects.filter(company=company, pk=document_id).select_related("owner").first()
        if doc is None:
            raise ValueError("المطالبة غير موجودة.")
        snapshot = {
            "number": getattr(doc, "number", "") or f"مطالبة #{doc.pk}",
            "owner": doc.owner.name if doc.owner_id else None,
            "kind": doc.get_kind_display(),
            "amount": str(doc.amount),
            "amount_applied": str(doc.amount_applied),
            "status": doc.status,
            "claim_date": str(doc.claim_date),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.INSURANCE_RELEASE:
        from logistics.models import InsuranceRelease

        doc = InsuranceRelease.objects.filter(company=company, pk=document_id).select_related("owner").first()
        if doc is None:
            raise ValueError("مستند صرف التأمين غير موجود.")
        snapshot = {
            "owner": doc.owner.name if doc.owner_id else None,
            "amount": str(doc.amount),
            "release_date": str(doc.release_date),
            "status": doc.status,
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.OWNER_ADVANCE:
        from logistics.models import OwnerAdvance

        doc = OwnerAdvance.objects.filter(company=company, pk=document_id).select_related("owner").first()
        if doc is None:
            raise ValueError("الدفعة المقدمة غير موجودة.")
        snapshot = {
            "owner": doc.owner.name if doc.owner_id else None,
            "amount": str(doc.amount),
            "advance_date": str(doc.advance_date),
            "status": doc.status,
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.SALES_INVOICE:
        doc = (
            SalesInvoice.objects.filter(company=company, pk=document_id)
            .select_related("customer")
            .prefetch_related("lines")
            .first()
        )
        if doc is None:
            raise ValueError("فاتورة البيع غير موجودة.")
        pct, amount = sales_invoice_discount(doc)
        # النسبة المحفوظة على الطلب = الأشد بين نسبة المستند وأعلى نسبة
        # سطر، وإلا اعتماد يغطي ٥٪ مستند بينما سطر واحد ٤٠٪.
        pct = max(pct, invoice_max_line_discount_pct(doc))
        snapshot = {
            "number": doc.number,
            "customer": doc.customer.name if doc.customer else None,
            "invoice_date": str(doc.invoice_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "discount_total": str(doc.discount_total),
            "discount_pct": str(pct),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
            "payment_method": doc.payment_method,
        }
        return doc, snapshot, doc.total, pct, amount
    if doc_type == DOC.SALES_RETURN:
        doc = (
            SalesReturn.objects.filter(company=company, pk=document_id)
            .select_related("customer")
            .prefetch_related("lines")
            .first()
        )
        if doc is None:
            raise ValueError("مرتجع البيع غير موجود.")
        pct, amount = sales_return_discount(doc)
        pct = max(pct, invoice_max_line_discount_pct(doc))
        snapshot = {
            "number": doc.display_number,
            "customer": doc.customer.name if doc.customer else None,
            "return_date": str(doc.return_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "discount_total": str(doc.discount_total),
            "discount_pct": str(pct),
            "refund_cash_amount": str(doc.refund_cash_amount or 0),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
        }
        return doc, snapshot, doc.total, pct, amount
    if doc_type == DOC.RESTAURANT_ORDER:
        from restaurant.models import RestaurantOrder

        doc = (
            RestaurantOrder.objects.filter(company=company, pk=document_id)
            .select_related("branch")
            .prefetch_related("lines__menu_item")
            .first()
        )
        if doc is None:
            raise ValueError("طلب المطعم غير موجود.")
        pct, amount = restaurant_order_discount(doc)
        # النسبة المحفوظة على الطلب = الأشد بين نسبة المستند وأعلى نسبة
        # بند، وإلا اعتماد يغطي ٥٪ مستند بينما بند واحد ٥٠٪.
        pct = max(pct, restaurant_order_max_line_discount_pct(doc))
        snapshot = {
            "number": f"طلب #{doc.pk}",
            "table_number": doc.table_number,
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "discount_pct": str(pct),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total_amount),
        }
        return doc, snapshot, doc.total_amount, pct, amount
    if doc_type == DOC.MANUAL_JOURNAL:
        doc = JournalEntry.objects.filter(company=company, pk=document_id).prefetch_related("lines__account").first()
        if doc is None:
            raise ValueError("القيد اليدوي غير موجود.")
        debit_total = sum((line.debit or Decimal("0")) for line in doc.lines.all())
        snapshot = {
            "number": doc.display_number,
            "entry_date": str(doc.entry_date),
            "description": doc.description,
            "status": doc.status,
            "debit_total": str(_to_cents(debit_total)),
        }
        return doc, snapshot, _to_cents(debit_total), Decimal("0"), Decimal("0")
    if doc_type == DOC.PURCHASE_INVOICE:
        doc = PurchaseInvoice.objects.filter(company=company, pk=document_id).select_related("supplier").first()
        if doc is None:
            raise ValueError("فاتورة الشراء غير موجودة.")
        snapshot = {
            "number": doc.display_number,
            "supplier": doc.supplier.name,
            "invoice_date": str(doc.invoice_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
        }
        return doc, snapshot, doc.total, Decimal("0"), Decimal("0")
    if doc_type == DOC.PURCHASE_ORDER:
        doc = PurchaseOrder.objects.filter(company=company, pk=document_id).select_related("supplier").first()
        if doc is None:
            raise ValueError("أمر الشراء غير موجود.")
        snapshot = {
            "number": doc.display_number,
            "supplier": doc.supplier.name,
            "order_date": str(doc.order_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
        }
        return doc, snapshot, doc.total, Decimal("0"), Decimal("0")
    if doc_type == DOC.SUPPLIER_PAYMENT:
        doc = SupplierPayment.objects.filter(company=company, pk=document_id).select_related("supplier").first()
        if doc is None:
            raise ValueError("دفعة المورّد غير موجودة.")
        snapshot = {
            "number": doc.display_number,
            "supplier": doc.supplier.name,
            "payment_date": str(doc.payment_date),
            "status": doc.status,
            "amount": str(doc.amount),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.TREASURY_MOVEMENT:
        doc = (
            TreasuryTransaction.objects.filter(company=company, pk=document_id)
            .select_related("treasury_account")
            .first()
        )
        if doc is None:
            raise ValueError("حركة الخزينة غير موجودة.")
        snapshot = {
            "number": f"#{doc.pk}",
            "kind": doc.kind,
            "treasury_account": doc.treasury_account.name,
            "transaction_date": str(doc.transaction_date),
            "description": doc.description,
            "amount": str(doc.amount),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.TREASURY_TRANSFER:
        doc = (
            TreasuryTransfer.objects.filter(company=company, pk=document_id)
            .select_related("from_account", "to_account")
            .first()
        )
        if doc is None:
            raise ValueError("تحويل الخزينة غير موجود.")
        snapshot = {
            "number": f"#{doc.pk}",
            "from_account": doc.from_account.name,
            "to_account": doc.to_account.name,
            "transfer_date": str(doc.transfer_date),
            "description": doc.description,
            "status": doc.status,
            "amount": str(doc.amount),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.ASSET_PURCHASE:
        doc = Asset.objects.filter(company=company, pk=document_id).first()
        if doc is None:
            raise ValueError("الأصل غير موجود.")
        snapshot = {
            "number": doc.code,
            "name": doc.name_ar,
            "acquisition_date": str(doc.acquisition_date),
            "original_cost": str(doc.original_cost),
            "status": doc.status,
        }
        return doc, snapshot, doc.original_cost, Decimal("0"), Decimal("0")
    raise ValueError("نوع المستند غير معروف.")


def document_branch(doc, doc_type: str):
    """فرع المستند صاحب طلب الاعتماد — None إن كان المستند بلا فرع.

    حركة الخزينة تتبع فرع حساب خزينتها، والتحويل فرع الحساب المُحوَّل
    منه؛ وباقي المستندات فرعها المسجّل عليها. المستندات القديمة بلا
    فرع (None) تبقى مرئية في كل الفروع، كاتفاق نطاق الفروع في بقية
    الشاشات.
    """
    if doc_type == DOC.TREASURY_MOVEMENT:
        return getattr(getattr(doc, "treasury_account", None), "branch", None)
    if doc_type == DOC.TREASURY_TRANSFER:
        return getattr(getattr(doc, "from_account", None), "branch", None)
    return getattr(doc, "branch", None)


def _branch_sources():
    """(نوع المستند، النموذج، مسار الفرع من المستند) — استيراد مؤجل
    لنماذج المستندات (تجنّب دورات الاستيراد)."""
    from assets.models import Asset
    from logistics.models import InsuranceRelease, OwnerAdvance, OwnerClaim
    from accounting.models import JournalEntry
    from purchasing.models import PurchaseInvoice, PurchaseOrder, SupplierPayment
    from restaurant.models import RestaurantOrder
    from retail.models import SalesInvoice, SalesReturn
    from treasury.models import TreasuryTransaction, TreasuryTransfer

    return (
        (DOC.SALES_INVOICE, SalesInvoice, "branch"),
        (DOC.SALES_RETURN, SalesReturn, "branch"),
        (DOC.RESTAURANT_ORDER, RestaurantOrder, "branch"),
        (DOC.MANUAL_JOURNAL, JournalEntry, "branch"),
        (DOC.PURCHASE_INVOICE, PurchaseInvoice, "branch"),
        (DOC.PURCHASE_ORDER, PurchaseOrder, "branch"),
        (DOC.SUPPLIER_PAYMENT, SupplierPayment, "branch"),
        (DOC.TREASURY_MOVEMENT, TreasuryTransaction, "treasury_account__branch"),
        (DOC.TREASURY_TRANSFER, TreasuryTransfer, "from_account__branch"),
        (DOC.ASSET_PURCHASE, Asset, "branch"),
        (DOC.OWNER_CLAIM_SETTLEMENT, OwnerClaim, "branch"),
        (DOC.INSURANCE_RELEASE, InsuranceRelease, "branch"),
        (DOC.OWNER_ADVANCE, OwnerAdvance, "branch"),
    )


def assert_branch_scope_for_decision(req, user, doc=None):
    """L-019: مستند بلا فرع لا يقرّره معتمِد مقيّد بفرع.

    المستند بلا فرع مستند على مستوى الشركة كلها (حركة خزينة على حساب بلا
    فرع مثلًا)، وكان معتمِد فرع واحد يعتمده أو يرفضه من داخل فرعه — فيُتخذ
    قرار على مال الشركة كلها بصلاحية فرع. صاحب «كل الفروع» وحده يقرر فيه.

    الحارس هنا في الخدمة لا في العرض وحده: كان في `approvals/views.py`
    فقط، فأي مسار آخر ينادي الخدمة (أمر إداري، سكربت، إجراء جماعي جديد)
    يتجاوزه — نفس قاعدة `assert_document_branch` في بقية الموديولات.

    مستند غير موجود لا حكم له هنا: الدالة ترجع بلا اعتراض (كما كان حارس
    العرض يفعل). مسار الاعتماد يرفضه بعدها بـ«المستند غير موجود» عند حلّ
    المستند أصلًا، والرفض لا يعتمد مالًا ولا يمرّر شيئًا — فلا معنى لحجب
    قرار بسبب مستند لا وجود له، وحجب `reject` هنا كان يمنع إغلاق طلب
    معلّق على مستند محذوف.
    """
    from rest_framework.exceptions import PermissionDenied

    from core.permissions import can_view_all_branches

    if doc is None:
        try:
            doc, _snapshot, _total, _pct, _amount = resolve_document(req.company, req.doc_type, req.document_id)
        except ValueError:
            return
    if document_branch(doc, req.doc_type) is not None:
        return
    if can_view_all_branches(user, req.company):
        return
    raise PermissionDenied(
        "المستند بلا فرع (على مستوى الشركة) — اعتماده يحتاج صلاحية «كل الفروع»؛ اطلب من مدير الشركة قراره."
    )


def approval_branch_q(branch):
    """شرط نطاق الفرع لطلبات الاعتماد: مستند الطلب في الفرع أو بلا فرع.

    الطلب نفسه بلا حقل فرع (يخدم سبعة أنواع مستندات)، فالفرع يُقرأ من
    المستند عبر استعلامات فرعية لكل نوع — بلا حلقة لكل صف.
    """
    from django.db.models import Q

    condition = Q(pk__in=[])
    for doc_type, model, path in _branch_sources():
        ids = model.objects.filter(**{path: branch}).values("pk") | model.objects.filter(
            **{f"{path}__isnull": True}
        ).values("pk")
        condition |= Q(doc_type=doc_type, document_id__in=ids)
    return condition


# ------------------------------------------------------------ سياسة الخصم
def _over(value: Decimal, cap) -> bool:
    return cap is not None and value > cap


def discount_approval_level(company, doc_type: str, discount_pct: Decimal, discount_amount: Decimal, line_pct=None):
    """درجة الاعتماد اللازمة: NONE / WITHIN / APPROVER / MANAGER.

    NONE: لا سياسة مفعّلة. WITHIN: داخل الحدود فلا اعتماد. APPROVER: تجاوز
    حد الاعتماد العادي فيكفي حامل approvals:approve. MANAGER: تجاوز حد
    المدير الأعلى فلا يعتمده إلا حامل approvals:approve_high.
    """
    policy = active_discount_policy(company)
    if policy is None:
        return "NONE"
    pct = Decimal(discount_pct or 0)
    amount = Decimal(discount_amount or 0)
    line = Decimal(line_pct or 0)
    max_pct, max_amount = policy.caps_for(doc_type)
    line_cap = policy.line_cap_pct(doc_type)
    if not (_over(pct, max_pct) or _over(amount, max_amount) or _over(line, line_cap)):
        return "WITHIN"
    manager_pct, manager_amount = policy.manager_caps_for(doc_type)
    if manager_pct is None and manager_amount is None:
        return "APPROVER"
    if _over(pct, manager_pct) or _over(amount, manager_amount) or _over(line, manager_pct):
        return "MANAGER"
    return "APPROVER"


def check_discount_policy(company, doc_type: str, discount_pct: Decimal, discount_amount: Decimal, line_pct=None):
    """هل الخصم يتجاوز حد السياسة؟ يعيد (محظور؟، رسالة السبب أو None).

    بلا سياسة (أو غير مفعّلة) = بلا حد. تجاوز حد النسبة أو المبلغ أو حد
    خصم السطر يحظر — الرسالة تذكر الحد المتجاوَز بالأرقام، وتقول هل يكفي
    اعتماد عادي أم يلزم اعتماد مدير.
    """
    policy = active_discount_policy(company)
    if policy is None:
        return False, None
    pct = Decimal(discount_pct or 0)
    amount = Decimal(discount_amount or 0)
    line = Decimal(line_pct or 0)
    max_pct, max_amount = policy.caps_for(doc_type)
    line_cap = policy.line_cap_pct(doc_type)
    level = discount_approval_level(company, doc_type, pct, amount, line_pct)
    if level in ("NONE", "WITHIN"):
        return False, None
    if _over(pct, max_pct):
        reason = f"نسبة الخصم {pct}% تتجاوز الحد المسموح {max_pct}% — يلزم اعتماد مالي معتمد قبل الترحيل."
    elif _over(amount, max_amount):
        reason = f"مبلغ الخصم {amount} يتجاوز الحد المسموح {max_amount} — يلزم اعتماد مالي معتمد قبل الترحيل."
    else:
        reason = f"خصم السطر {line}% يتجاوز حد خصم السطر {line_cap}% — يلزم اعتماد مالي معتمد قبل الترحيل."
    if level == "MANAGER":
        reason += " الخصم فوق حد المدير: لا يعتمده إلا حامل صلاحية «اعتماد فوق حد المدير» (approvals:approve_high)."
    return True, reason


def discount_approval_exists(
    company,
    doc_type: str,
    document_id: int,
    discount_pct: Decimal,
    discount_amount: Decimal,
    *,
    document_created_by_id=None,
    at=None,
) -> bool:
    """هل يوجد طلب اعتماد معتمد يغطي هذا الخصم؟

    الاعتماد يغطي خصمًا حتى قيمه وقت الطلب؛ زيادة الخصم بعد الاعتماد
    تحتاج طلبًا جديدًا. واعتماد **منشئ المستند لنفسه لا يُحتسب** ولو
    أنشأ الطلب شخص ثالث: maker-checker يسقط لو اعتمد الصانع نفسه
    (M-035) — كانت الثغرة قائمة لفواتير البيع والشراء وللمرتجع."""
    pct = Decimal(discount_pct or 0)
    amount = Decimal(discount_amount or 0)
    for req in FinancialApprovalRequest.objects.filter(
        company=company, doc_type=doc_type, document_id=document_id, status=FinancialApprovalRequest.Status.APPROVED
    ):
        if req.is_expired(at):
            # اعتماد انتهت صلاحيته لا يغطي شيئًا — كأنه لم يكن.
            continue
        if document_created_by_id is not None and req.approved_by_id == document_created_by_id:
            continue
        approved_pct = req.discount_pct or Decimal("0")
        approved_amount = req.discount_amount or Decimal("0")
        if pct <= approved_pct and amount <= approved_amount:
            return True
    return False


def _approval_lock_key(company_id: int, doc_type: str, document_id: int) -> int:
    """مفتاح القفل الاستشاري لمستند واحد: الشركة في البتات العليا وبصمة
    (نوع المستند، رقمه) في السفلى — عدد صحيح 64-بت يقبله pg_advisory_xact_lock.

    crc32 قد يتجاوز حد int4، فالصيغة ذات المعاملين كانت ترفع «integer out
    of range»؛ المفتاح الواحد bigint يتجنب ذلك.
    """
    digest = zlib.crc32(f"{doc_type}:{document_id}".encode("utf-8")) & 0xFFFFFFFF
    return (int(company_id) << 32) | digest


def lock_document_approvals(company, doc_type: str, document_id: int) -> None:
    """قفل استشاري على (الشركة، نوع المستند، رقمه) داخل المعاملة الحالية.

    بوابة التنفيذ تقرأ طلبات الاعتماد وإنشاء الطلب يقرأ المستند: بلا قفل
    مشترك يمرّ الاثنان معًا — مستند يُرحَّل بينما طلب اعتماد عليه يُنشأ في
    اللحظة نفسها — فتُخالف قاعدة «طلب مفتوح يحظر التنفيذ». القفل يُحرَّر
    بنهاية المعاملة (pg_advisory_xact_lock)، والمفتاح واحد في المسارين.
    """
    if connection.vendor != "postgresql":
        return
    key = _approval_lock_key(company.pk, doc_type, document_id)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def enforce_approval_gate(
    company, doc_type: str, document_id: int, amount, label: str = "", *, document_created_by_id=None
) -> None:
    """بوابة التنفيذ العامة: إن وُجد طلب اعتماد مالي على المستند فلا
    يُنفَّذ (ترحيل/اعتماد/صرف/اقتناء) قبل اعتماده.

    - بلا أي طلب = لا بوابة (الاعتماد يُطلب عند الحاجة، وسياسة
      الخصم وحدها تفرضه عند تجاوز الحد).
    - طلب مفتوح (مسودة/بانتظار الاعتماد) يحظر التنفيذ ولو وُجد
      اعتماد سابق — الطلب الجديد يعني إعادة اعتماد.
    - اعتماد معتمد يغطي مبلغ المستند الحالي يسمح؛ اعتماد بمبلغ
      أقل من مبلغ المستند (زاد بعد الاعتماد) أو طلب مرفوض بلا
      اعتماد يغطي يحظر.
    """
    # document_created_by_id: منشئ المستند — تمريره يعني أن اعتماد المنشئ
    # لنفسه لا يُحتسب تغطية (M-035): طلب ينشئه شخص ثالث ويعتمده المنشئ
    # يمرّ بالوكالة، والاعتماد الذاتي ممنوع.
    # القفل قبل القراءة: إنشاء طلب اعتماد متزامن على المستند نفسه ينتظر
    # حتى تنتهي هذه المعاملة (أو العكس)، فلا يمرّ ترحيل وطلب مفتوح معًا.
    lock_document_approvals(company, doc_type, document_id)
    requests = list(
        FinancialApprovalRequest.objects.filter(company=company, doc_type=doc_type, document_id=document_id)
    )
    if not requests:
        return
    name = label or str(document_id)
    if any(
        req.status in (FinancialApprovalRequest.Status.DRAFT, FinancialApprovalRequest.Status.PENDING)
        for req in requests
    ):
        raise ValueError(f"تنفيذ {name} مرفوض: يوجد طلب اعتماد مالي لم يُعتمد بعد — اعتمده المدير أولًا.")
    # التحقق من مبلغ المستند الحالي في قاعدة البيانات، لا من لقطة
    # وقت الطلب: زيادة المستند بعد الاعتماد تحتاج اعتمادًا جديدًا.
    # المبلغ الممرر قد يكون الفعلي الأكبر (فاتورة أصل) فيؤخذ الأكبر.
    _, _, current_total, _, _ = resolve_document(company, doc_type, document_id)
    doc_amount = max(Decimal(amount or 0), Decimal(current_total or 0))
    if any(
        req.status == FinancialApprovalRequest.Status.APPROVED
        and not req.is_expired()
        and (req.requested_amount or Decimal("0")) >= doc_amount
        and (document_created_by_id is None or req.approved_by_id != document_created_by_id)
        for req in requests
    ):
        return
    expired = [req for req in requests if req.status == FinancialApprovalRequest.Status.APPROVED and req.is_expired()]
    if expired:
        last = max(expired, key=lambda req: req.valid_until or timezone.now())
        raise ValueError(
            f"تنفيذ {name} مرفوض: الاعتماد المالي الموجود انتهت صلاحيته في "
            f"{timezone.localtime(last.valid_until):%Y-%m-%d %H:%M} — أنشئ طلب اعتماد جديدًا واعتمده أولًا."
        )
    raise ValueError(
        f"تنفيذ {name} مرفوض: لا يوجد اعتماد مالي معتمد يغطي مبلغ المستند {doc_amount} — "
        "أنشئ طلب اعتماد مالي على هذا المستند واعتمده المدير أولًا."
    )


def approved_request_covers(company, doc_type, document_id, amount, *, document_created_by_id=None) -> bool:
    """هل يوجد طلب معتمد يغطي المبلغ ومن غير منشئ المستند؟"""
    wanted = _to_cents(amount or Decimal("0"))
    for req in FinancialApprovalRequest.objects.filter(
        company=company,
        doc_type=doc_type,
        document_id=document_id,
        status=FinancialApprovalRequest.Status.APPROVED,
    ):
        if req.is_expired():
            continue
        if (req.requested_amount or Decimal("0")) < wanted:
            continue
        if document_created_by_id is not None and req.approved_by_id == document_created_by_id:
            continue
        return True
    return False


P_AND_L_ACCOUNT_KINDS = ("expense", "revenue")


def manual_journal_expense_debits(entry) -> Decimal:
    """مدين القيد اليدوي على حسابات قائمة الدخل (مصروفات وإيرادات).

    بند M-035 بيتكلم عن «قيد خصم يدوي»: الخصم والتكلفة في دليل الحسابات
    حسابات قائمة دخل، والخصم التجاري قد يُسجَّل مدينًا على حساب إيراد
    مقابل. فالحد يُقاس بمدين قائمة الدخل كلها، لا بالمصروفات وحدها
    (حسابات الميزانية لا تدخل: تحريك أصل/التزام ليس خصمًا).
    """
    total = Decimal("0")
    for line in entry.lines.select_related("account"):
        if line.account.kind in P_AND_L_ACCOUNT_KINDS:
            total += line.debit or Decimal("0")
    return _to_cents(total)


def assert_manual_journal_approval(entry, *, doc_type=None, created_by_id=None) -> None:
    """بوابة القيد اليدوي: إعداد الشركة + منع اعتماد المنشئ لنفسه.

    - طلب مفتوح على القيد يحظر الترحيل دائمًا (نفس قاعدة بقية المستندات).
    - مدين المصروفات/الخصم فوق `Company.manual_journal_approval_threshold`
      يحتاج طلب اعتماد معتمد من غير منشئ القيد؛ وما دونه يمر بلا طلب.
    """
    doc_type = doc_type or DOC.MANUAL_JOURNAL
    company = entry.company
    amount = manual_journal_expense_debits(entry)
    label = getattr(entry, "display_number", None) or str(entry.pk)
    enforce_approval_gate(company, doc_type, entry.pk, amount, label, document_created_by_id=created_by_id)
    threshold = getattr(company, "manual_journal_approval_threshold", None)
    if threshold is None or amount <= threshold:
        return
    if approved_request_covers(company, doc_type, entry.pk, amount, document_created_by_id=created_by_id):
        return
    raise ValueError(
        f"ترحيل القيد {label} مرفوض: مدين المصروفات/الخصم {amount} يتجاوز حد الاعتماد {threshold} — "
        "أنشئ طلب اعتماد مالي على القيد واعتمده من غير منشئ القيد أولًا."
    )


def approved_request_covering(company, doc_type: str, document_id: int, amount):
    """أعلى طلب اعتماد مالي معتمد يغطي المبلغ — أو None.

    الغطاء بمبلغ الطلب المعتمد: اعتماد بمبلغ أقل من المطلوب لا يغطيه.
    """
    return (
        FinancialApprovalRequest.objects.filter(
            company=company,
            doc_type=doc_type,
            document_id=document_id,
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_amount__gte=_to_cents(amount or Decimal("0")),
        )
        .exclude(valid_until__lte=timezone.now())
        .order_by("-requested_amount", "-id")
        .first()
    )


def require_approved_request(company, doc_type: str, document_id: int, amount, label: str = "", threshold=None):
    """بوابة اعتماد إلزامية: لا تنفيذ بمبلغ فوق الحد إلا بطلب معتمد يغطيه.

    ترجع الطلب المعتمد الذي غطّى التنفيذ، أو ترفع PermissionDenied (403)
    برسالة تسمّي المبلغ والحد والصلاحية التي تفتح البوابة.
    """
    from rest_framework.exceptions import PermissionDenied

    lock_document_approvals(company, doc_type, document_id)
    name = label or str(document_id)
    open_requests = FinancialApprovalRequest.objects.filter(
        company=company,
        doc_type=doc_type,
        document_id=document_id,
        status__in=(FinancialApprovalRequest.Status.DRAFT, FinancialApprovalRequest.Status.PENDING),
    )
    if open_requests.exists():
        raise PermissionDenied(
            f"تنفيذ {name} مرفوض: يوجد طلب اعتماد مالي على المستند لم يُعتمد بعد — يعتمده المدير أولًا."
        )
    request = approved_request_covering(company, doc_type, document_id, amount)
    if request is None:
        limit = f" (الحد {threshold})" if threshold is not None else ""
        raise PermissionDenied(
            f"تنفيذ {name} بمبلغ {amount}{limit} يحتاج موافقة شخص آخر: "
            "أنشئ طلب اعتماد مالي على المستند بمبلغ يغطيه واعتمده مستخدم آخر بصلاحية «اعتماد الطلبات المالية» "
            "(approvals:approve) ثم أعد التنفيذ. "
            "ولو إنت الوحيد في الشركة: اسمح بالاعتماد الذاتي من «إعدادات الشركة ← فصل الأدوار»، "
            "أو عدّل «حد اعتماد صرف النقل» من «إعدادات المحاسبة»."
        )
    return request


def assert_approval_gate(
    doc, doc_type: str, amount=None, *, require_independent_approver=False, document_created_by_id=None
) -> None:
    """بوابة الاعتماد داخل دالة الترحيل نفسها — لا تعتمد على إشارة
    pre_save وحدها (تخطّي الإنشاء بالحالة النهائية وqueryset.update).
    تشمل حد الخصم وبوابة طلب الاعتماد بمبلغ المستند الحالي."""
    if doc is None or doc.pk is None:
        return
    enforce_discount_cap(doc, doc_type)
    if amount is None:
        amount = getattr(doc, "total", None)
    if amount is None:
        amount = getattr(doc, "amount", None)
    if amount is None:
        amount = getattr(doc, "original_cost", None)
    label = (
        getattr(doc, "display_number", None)
        or getattr(doc, "number", None)
        or getattr(doc, "code", None)
        or str(doc.pk)
    )
    creator_id = document_created_by_id if document_created_by_id is not None else getattr(doc, "created_by_id", None)
    enforce_approval_gate(
        doc.company,
        doc_type,
        doc.pk,
        amount,
        label,
        document_created_by_id=(creator_id if require_independent_approver else None),
    )


def enforce_discount_cap(invoice, doc_type: str) -> None:
    """بوابة الترحيل: ترفع ValueError برسالة واضحة إن تجاوز خصم
    المستند حد السياسة بلا اعتماد معتمد يغطيه — واجهات الترحيل تلتقطها
    كـ 400. تُستدعى من إشارة pre_save عند الانتقال إلى POSTED /
    APPROVED."""
    calc = _DISCOUNT_CALCULATORS.get(doc_type)
    if calc is None:
        return
    pct, amount = calc(invoice)
    # حد السطر للبيع والمرتجع وطلب المطعم: بقية المستندات بلا حقل خصم سطر أصلًا.
    if doc_type in (DOC.SALES_INVOICE, DOC.SALES_RETURN):
        line_pct = invoice_max_line_discount_pct(invoice)
    elif doc_type == DOC.RESTAURANT_ORDER:
        line_pct = restaurant_order_max_line_discount_pct(invoice)
    else:
        line_pct = None
    blocked, reason = check_discount_policy(invoice.company, doc_type, pct, amount, line_pct)
    if not blocked:
        return
    if discount_approval_exists(
        invoice.company,
        doc_type,
        invoice.pk,
        pct,
        amount,
        document_created_by_id=getattr(invoice, "created_by_id", None),
    ):
        return
    label = getattr(invoice, "display_number", None) or getattr(invoice, "number", None) or str(invoice.pk)
    expired = [
        req
        for req in FinancialApprovalRequest.objects.filter(
            company=invoice.company,
            doc_type=doc_type,
            document_id=invoice.pk,
            status=FinancialApprovalRequest.Status.APPROVED,
        )
        if req.is_expired()
    ]
    if expired:
        last = max(expired, key=lambda req: req.valid_until or timezone.now())
        raise ValueError(
            f"ترحيل {label} مرفوض: اعتماد الخصم الموجود انتهت صلاحيته في "
            f"{timezone.localtime(last.valid_until):%Y-%m-%d %H:%M} — أنشئ طلب اعتماد جديدًا واعتمده أولًا."
        )
    raise ValueError(f"ترحيل {label} مرفوض: {reason} أنشئ طلب اعتماد مالي على هذا المستند واعتمده المدير أولًا.")


# ------------------------------------------------------- دورة طلب الاعتماد
MAX_REQUESTED_AMOUNT_DIGITS = 15


def parse_requested_amount(raw, *, total=None) -> Decimal:
    """المبلغ المطلوب من الطلب: Decimal صالح ومقرَّب للقرش.

    ``Decimal("1e999999")`` منتهٍ (is_finite) لكن ``quantize`` عليه يرفع
    InvalidOperation — أي 500 بدل 400. الحد الأعلى العملي يرفضه قبل التقريب.
    """
    try:
        requested = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("المبلغ المطلوب غير صحيح.") from None
    if not requested.is_finite() or requested < 0:
        raise ValueError("المبلغ المطلوب لا يمكن أن يكون سالبًا.")
    if requested.adjusted() > MAX_REQUESTED_AMOUNT_DIGITS:
        raise ValueError("المبلغ المطلوب غير صحيح.")
    if total is not None and _to_cents(requested) > _to_cents(total):
        raise ValueError(
            f"المبلغ المطلوب {_to_cents(requested)} يتجاوز قيمة المستند الفعلية {_to_cents(total)} — "
            "لا يمكن طلب اعتماد بمبلغ أكبر من قيمة المستند وقت الطلب."
        )
    return _to_cents(requested)


def _require_approver(user, company):
    """التحقق أن المستخدم يملك approvals:approve (المدير/المحاسب)."""
    if user is None or not getattr(user, "pk", None):
        raise ValueError("الاعتماد يحتاج مستخدمًا مسجلًا.")
    from permissions.services import user_has_permission

    if not user_has_permission(user, company, "approvals", "approve"):
        # رفض صلاحية لا خطأ إدخال: 403 لا 400.
        raise PermissionDenied("اعتماد الطلبات المالية متاح للمدير والمحاسب فقط.")


@transaction.atomic
def create_approval_request(
    company, *, doc_type, document_id, user=None, reason="", requested_amount=None, branch=None
):
    """إنشاء طلب اعتماد مسودة على مستند — اللقطة والمبلغ والخصم من
    المستند نفسه وقت الطلب.

    branch: الفرع النشط للطلب (None = كل الفروع) — مستند فرع آخر مرفوض.
    """
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب طلب الاعتماد مطلوب.")
    doc, snapshot, total, pct, amount = resolve_document(company, doc_type, document_id)
    # الاعتماد يسبق الترحيل: طلب اعتماد على مستند مُرحَّل كان يُنشأ ويُعلَّم
    # المستند «مسودة» بلقطة حالته POSTED — أي إعادة مستند مُرحَّل إلى
    # دورة الاعتماد بعد أن أثّر في الدفاتر.
    doc_status = str(getattr(doc, "status", "") or "").upper()
    if doc_status in {"POSTED", "REVERSED", "CANCELLED", "PAID"}:
        raise ValueError("لا يُطلب اعتماد على مستند مُرحَّل أو ملغى أو معكوس — الاعتماد يسبق الترحيل.")
    if branch is not None:
        doc_branch = document_branch(doc, doc_type)
        if doc_branch is not None and doc_branch.pk != branch.pk:
            raise ValueError("المستند تابع لفرع آخر خارج نطاقك — لا يمكن طلب اعتماد عليه.")
    if requested_amount is not None:
        parse_requested_amount(requested_amount, total=total)
    # القفل قبل فحص الطلب المفتوح: طلبان متزامنان على المستند نفسه لا
    # يمرّان معًا فيُنشأ طلبان مفتوحان.
    lock_document_approvals(company, doc_type, document_id)
    if FinancialApprovalRequest.objects.filter(
        company=company,
        doc_type=doc_type,
        document_id=document_id,
        status__in=[FinancialApprovalRequest.Status.DRAFT, FinancialApprovalRequest.Status.PENDING],
    ).exists():
        raise ValueError("يوجد طلب اعتماد مفتوح بالفعل على هذا المستند.")
    req = FinancialApprovalRequest.objects.create(
        company=company,
        doc_type=doc_type,
        document_id=document_id,
        document_number=snapshot.get("number") or str(document_id),
        requested_amount=(_to_cents(requested_amount) if requested_amount is not None else total),
        discount_pct=pct,
        discount_amount=amount,
        reason=reason[:2000],
        snapshot=snapshot,
        requested_by=user,
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"doc_type": doc_type, "amount": str(req.requested_amount)},
    )
    return req


def log_approval_request_update(req: FinancialApprovalRequest, *, user=None, before: dict):
    """تسجيل تعديل مسودة طلب اعتماد: القيم القديمة والجديدة.

    `before` لقطة الطلب قبل الحفظ (approval_request_snapshot). لا حدث
    بلا تغيير فعلي — حفظ بلا فرق ليس تعديلًا. وكتابة السجل تشارك
    معاملة الطلب (ATOMIC_REQUESTS)، ففشلها يتراجع مع التعديل بدل أن
    يمر تعديل صامت بلا أثر.
    """
    return log_model_change(
        instance=req,
        fields=APPROVAL_REQUEST_AUDIT_FIELDS,
        action="update",
        resource_type="financial_approval_request",
        user=user,
        company=req.company,
        label=req.document_number,
        before=before,
        details={"doc_type": req.doc_type},
    )


@transaction.atomic
def delete_approval_request_draft(req: FinancialApprovalRequest, *, user=None):
    """حذف مسودة طلب اعتماد مع تسجيل من حذفها وبياناتها قبل الحذف.

    الحذف لا يمحو الدليل: الحدث يحمل الفاعل (user) ورقم الطلب (label)
    وبياناته الأساسية ولقطة المستند وقت الطلب، بينما object_id يظل
    معرّف الطلب المحذوف كما هو (عدد صحيح بلا FK).
    """
    # الحالة تُقرأ من الصف المقفل لا من نسخة قديمة في الذاكرة: مسودة
    # اعتُمدت للتوّ (أو أُرسلت) لا يجوز حذفها بقراءة قديمة.
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.DRAFT:
        raise ValueError("لا يمكن حذف طلب ليس في حالة مسودة.")
    _assert_draft_owner(req, user)
    log_model_change(
        instance=req,
        fields=APPROVAL_REQUEST_AUDIT_FIELDS,
        action="delete",
        resource_type="financial_approval_request",
        user=user,
        company=req.company,
        label=req.document_number,
        details={
            "doc_type": req.doc_type,
            "document_id": req.document_id,
            "document_number": req.document_number,
            "requested_amount": str(req.requested_amount),
            "reason": req.reason,
            "requested_by": req.requested_by_id,
            "document_snapshot": req.snapshot,
        },
    )
    req.delete()


def _assert_draft_owner(req: FinancialApprovalRequest, user):
    """المسودة ملك منشئها: غيره لا يرسلها ولا يحذفها (M-034).

    العرض (`views.py`) كان يحرس التعديل والإرسال، والحذف كان مفتوحًا: أي
    حامل `approvals:edit` يمحو مسودة غيره (وبياناتها من الشاشة) بلا أن
    يكون منشئها. والحارس في الخدمة لا في العرض وحده، فأي مسار آخر ينادي
    `submit_approval_request` أو `delete_approval_request_draft` (أمر
    إداري، سكربت، إجراء جماعي) يمرّ بنفس القاعدة. المدير الأعلى (superuser)
    مستثنى كما في `_is_own_draft` بالعرض، وطلب بلا منشئ (أُنشئ آليًا)
    ليس مسودة أحد فلا يُحجز.
    """
    owner_id = req.requested_by_id
    actor_id = getattr(user, "pk", None)
    if owner_id is None or actor_id is None or owner_id == actor_id:
        return
    if getattr(user, "is_superuser", False):
        return
    raise PermissionDenied("مسودة طلب الاعتماد ملك منشئها — لا يرسلها ولا يحذفها غيره.")


@transaction.atomic
def submit_approval_request(req: FinancialApprovalRequest, *, user=None):
    """إرسال طلب مسودة للاعتماد."""
    original = req
    # إعادة القراءة بقفل: اعتماد/رفض متزامن يسبق الإرسال لا يُرجَع
    # APPROVED إلى PENDING بنسخة قديمة.
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.DRAFT:
        raise ValueError("لا يمكن إرسال طلب ليس في حالة مسودة للاعتماد.")
    _assert_draft_owner(req, user)
    req.status = FinancialApprovalRequest.Status.PENDING
    req.save(update_fields=["status"])
    log_action(
        user=user,
        company=req.company,
        action="submit",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"doc_type": req.doc_type},
    )
    _sync_request(original, req)
    return req


def _lock_approval_request(req: FinancialApprovalRequest) -> FinancialApprovalRequest:
    """إعادة جلب الطلب وقفله قبل قراءة حالته واتخاذ القرار.

    يجب استدعاؤها داخل ``transaction.atomic``: القفل يبقى حتى نهاية
    المعاملة، فلا يستطيع اعتماد ورفض متزامنان قراءة PENDING معًا؛
    الثاني ينتظر ثم يرى الحالة النهائية فيُرفض، ويبقى قرار واحد
    وسجل تدقيق واحد متسق معه.
    """
    try:
        return FinancialApprovalRequest.objects.select_for_update().get(pk=req.pk)
    except FinancialApprovalRequest.DoesNotExist:
        raise ValueError("طلب الاعتماد غير موجود.") from None


def _sync_request(original: FinancialApprovalRequest, locked: FinancialApprovalRequest) -> None:
    """نسخ قيم الصف المقفل إلى النسخة التي مرّرها المستدعي."""
    for field in FinancialApprovalRequest._meta.concrete_fields:
        setattr(original, field.attname, getattr(locked, field.attname))


@transaction.atomic
def cancel_approval_request(req: FinancialApprovalRequest, *, user=None, reason=""):
    """إلغاء طلب مسودة أو معلَّق — لا حكم على المستند، بل سحب الطلب نفسه.

    بلا إلغاء كان طلب PENDING عالقًا يحظر مستنده للأبد إن غاب المدير:
    لا يُعدَّل (ليس مسودة) ولا يُرفض (ليس بانتظار قرار أحد) ولا يُحذف.
    يُلغي الطلب منشئه (سحب طلبه) أو حامل صلاحية الاعتماد (إغلاق طلب
    عالق). السبب إلزامي ويُسجَّل، والطلب الملغى لا يغطي تنفيذًا ولا
    يحظر مستنده.

    لا انتهاء تلقائي للاعتماد: الطلب المعتمد يبقى معتمدًا حتى يُنفَّذ
    مستنده أو يُلغى — الانتهاء بالوقت كان سيجعل اعتمادًا قديمًا يعود
    صالحًا بلا قرار من أحد.
    """
    original = req
    req = _lock_approval_request(req)
    if req.status not in (
        FinancialApprovalRequest.Status.DRAFT,
        FinancialApprovalRequest.Status.PENDING,
    ):
        raise ValueError("لا يمكن إلغاء طلب معتمد أو مرفوض أو ملغى — الإلغاء للمسودة والمعلَّق فقط.")
    if user is None or not getattr(user, "pk", None):
        raise ValueError("الإلغاء يحتاج مستخدمًا مسجلًا.")
    if req.requested_by_id != user.pk:
        _require_approver(user, req.company)
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الإلغاء مطلوب.")
    req.status = FinancialApprovalRequest.Status.CANCELLED
    req.rejection_reason = reason[:500]
    req.save(update_fields=["status", "rejection_reason"])
    log_action(
        user=user,
        company=req.company,
        action="cancel",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"doc_type": req.doc_type, "reason": req.rejection_reason},
    )
    _sync_request(original, req)
    return req


@transaction.atomic
def approve_approval_request(req: FinancialApprovalRequest, *, user=None):
    """اعتماد طلب بانتظار الاعتماد — المعتمِد فقط، وليس منشئ الطلب.

    المبلغ والخصم يُعاد حلّهما من المستند لحظة الاعتماد لا من لقطة الطلب:
    الطلب يحمل أرقام المستند وقت إنشائه، وقد يتغيّر المستند بين الطلب
    والاعتماد (خصم زاد، أو بند أُضيف). تمرير أرقام الطلب القديمة كان
    يعتمد مبلغًا ليس مبلغ المستند — فيبقى السجل وتغطية الخصم على رقم
    غلط. زيادة المبلغ أو الخصم بعد الطلب ترفض الاعتماد وتطلب طلبًا جديدًا،
    وانخفاضهما يُصحّح أرقام الطلب على المستند الحالي.
    """
    original = req
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.PENDING:
        raise ValueError("لا يمكن اعتماد طلب ليس بانتظار الاعتماد.")
    _require_approver(user, req.company)
    # L-019: القرار على مستند بلا فرع (على مستوى الشركة) لصاحب «كل الفروع» وحده.
    assert_branch_scope_for_decision(req, user)
    # نفس حارس بقية الموديولات (يقرأ إعداد الشركة prevent_self_approval):
    # كان هنا شرطًا مكتوبًا يدويًا يتجاهل الإعداد، فشركة أوقفت فصل الأدوار
    # تعتمد فواتيرها ولا تعتمد طلباتها.
    from core.services import assert_not_self_approval

    assert_not_self_approval(req.company_id, req.requested_by_id, user, "لا يجوز أن يعتمد منشئ الطلب طلبه.")
    # قفل المستند نفسه قبل قراءته: تعديل متزامن بين الحل والاعتماد يمرّ
    # بأرقام لم تُعتمد.
    lock_document_approvals(req.company, req.doc_type, req.document_id)
    _document, snapshot, total, pct, amount = resolve_document(req.company, req.doc_type, req.document_id)
    current_total = _to_cents(total)
    requested = _to_cents(req.requested_amount or Decimal("0"))
    if current_total > requested:
        raise ValueError(
            f"قيمة المستند الآن {current_total} وأكبر من المبلغ المطلوب {requested} — "
            "تغيّر بعد الطلب؛ أنشئ طلب اعتماد جديدًا بالقيمة الحالية."
        )
    approved_pct = Decimal(req.discount_pct or 0)
    approved_amount = Decimal(req.discount_amount or 0)
    if pct > approved_pct or amount > approved_amount:
        raise ValueError(
            f"خصم المستند الآن {pct}% / {amount} أكبر من الخصم المطلوب "
            f"{approved_pct}% / {approved_amount} — زاد بعد الطلب؛ أنشئ طلب اعتماد جديدًا."
        )
    # طبقة المدير: خصم فوق الحد الأعلى لا يعتمده إلا حامل
    # approvals:approve_high — وإلا صار كل حامل approvals:approve قادرًا
    # على تمرير أي خصم بمجرد إنشاء طلب.
    level = discount_approval_level(req.company, req.doc_type, pct, amount)
    if level == "MANAGER":
        from permissions.services import user_has_permission

        if not user_has_permission(user, req.company, "approvals", "approve_high"):
            raise PermissionDenied(
                f"خصم {pct}% / {amount} فوق حد المدير — لا يعتمده إلا حامل صلاحية "
                "«اعتماد فوق حد المدير» (approvals:approve_high)."
            )
    policy = active_discount_policy(req.company)
    req.requested_amount = current_total
    req.discount_pct = pct
    req.discount_amount = amount
    req.snapshot = snapshot
    req.status = FinancialApprovalRequest.Status.APPROVED
    req.approved_by = user
    req.approved_at = timezone.now()
    req.valid_until = approval_validity_window(policy)
    req.save(
        update_fields=[
            "status",
            "approved_by",
            "approved_at",
            "requested_amount",
            "discount_pct",
            "discount_amount",
            "snapshot",
            "valid_until",
        ]
    )
    log_action(
        user=user,
        company=req.company,
        action="approve",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={
            "doc_type": req.doc_type,
            "amount": str(req.requested_amount),
            "valid_until": req.valid_until.isoformat() if req.valid_until else None,
        },
    )
    _sync_request(original, req)
    return req


@transaction.atomic
def reject_approval_request(req: FinancialApprovalRequest, *, user=None, reason=""):
    """رفض طلب بانتظار الاعتماد — سبب الرفض إلزامي ويظهر للطالب."""
    original = req
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.PENDING:
        raise ValueError("لا يمكن رفض طلب ليس بانتظار الاعتماد.")
    _require_approver(user, req.company)
    # L-019: الرفض قرار أيضًا — مستند بلا فرع لا يرفضه معتمِد مقيّد بفرع.
    assert_branch_scope_for_decision(req, user)
    from core.services import assert_not_self_approval

    assert_not_self_approval(req.company_id, req.requested_by_id, user, "لا يجوز أن يرفض منشئ الطلب طلبه.")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الرفض مطلوب.")
    req.status = FinancialApprovalRequest.Status.REJECTED
    req.rejection_reason = reason[:500]
    req.approved_by = user
    req.approved_at = timezone.now()
    req.save(update_fields=["status", "rejection_reason", "approved_by", "approved_at"])
    log_action(
        user=user,
        company=req.company,
        action="reject",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"reason": req.rejection_reason},
    )
    _sync_request(original, req)
    return req
