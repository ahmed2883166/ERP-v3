"""خدمات موديول المطعم — ترحيل الطلبات المدفوعة ومرتجعاتها.

الطلب له بنود (صنف/كمية/سعر/نسبة ضريبة). عند الدفع يُرحَّل قبض على خزينة
**فرع الطلب** بقيد: مدين الخزينة / دائن إيرادات المبيعات 4000 بالإجمالي
قبل الضريبة / دائن ضريبة القيمة المضافة 2100 بضريبة البنود. الطلب بلا
فرع لا يُقبض له: قبضه من خزينة فرع آخر يضع النقد في فرع والإيراد في فرع
آخر، وهو ما كان يحدث حين كان الاختيار يسقط على أول خزينة نقدية في الشركة.

المرتجع جزئي بالبنود: كمية من بند أو أكثر، يُعكس نصيبها وحده من نفس خزينة
القبض (مدين 4000 + مدين 2100 / دائن الخزينة)، ويُسجَّل مستند مرتجع بحركته
فلا يُرحَّل مرتين. الطلب القديم بلا بنود (إجماليه مكتوب يدويًا) يُرجَّع
كاملًا مرة واحدة.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from django.db import models, transaction
from django.utils import timezone

from accounting.services import (
    NegativeTreasuryConfirmationRequired,
    bank_fees_account,
    default_revenue_account,
    period_open_for,
    vat_account,
)
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import RestaurantOrder, RestaurantOrderLine, RestaurantOrderReturn, RestaurantOrderReturnLine
from core.clock import today as clock_today

ZERO = Decimal("0")
CENT = Decimal("0.01")


class RestaurantPostingError(ValueError):
    """خطأ ترحيل مفهوم للمستخدم (لا خزينة، مبلغ غير صالح، كمية أكبر من المتبقي…)."""


def _money(value) -> Decimal:
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


class RestaurantLinePriceError(Exception):
    """بند مخالف لقائمة الأسعار — رسالته تُعرض للمستخدم كما هي."""


def assert_line_price_allowed(item, unit_price, reason: str = "") -> None:
    """RES-6: حارس سعر وتوفر البند على الخادم.

    السعر كان يجي من العميل حرًّا: صنف سعره 1000 وغير متاح يُباع بـ1.00
    ويُمرَّر بلا اعتراض. القاعدة: الصنف غير المتاح لا يُباع، وسعر البند لا
    يزيد على سعر القائمة، والنقص يحتاج سببًا مكتوبًا يُحفظ مع البند.
    الحارس هنا لا في السيريالايزر وحده، فأي مسار إنشاء (API أو استيراد)
    يمرّ من نفس الدالة.
    """
    if item is None:
        return
    if not item.is_available:
        raise RestaurantLinePriceError(f"الصنف «{item.name}» غير متاح الآن — أعد تفعيله من القائمة قبل بيعه.")
    listed = _money(item.price)
    unit = _money(unit_price)
    if unit > listed:
        raise RestaurantLinePriceError(
            f"سعر الوحدة للصنف «{item.name}» ({unit}) أعلى من سعر القائمة ({listed}) — لا يُباع بأعلى من سعره."
        )
    if unit < listed:
        text = (reason or "").strip()
        if not text:
            raise RestaurantLinePriceError(
                f"سعر الوحدة للصنف «{item.name}» ({unit}) أقل من سعر القائمة ({listed}) — اكتب سبب الخصم."
            )
        # النص غير الفاضي وحده كان يمرر «a» و«abc» و«خ خ خ» كسبب مكتوب،
        # فيسقط الغرض التدقيقي وتبقى الصلاحية شكلية. الحارس المشترك في
        # نقطة البيع (نفس القائمة والحدود) يُستدعى هنا بدل تكرار المنطق،
        # وخطؤه يُترجَم لخطأ البند نفسه ليظل شكل رد الـAPI كما هو.
        from retail.services import validate_override_reason

        try:
            validate_override_reason(text, label="خصم سعر بند المطعم")
        except ValueError as exc:
            raise RestaurantLinePriceError(str(exc)) from exc


def order_totals(order) -> tuple[Decimal, Decimal]:
    """(الإجمالي قبل الضريبة، الضريبة) من بنود الطلب.

    الطلب بلا بنود (قديم) إجماليه المكتوب يُعامل كله قبل الضريبة: لا بنود
    تحمل نسبة ضريبة، فلا تُخترع له ضريبة.
    """
    lines = list(order.lines.all())
    if not lines:
        return _money(order.total_amount), ZERO
    subtotal = sum((line.line_subtotal for line in lines), ZERO)
    tax = sum((line.line_tax for line in lines), ZERO)
    return _money(subtotal), _money(tax)


def _branch_treasury(order) -> TreasuryAccount:
    """خزينة قبض الطلب: المختارة صراحة، وإلا صندوق الفرع للنقدي وبنك
    الفرع للبطاقة/المنصة (مطاعم ٥) — لا بديل من فرع آخر."""
    if order.branch_id is None:
        raise RestaurantPostingError("الطلب بلا فرع — لا يُقبض له. انسب الطلب لفرعه أولًا حتى يُقبض في خزينة فرعه.")
    kind = (
        TreasuryAccount.Kind.CASH
        if order.payment_method == RestaurantOrder.PaymentMethod.CASH
        else TreasuryAccount.Kind.BANK
    )
    if order.payment_treasury_id:
        treasury = order.payment_treasury
        if (
            treasury.company_id != order.company_id
            or treasury.branch_id != order.branch_id
            or not treasury.is_active
            or (treasury.currency_id and treasury.currency_id != order.company.currency_id)
        ):
            raise RestaurantPostingError("خزينة القبض المختارة لا تصلح لهذا الطلب (شركة/فرع/عملة/نشاط).")
        # النوع كان غير مفحوص: طلب بطاقة/منصة على صندوق نقدي يُقبض في الدرج
        # فتصير النقدية في الصندوق بدل البنك، ويظهر فرق في الإقفال اليومي.
        if treasury.kind != kind:
            raise RestaurantPostingError(
                f"طريقة الدفع «{order.get_payment_method_display()}» تُقبض في "
                f"{'صندوق نقدية' if kind == TreasuryAccount.Kind.CASH else 'حساب بنكي'} — "
                f"الخزينة المختارة «{treasury.name}» نوعها {treasury.get_kind_display()}."
            )
        return treasury
    treasuries = TreasuryAccount.objects.filter(
        company=order.company,
        kind=kind,
        is_active=True,
        branch_id=order.branch_id,
    ).filter(models.Q(currency__isnull=True) | models.Q(currency=order.company.currency))
    treasury = treasuries.order_by("pk").first()
    if treasury is None:
        label = "نقدية" if kind == TreasuryAccount.Kind.CASH else "بنك"
        raise RestaurantPostingError(
            f"لا خزينة {label} نشطة بعملة الشركة لفرع الطلب — اضبط خزينة الفرع أولًا ليُرحَّل القبض."
        )
    return treasury


@transaction.atomic
def post_restaurant_order(order: RestaurantOrder, user=None) -> RestaurantOrder:
    """يرحّل طلبًا مدفوعًا مرة واحدة إلى الخزينة والإيراد والضريبة."""
    # of=("self",): الفرع قابل للفراغ (طلبات قديمة) فيصير join خارجي،
    # وPostgreSQL يرفض FOR UPDATE على الجانب الأيمن من outer join.
    order = RestaurantOrder.objects.select_for_update(of=("self",)).select_related("company", "branch").get(pk=order.pk)
    if order.treasury_transaction_id:
        return order
    if order.status != RestaurantOrder.Status.PAID:
        raise RestaurantPostingError("لا يُرحَّل إلا طلب مدفوع.")
    subtotal, tax = order_totals(order)
    total = _money(subtotal + tax)
    if total <= 0:
        raise RestaurantPostingError("إجمالي الطلب صفر — لا قيد لطلب بلا مبلغ.")
    commission = _money(order.commission_amount)
    if commission < 0 or commission >= total:
        raise RestaurantPostingError("عمولة الدفع يجب أن تكون صفرًا أو أكثر وأقل من إجمالي الطلب.")
    if commission > 0 and order.payment_method == RestaurantOrder.PaymentMethod.CASH:
        raise RestaurantPostingError("عمولة على دفع نقدي — العمولة للبطاقة/المنصة فقط.")
    # بوابة الاعتماد على الخصم: بند يُباع بأقل من سعر القائمة خصم فعلي،
    # وكان يمرّ بلا اعتماد ولو ٥٠٪ وسياسة الشركة تحدّ الخصم بـ٥٪ (بند ٢٨).
    # البوابة هنا — في دالة الترحيل نفسها — لا في الشاشة وحدها، فأي مسار
    # دفع (API أو استيراد) يمرّ من نفس الحارس.
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    try:
        assert_approval_gate(order, FinancialApprovalRequest.DocType.RESTAURANT_ORDER, total)
    except ValueError as exc:
        raise RestaurantPostingError(str(exc)) from exc
    treasury = _branch_treasury(order)
    revenue = default_revenue_account(order.company)
    vat = vat_account(order.company)
    counterpart_lines = [
        {
            "account": revenue,
            "debit": ZERO,
            "credit": subtotal,
            "description": f"إيراد طلب مطعم — طاولة {order.table_number}",
        }
    ]
    if tax > 0:
        counterpart_lines.append(
            {
                "account": vat,
                "debit": ZERO,
                "credit": tax,
                "description": f"ضريبة طلب مطعم — طاولة {order.table_number}",
            }
        )
    if commission > 0:
        counterpart_lines.append(
            {
                "account": bank_fees_account(order.company),
                "debit": commission,
                "credit": ZERO,
                "description": f"عمولة دفع طلب مطعم — طاولة {order.table_number}",
            }
        )
    try:
        txn = post_treasury_transaction(
            company=order.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=_money(total - commission),
            transaction_date=clock_today(),
            description=f"طلب مطعم — طاولة {order.table_number}",
            counterpart_lines=counterpart_lines,
            created_by=user,
            branch=order.branch,
        )
    except (ValueError, NegativeTreasuryConfirmationRequired) as exc:
        # أي رفض من طبقة الخزينة (حساب موقوف، مبلغ، فرع…) يصير رسالة
        # ترحيل مفهومة تُرجع الطلب لحالته، لا خطأ 500.
        raise RestaurantPostingError(str(exc)) from exc
    order.treasury_transaction = txn
    order.subtotal = subtotal
    order.tax_total = tax
    order.total_amount = total
    order.save(update_fields=["treasury_transaction", "subtotal", "tax_total", "total_amount"])
    return order


@transaction.atomic
def return_restaurant_order(order: RestaurantOrder, items=None, *, reason="", user=None) -> RestaurantOrderReturn:
    """مرتجع جزئي بالبنود: يعكس نصيب الكميات المرتجعة من نفس خزينة القبض.

    items: [{"line": <id>, "quantity": "1.000"}]. الطلب القديم بلا بنود
    يُرجَّع كاملًا بلا items، ومرة واحدة.

    **بلا حارس فترة القبض عمدًا — مش عيب ولا يُصلَّح:** المرتجع عملية جديدة
    (مردودات مبيعات) تُرحَّل في الشهر الحالي المفتوح، حتى لو كان شهر القبض
    مقفولًا. الإلغاء وحده يلزم فترة القبض مفتوحة لأنه يعكس تحصيلًا داخل
    فترته. الفرق مقصود (قرار ٢٠ ديسمبر ٢٠٢٦)؛ راجع `cancel_paid_order`.
    """
    order = RestaurantOrder.objects.select_for_update(of=("self",)).select_related("company", "branch").get(pk=order.pk)
    if order.status not in (RestaurantOrder.Status.PAID, RestaurantOrder.Status.PARTIALLY_RETURNED):
        raise RestaurantPostingError("لا يُرجَّع إلا طلب مدفوع.")
    if order.treasury_transaction_id is None:
        raise RestaurantPostingError("الطلب غير مرحّل في الخزينة — لا قبض يُعكس.")
    lines = list(order.lines.select_for_update().order_by("id"))
    requested = {}
    for item in items or []:
        raw_line = item.get("line")
        raw_quantity = item.get("quantity")
        try:
            line_id = int(raw_line)
        except (TypeError, ValueError) as exc:
            raise RestaurantPostingError("بند المرتجع غير صحيح.") from exc
        try:
            quantity = Decimal(str(raw_quantity))
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise RestaurantPostingError("كمية المرتجع يجب أن تكون رقمًا.") from exc
        requested[line_id] = requested.get(line_id, ZERO) + quantity

    refund_subtotal = ZERO
    refund_tax = ZERO
    refund_lines = []
    if not lines:
        if requested:
            raise RestaurantPostingError("طلب قديم بلا بنود — يُرجَّع كاملًا بلا تحديد بنود.")
        if order.returns.exists():
            raise RestaurantPostingError("طلب قديم بلا بنود يُرجَّع مرة واحدة فقط.")
        refund_subtotal = _money(order.subtotal or order.total_amount)
        refund_tax = _money(order.tax_total)
    else:
        if not requested:
            raise RestaurantPostingError("اختر البنود والكميات المرتجعة.")
        by_id = {line.pk: line for line in lines}
        # ما رُجّع من كل بند قبل الآن (مبالغ مخزَّنة لا معاد اشتقاقها): آخر
        # كمية من بند تُرجَّع بالباقي الفعلي لا بنسبة مقرَّبة، وإلا ضاع أو
        # زاد قرش في كل طلب كسري — الإجمالي المرتجع لا يساوي إجمالي الطلب
        # أبدًا مع التقريب المتكرر.
        refunded_before = {
            row["order_line_id"]: (row["subtotal"], row["tax_total"])
            for row in RestaurantOrderReturnLine.objects.filter(order_line__in=lines)
            .values("order_line_id")
            .annotate(subtotal=models.Sum("subtotal"), tax_total=models.Sum("tax_total"))
        }
        for line_id, quantity in requested.items():
            line = by_id.get(line_id)
            if line is None:
                raise RestaurantPostingError("بند المرتجع لا ينتمي لهذا الطلب.")
            remaining = (line.quantity or ZERO) - (line.returned_quantity or ZERO)
            if quantity <= 0:
                raise RestaurantPostingError("كمية المرتجع يجب أن تكون أكبر من صفر.")
            if quantity > remaining:
                raise RestaurantPostingError(
                    f"الكمية المرتجعة من «{line.description or line.menu_item_id}» أكبر من المتبقي ({remaining})."
                )
            if quantity == remaining:
                # البند خلص: الباقي الفعلي من مبالغه المخزَّنة، فالمرتجعات
                # المتتابعة تجمع بالضبط ما رُحّل للبند.
                done_subtotal, done_tax = refunded_before.get(line.pk, (ZERO, ZERO))
                line_subtotal = _money(line.line_subtotal - (done_subtotal or ZERO))
                line_tax = _money(line.line_tax - (done_tax or ZERO))
            else:
                line_subtotal = _money(quantity * (line.unit_price or ZERO))
                line_tax = _money(line_subtotal * (line.tax_rate or ZERO) / Decimal("100"))
            refund_subtotal = _money(refund_subtotal + line_subtotal)
            refund_tax = _money(refund_tax + line_tax)
            refund_lines.append((line, quantity, line_subtotal, line_tax))

    if refund_lines and all(
        (line.quantity or ZERO) - ((line.returned_quantity or ZERO) + requested.get(line.pk, ZERO)) <= 0
        for line in lines
    ):
        # هذا المرتجع يكمل الطلب: إجمالي الطلب مقرَّب من **مجموع** بنوده لا
        # من كل بند وحده، فمجموع بواقي البنود قد يختلف عنه بقرش. الفرق
        # يُحمَّل على آخر بند حتى يساوي ما رُدَّ فعلًا ما رُحّل للطلب.
        previous = order.returns.aggregate(subtotal=models.Sum("subtotal"), tax_total=models.Sum("tax_total"))
        order_subtotal = _money(order.subtotal or order.total_amount)
        order_tax = _money(order.tax_total)
        gap_subtotal = _money(order_subtotal - (previous["subtotal"] or ZERO) - refund_subtotal)
        gap_tax = _money(order_tax - (previous["tax_total"] or ZERO) - refund_tax)
        if gap_subtotal or gap_tax:
            line, quantity, line_subtotal, line_tax = refund_lines[-1]
            refund_lines[-1] = (line, quantity, _money(line_subtotal + gap_subtotal), _money(line_tax + gap_tax))
            refund_subtotal = _money(refund_subtotal + gap_subtotal)
            refund_tax = _money(refund_tax + gap_tax)

    total = _money(refund_subtotal + refund_tax)
    if total <= 0:
        raise RestaurantPostingError("المرتجع بصفر — لا قيد بلا مبلغ.")

    treasury = order.treasury_transaction.treasury_account
    revenue = default_revenue_account(order.company)
    vat = vat_account(order.company)
    # نصيب المرتجع من العمولة بنسبة قيمته من إجمالي الطلب، والمرتجع
    # المكمل يأخذ باقي العمولة الفعلي فلا يضيع قرش.
    commission_total = _money(order.commission_amount)
    commission_done = _money(order.returns.aggregate(v=models.Sum("commission_amount"))["v"] or ZERO)
    order_total = _money(order.total_amount)
    refunded_before_total = _money(order.returns.aggregate(v=models.Sum("total"))["v"] or ZERO)
    if commission_total <= 0:
        commission_refund = ZERO
    elif _money(refunded_before_total + total) >= order_total:
        commission_refund = _money(commission_total - commission_done)
    else:
        commission_refund = _money(commission_total * total / order_total) if order_total else ZERO
    counterpart_lines = []
    if refund_subtotal > 0:
        counterpart_lines.append(
            {
                "account": revenue,
                "debit": refund_subtotal,
                "credit": ZERO,
                "description": f"مرتجع طلب مطعم — طاولة {order.table_number}",
            }
        )
    if refund_tax > 0:
        counterpart_lines.append(
            {
                "account": vat,
                "debit": refund_tax,
                "credit": ZERO,
                "description": f"ضريبة مرتجع طلب مطعم — طاولة {order.table_number}",
            }
        )
    if commission_refund > 0:
        counterpart_lines.append(
            {
                "account": bank_fees_account(order.company),
                "debit": ZERO,
                "credit": commission_refund,
                "description": f"عكس عمولة مرتجع طلب مطعم — طاولة {order.table_number}",
            }
        )
    try:
        txn = post_treasury_transaction(
            company=order.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=_money(total - commission_refund),
            transaction_date=clock_today(),
            description=f"مرتجع طلب مطعم — طاولة {order.table_number}",
            counterpart_lines=counterpart_lines,
            created_by=user,
            branch=order.branch,
        )
    except (ValueError, NegativeTreasuryConfirmationRequired) as exc:
        raise RestaurantPostingError(str(exc)) from exc

    document = RestaurantOrderReturn.objects.create(
        order=order,
        return_date=clock_today(),
        subtotal=refund_subtotal,
        tax_total=refund_tax,
        total=total,
        commission_amount=commission_refund,
        reason=reason or "",
        treasury_transaction=txn,
    )
    for line, quantity, line_subtotal, line_tax in refund_lines:
        RestaurantOrderReturnLine.objects.create(
            return_document=document,
            order_line=line,
            quantity=quantity,
            subtotal=line_subtotal,
            tax_total=line_tax,
        )
        line.returned_quantity = (line.returned_quantity or ZERO) + quantity
        line.save(update_fields=["returned_quantity"])

    fully_returned = bool(lines) and all(
        (line.quantity or ZERO) - (line.returned_quantity or ZERO) <= 0
        for line in RestaurantOrderLine.objects.filter(order=order)
    )
    order.status = (
        RestaurantOrder.Status.RETURNED if (not lines or fully_returned) else RestaurantOrder.Status.PARTIALLY_RETURNED
    )
    order.save(update_fields=["status"])
    return document


@transaction.atomic
def cancel_paid_order(order: RestaurantOrder, *, reason, user=None, confirm_negative_treasury=None) -> RestaurantOrder:
    """إلغاء طلب مدفوع: عكس القبض على **نفس** خزينة الفرع، والحالة CANCELLED.

    الإلغاء بعد الدفع كان مستحيلًا بالتصميم: PAID حالة نهائية والحذف ممنوع،
    فالنقد والإيراد والضريبة يفضلوا معترف بهم بلا أي مسار عكس. هنا يُعكس
    القبض بقيد واحد (مدين 4000 + مدين 2100 / دائن الخزينة) على الخزينة التي
    دخل فيها النقد نفسها — لا خزينة أخرى ولا فرع آخر.

    الحراس:
    - سبب إلزامي: حركة نقد عكسية بلا سبب مكتوب تجعل التدقيق أعمى.
    - PAID فقط؛ أي مرتجع (جزئي أو كامل) يرفض الإلغاء — يتعامل بالمرتجع.
    - الفترة المحاسبية لتاريخ القبض مفتوحة (لا حد بالأيام): بعد الإقفال لا
      عكس، كما في أي مستند داخل فترة مقفلة.
    - إلغاء واحد فقط: الحالة CANCELLED + حركة العكس OneToOne.
    """
    reason = str(reason or "").strip()
    if not reason:
        raise RestaurantPostingError("سبب الإلغاء مطلوب — حركة نقد عكسية بلا سبب مكتوب لا تُقبل.")
    order = RestaurantOrder.objects.select_for_update(of=("self",)).select_related("company", "branch").get(pk=order.pk)
    if order.status == RestaurantOrder.Status.CANCELLED or order.cancellation_transaction_id:
        raise RestaurantPostingError("الطلب ملغى بالفعل.")
    # المرتجع أولًا: طلب عليه مرتجع حالته PARTIALLY_RETURNED/RETURNED،
    # والرسالة لازم تسمّي السبب الحقيقي (مرتجع) لا «ليس مدفوعًا».
    if order.returns.exists():
        raise RestaurantPostingError(
            "الطلب عليه مرتجع — يتعامل بالمرتجع لا بالإلغاء. أرجع باقي البنود ليصير مرتجعًا كاملًا."
        )
    if order.status != RestaurantOrder.Status.PAID:
        raise RestaurantPostingError("لا يُلغى بهذا المسار إلا طلب مدفوع — غيره يُلغى بتعديل حالته.")
    if order.treasury_transaction_id is None:
        raise RestaurantPostingError("الطلب غير مرحّل في الخزينة — لا قبض يُعكس.")
    receipt = order.treasury_transaction
    if not period_open_for(order.company, receipt.transaction_date):
        raise RestaurantPostingError(
            f"الفترة المحاسبية لتاريخ القبض ({receipt.transaction_date}) مقفلة — لا يمكن إلغاء الطلب بعد الإقفال. "
            "أعد فتح الفترة من صفحة السنوات المالية إن كان الإقفال غير مقصود."
        )
    subtotal = _money(order.subtotal or order.total_amount)
    tax = _money(order.tax_total)
    total = _money(subtotal + tax)
    if total <= 0:
        raise RestaurantPostingError("إجمالي الطلب صفر — لا قيد عكس.")
    revenue = default_revenue_account(order.company)
    vat = vat_account(order.company)
    counterpart_lines = []
    if subtotal > 0:
        counterpart_lines.append(
            {
                "account": revenue,
                "debit": subtotal,
                "credit": ZERO,
                "description": f"إلغاء طلب مطعم — طاولة {order.table_number}",
            }
        )
    if tax > 0:
        counterpart_lines.append(
            {
                "account": vat,
                "debit": tax,
                "credit": ZERO,
                "description": f"ضريبة إلغاء طلب مطعم — طاولة {order.table_number}",
            }
        )
    commission = _money(order.commission_amount)
    if commission > 0:
        counterpart_lines.append(
            {
                "account": bank_fees_account(order.company),
                "debit": ZERO,
                "credit": commission,
                "description": f"عكس عمولة إلغاء طلب مطعم — طاولة {order.table_number}",
            }
        )
    try:
        txn = post_treasury_transaction(
            company=order.company,
            treasury_account=receipt.treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=_money(total - commission),
            transaction_date=clock_today(),
            description=f"إلغاء طلب مطعم — طاولة {order.table_number}",
            counterpart_lines=counterpart_lines,
            created_by=user,
            branch=order.branch,
            confirm_negative_treasury=confirm_negative_treasury,
        )
    except (ValueError, NegativeTreasuryConfirmationRequired) as exc:
        raise RestaurantPostingError(str(exc)) from exc
    order.status = RestaurantOrder.Status.CANCELLED
    order.cancelled_at = timezone.now()
    order.cancellation_reason = reason[:500]
    order.cancellation_transaction = txn
    order.save(update_fields=["status", "cancelled_at", "cancellation_reason", "cancellation_transaction"])
    return order
