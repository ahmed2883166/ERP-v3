from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from accounting.services import (
    customer_control_account,
    post_journal,
    resolve_tree_account,
    reverse_journal,
    stock_count_variance_account,
    supplier_control_account,
)
from audit.services import log_action
from core.numbering import assign_number, assert_not_before_last_numbered
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction
from .models import Vehicle, VehicleExpense, VehicleReservation, VehicleSupplier
from core.clock import today as clock_today

CENT = Decimal("0.01")

# العربون التزام على الشركة تجاه العميل، لا ضمانًا لمقاول باطن:
# كان يُرحَّل على 2300 «محجوز ضمان مقاولي الباطن» — حساب وحدة المقاولات —
# فيختلط رصيد 2300 بين الموديولين. الجذر هنا هو نفس جذر دفعات العملاء في
# المبيعات (retail.services.DEFERRED_REVENUE_CODE = 2140)، والشركة تختار
# حسابًا فرعيًا تحته فيُحفظ على الحجز ويُستعمل في القبض والرد والتطبيق.
CUSTOMER_ADVANCE_CODE = "2140"


def deposit_account_for(company, chosen=None):
    """حساب العربون: اختيار الشركة داخل شجرة 2140، أو جذرها."""
    return resolve_tree_account(company, CUSTOMER_ADVANCE_CODE, chosen, label="عربون الحجز: ")


def vehicle_opening_stock(vehicle):
    """رصيد افتتاحي مرحّل يحمل شاسيه السيارة (سيارات ٥) أو None."""
    from retail.models import OpeningStock

    for row in OpeningStock.objects.filter(
        company=vehicle.company, branch=vehicle.branch, product=vehicle.product, status=OpeningStock.Status.POSTED
    ):
        if vehicle.chassis_number in (row.serial_numbers or []):
            return row
    return None


def vehicle_has_stock_source(vehicle) -> bool:
    """مصدر مخزون موثق: شراء مرحّل أو رصيد افتتاحي بالشاسيه."""
    if vehicle.purchase_invoice_line_id and vehicle.purchase_invoice_line.invoice.status == "POSTED":
        return True
    return vehicle_opening_stock(vehicle) is not None


def money(v):
    return Decimal(str(v or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def check(obj, company, label):
    if obj is not None and getattr(obj, "company_id", None) != company.pk:
        raise ValueError(f"{label} لا ينتمي إلى هذه الشركة.")


def scope(doc, branch_scope=None):
    if not doc.branch_id:
        raise ValueError("الفرع إلزامي.")
    if doc.branch.company_id != doc.company_id:
        raise ValueError("الفرع من شركة أخرى.")
    if branch_scope and doc.branch_id != branch_scope.pk:
        raise ValueError("خارج نطاق فرعك.")


def check_treasury_branch(treasury_account, branch, *, label="حساب الخزينة"):
    """الحساب المختار يدويًا يخص فرع المستند.

    حركة الخزينة المباشرة تتحقق من الشركة فقط (treasury.services)، فبلا هذا
    الحارس كان عربون حجز في فرع أ يُقبض في صندوق فرع ب، وسداد تمويل مبادلة
    يُدفع من صندوق فرع آخر، وفائدة قسط تُقبض في خزينة فرع غير فرع الجدول —
    نقد فرع ودفتر فرع آخر. الحساب بلا فرع (صف قديم) يبقى مقبولًا، كاتفاق
    بقية الشاشات.
    """
    if treasury_account is None or branch is None:
        return
    if treasury_account.branch_id is not None and treasury_account.branch_id != branch.pk:
        raise ValueError(f"{label} في فرع آخر — الحركة تُسجَّل في فرع المستند.")


def audit(obj, user, action, details=None):
    log_action(
        user=user,
        company=obj.company,
        action=action,
        resource_type=obj._meta.model_name,
        object_id=obj.pk,
        branch=obj.branch,
        label=getattr(obj, "display_number", str(obj)),
        details=details or {},
    )


@transaction.atomic
def get_or_create_individual_supplier(*, company, name, phone="", national_id="", user=None):
    """مورّد فرد (بائع عربية): يفضّل الموسوم كفرد، ولا يختار واحدًا عشوائيًا.

    1) مورد موسوم كفرد بنفس الاسم (ونفس التليفون لو أُدخل) → هو.
    2) بلا تليفون وأكتر من مورد بنفس الاسم → خطأ صريح بدل ربط العربية بمورد غلط.
    3) مورد واحد فقط بنفس الاسم → هو.
    4) لا شيء → سجل جديد موسوم auto_created.
    """
    from partners.models import Supplier

    name = (name or "").strip()
    if not name:
        raise ValueError("اسم بائع العربية مطلوب.")
    qs = Supplier.objects.filter(company=company, name=name)
    if phone:
        qs = qs.filter(phone=phone)
    supplier = qs.filter(cartrade_profile__is_individual=True).order_by("id").first()
    if supplier is None:
        candidates = list(qs.order_by("id")[:2])
        if len(candidates) > 1:
            raise ValueError("فيه أكتر من مورد بالاسم ده — اكتب التليفون لتحديد بائع العربية.")
        supplier = candidates[0] if candidates else None
    auto = False
    if supplier is None:
        supplier = Supplier.objects.create(company=company, name=name, phone=phone or "")
        auto = True
    profile, created = VehicleSupplier.objects.get_or_create(
        company=company,
        supplier=supplier,
        defaults={"is_individual": True, "national_id": national_id or "", "auto_created": auto},
    )
    if not created and national_id and not profile.national_id:
        profile.national_id = national_id
        profile.save(update_fields=["national_id"])
    return supplier


@transaction.atomic
def create_vehicle(
    *,
    company,
    branch,
    product=None,
    product_name=None,
    sku=None,
    chassis_number,
    make,
    model_name="",
    year=None,
    color="",
    odometer_km=0,
    engine_number="",
    sale_price_asked=0,
    notes="",
    tax_code=None,
    user=None,
    branch_scope=None,
):
    if branch_scope and branch.pk != branch_scope.pk:
        raise ValueError("خارج نطاق فرعك.")
    if product is None:
        from retail.models import Product

        if not product_name or not sku:
            raise ValueError("الصنف أو اسمه وكوده مطلوب.")
        product, _ = Product.objects.get_or_create(
            company=company,
            sku=sku,
            defaults={
                "name": product_name,
                "tracking_mode": Product.TrackingMode.SERIAL,
                "unit": "عربية",
                "tax_code": tax_code,
                "tax_rate": tax_code.rate if tax_code else Decimal("0"),
            },
        )
    check(product, company, "الصنف")
    if product.tracking_mode != "SERIAL":
        raise ValueError("صنف العربية يجب أن يكون متتبعًا بالسيريال.")
    vehicle = Vehicle(
        company=company,
        branch=branch,
        product=product,
        chassis_number=str(chassis_number).strip(),
        make=make,
        model_name=model_name,
        year=year,
        color=color,
        odometer_km=odometer_km,
        engine_number=engine_number,
        sale_price_asked=money(sale_price_asked),
        notes=notes,
        created_by=user,
    )
    vehicle.full_clean()
    vehicle.save()
    audit(vehicle, user, "create")
    return vehicle


@transaction.atomic
def receive_vehicle_purchase(
    vehicle, *, supplier, purchase_date, unit_cost, tax_code=None, tax_rate=None, user=None, branch_scope=None
):
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
    from purchasing.services import post_purchase_invoice

    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "product")
        .get(pk=vehicle.pk)
    )
    scope(v, branch_scope)
    check(supplier, v.company, "المورد")
    check(tax_code, v.company, "الكود الضريبي")
    if v.purchase_invoice_line_id:
        raise ValueError("العربية مستلمة بفاتورة شراء بالفعل.")
    if v.status in (Vehicle.Status.SOLD, Vehicle.Status.CANCELLED):
        raise ValueError("لا استلام لعربية مباعة أو ملغاة.")
    rate = tax_code.rate if tax_code else Decimal(str(tax_rate or "0"))
    invoice = PurchaseInvoice.objects.create(
        company=v.company, branch=v.branch, supplier=supplier, invoice_date=purchase_date
    )
    line = PurchaseInvoiceLine.objects.create(
        invoice=invoice,
        product=v.product,
        quantity=Decimal("1"),
        unit_cost=money(unit_cost),
        tax_rate=rate,
        tax_code=tax_code,
        serial_numbers=[v.chassis_number],
    )
    invoice = post_purchase_invoice(invoice, user=user)
    line.refresh_from_db()
    v.purchase_invoice_line = line
    if v.status != Vehicle.Status.RESERVED:
        v.status = Vehicle.Status.AVAILABLE
    v.save(update_fields=["purchase_invoice_line", "status", "updated_at"])
    audit(v, user, "post", {"purchase_invoice": invoice.number})
    return v


@transaction.atomic
def add_vehicle_expense(
    vehicle, *, kind, amount, expense_date, supplier=None, description="", user=None, branch_scope=None
):
    expense = VehicleExpense(
        company=vehicle.company,
        branch=vehicle.branch,
        vehicle=vehicle,
        kind=kind,
        amount=money(amount),
        expense_date=expense_date,
        supplier=supplier,
        description=description,
        created_by=user,
    )
    expense.full_clean()
    expense.save()
    return post_vehicle_expense(expense, user=user, branch_scope=branch_scope)


@transaction.atomic
def post_vehicle_expense(expense, user=None, branch_scope=None):
    from procurement.models import LandedCostDocument, LandedCostLine
    from procurement.services import post_landed_cost

    doc = (
        VehicleExpense.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "vehicle", "supplier")
        .get(pk=expense.pk)
    )
    scope(doc, branch_scope)
    if doc.status != doc.Status.DRAFT:
        raise ValueError("المصروف ليس مسودة.")
    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("purchase_invoice_line__invoice")
        .get(pk=doc.vehicle_id)
    )
    if v.status in (Vehicle.Status.SOLD, Vehicle.Status.CANCELLED):
        raise ValueError("لا مصروف على عربية مباعة أو ملغاة.")
    if not v.purchase_invoice_line_id or v.purchase_invoice_line.invoice.status != "POSTED":
        raise ValueError("العربية بلا فاتورة شراء مرحّلة.")
    supplier = doc.supplier or v.purchase_invoice_line.invoice.supplier
    check(supplier, doc.company, "المورد")
    assert_not_before_last_numbered(
        doc.company, VehicleExpense, "expense_date", doc.expense_date, exclude_pk=doc.pk, label="مصروف عربية"
    )
    assign_number(doc, "cartrade_expense_counter", "VEXP")
    kind_map = {VehicleExpense.Kind.TRANSPORT: LandedCostLine.Kind.FREIGHT}
    landed = LandedCostDocument.objects.create(
        company=doc.company,
        branch=doc.branch,
        purchase_invoice=v.purchase_invoice_line.invoice,
        supplier=supplier,
        document_date=doc.expense_date,
        allocation_basis=LandedCostDocument.Basis.VALUE,
        notes=doc.description,
        created_by=user,
    )
    LandedCostLine.objects.create(
        document=landed,
        kind=kind_map.get(doc.kind, LandedCostLine.Kind.OTHER),
        description=doc.description or doc.get_kind_display(),
        amount=doc.amount,
    )
    landed.total_amount = doc.amount
    landed.save(update_fields=["total_amount"])
    post_landed_cost(landed, user=user)
    doc.supplier = supplier
    doc.landed_cost_document = landed
    doc.status = doc.Status.POSTED
    doc.save()
    audit(doc, user, "post", {"amount": str(doc.amount)})
    return doc


@transaction.atomic
def reverse_vehicle_expense(expense, user=None, branch_scope=None):
    from procurement.services import reverse_landed_cost

    doc = (
        VehicleExpense.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "vehicle", "landed_cost_document")
        .get(pk=expense.pk)
    )
    scope(doc, branch_scope)
    if doc.status != doc.Status.POSTED:
        raise ValueError("لا يُعكس إلا مصروف مرحّل.")
    if doc.vehicle.status == Vehicle.Status.SOLD:
        raise ValueError("لا يُعكس مصروف عربية مباعة؛ اعكس البيع أولًا.")
    reverse_landed_cost(doc.landed_cost_document, user=user)
    doc.status = doc.Status.REVERSED
    doc.save(update_fields=["status", "updated_at"])
    audit(doc, user, "reverse")
    return doc


@transaction.atomic
def reserve_vehicle(
    vehicle,
    *,
    customer,
    deposit_amount,
    reserved_until,
    treasury_account,
    deposit_account=None,
    reserved_from=None,
    user=None,
    branch_scope=None,
):
    v = Vehicle.objects.select_for_update(of=("self",)).select_related("company", "branch").get(pk=vehicle.pk)
    scope(v, branch_scope)
    check(customer, v.company, "العميل")
    check(treasury_account, v.company, "حساب الخزينة")
    check_treasury_branch(treasury_account, v.branch)
    if v.status != Vehicle.Status.AVAILABLE:
        raise ValueError("العربية غير متاحة للحجز.")
    doc = VehicleReservation(
        company=v.company,
        branch=v.branch,
        vehicle=v,
        customer=customer,
        deposit_amount=money(deposit_amount),
        reserved_from=reserved_from,
        reserved_until=reserved_until,
        treasury_account=treasury_account,
        created_by=user,
    )
    advance = deposit_account_for(v.company, deposit_account)
    try:
        doc.full_clean()
    except DjangoValidationError as exc:
        # خطأ تحقق النموذج (تاريخ نهاية قبل البداية) يصل للشاشة كرسالة عربية لا كخطأ خادم.
        raise ValueError("؛ ".join(exc.messages)) from exc
    doc.deposit_account = advance
    doc.save()
    assign_number(doc, "cartrade_reservation_counter", "VRES")
    txn = post_treasury_transaction(
        company=v.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=doc.deposit_amount,
        transaction_date=clock_today(),
        description=f"عربون حجز عربية {v.chassis_number}",
        counterpart_account=advance,
        created_by=user,
        branch=v.branch,
        journal_source_type="cartrade_reservation",
        journal_source_id=str(doc.pk),
    )
    doc.treasury_transaction = txn
    doc.journal_entry = txn.journal_entry
    doc.save()
    v.status = Vehicle.Status.RESERVED
    v.save(update_fields=["status", "updated_at"])
    audit(doc, user, "post")
    return doc


@transaction.atomic
def cancel_reservation(reservation, user=None, branch_scope=None):
    doc = (
        VehicleReservation.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "vehicle", "treasury_account")
        .get(pk=reservation.pk)
    )
    scope(doc, branch_scope)
    if doc.status != doc.Status.ACTIVE:
        raise ValueError("لا يُلغى إلا حجز فعّال.")
    txn = post_treasury_transaction(
        company=doc.company,
        treasury_account=doc.treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=doc.deposit_amount,
        transaction_date=clock_today(),
        description=f"رد عربون حجز عربية {doc.vehicle.chassis_number}",
        counterpart_lines=[
            {
                "account": deposit_account_for(doc.company, doc.deposit_account),
                "debit": doc.deposit_amount,
                "credit": Decimal("0"),
            }
        ],
        created_by=user,
        branch=doc.branch,
        journal_source_type="cartrade_reservation_cancel",
        journal_source_id=str(doc.pk),
    )
    doc.reversal_transaction = txn
    doc.reversal_entry = txn.journal_entry
    doc.status = doc.Status.CANCELLED
    doc.save()
    doc.vehicle.status = Vehicle.Status.AVAILABLE
    doc.vehicle.save(update_fields=["status", "updated_at"])
    audit(doc, user, "cancel")
    return doc


@transaction.atomic
def cancel_vehicle(vehicle, user=None, branch_scope=None):
    """إلغاء عربية: بلا حجز فعّال وبلا شراء مرحّل — وإلا فُقد أثر الفاتورة والسيريال."""
    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "purchase_invoice_line__invoice")
        .get(pk=vehicle.pk)
    )
    scope(v, branch_scope)
    if v.status == Vehicle.Status.CANCELLED:
        raise ValueError("العربية ملغاة بالفعل.")
    if v.status == Vehicle.Status.SOLD:
        raise ValueError("العربية مباعة — لا تُلغى.")
    if v.reservations.filter(status=VehicleReservation.Status.ACTIVE).exists():
        raise ValueError("العربية محجوزة — حرّر الحجز أولًا ثم ألغِها.")
    if v.purchase_invoice_line_id and v.purchase_invoice_line.invoice.status == "POSTED":
        raise ValueError("العربية مستلمة بفاتورة شراء مرحّلة — لا تُلغى بعد الاستلام.")
    v.status = Vehicle.Status.CANCELLED
    v.save(update_fields=["status", "updated_at"])
    audit(v, user, "cancel")
    return v


@transaction.atomic
def convert_reservation_to_sale(
    reservation,
    *,
    sale_price,
    sale_date,
    payment_method="CASH",
    treasury_account=None,
    tax_code=None,
    tax_rate=None,
    user=None,
    branch_scope=None,
):
    """تحويل حجز فعّال إلى بيع: نفس خدمة البيع حتى لا يتفرّع منطق الفاتورة."""
    doc = (
        VehicleReservation.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "vehicle", "customer")
        .get(pk=reservation.pk)
    )
    scope(doc, branch_scope)
    if doc.status != doc.Status.ACTIVE:
        raise ValueError("لا يُحوّل إلا حجز فعّال.")
    vehicle = sell_vehicle(
        doc.vehicle,
        customer=doc.customer,
        sale_price=sale_price,
        sale_date=sale_date,
        payment_method=payment_method,
        treasury_account=treasury_account,
        tax_code=tax_code,
        tax_rate=tax_rate,
        user=user,
        branch_scope=branch_scope,
    )
    doc.refresh_from_db()
    if vehicle.status != Vehicle.Status.SOLD:
        raise ValueError("لم تُسجّل العربية مباعة.")
    return doc


def vehicles_on_invoice(invoice, *, for_update=False):
    """عربيات الموديول اللي سيريالاتها على فاتورة بيع — بأي مسار أُنشئت به.

    العربية تُربط بالفاتورة عبر سيريال الصنف (InvoiceLineSerial)، لا عبر
    موديول العربيات. أي فاتورة تحمل سيريال عربية لازم تمرّ من هنا.

    المطابقة بالفرع والصنف معًا: رقم سيريال متساوٍ لصنف آخر (أو فرع آخر)
    ليس العربية نفسها، فمطابقة الشاسيه وحدها كانت تخلط بيع صنف ببيع عربية.
    """
    from retail.models import InvoiceLineSerial

    chassis = set(
        InvoiceLineSerial.objects.filter(invoice_line__invoice=invoice).values_list("serial__serial_number", flat=True)
    )
    if not chassis:
        return []
    # المطابقة برقم الشاسيه داخل الشركة (فريد على مستوى الشركة)، والفرع
    # والصنف يُفحصان صراحةً بعدها — استثناؤهما من المطابقة كان يسمح ببيع
    # عربية فرع من فاتورة فرع آخر فتختلف الحسابات على مستوى الفرع.
    queryset = Vehicle.objects.filter(company=invoice.company, chassis_number__in=chassis).select_related(
        "company", "branch", "product"
    )
    if for_update:
        # قفل العربية قبل الفحص: فاتورتان متزامنتان لنفس العربية كانتا
        # تعدّيان الحارس وتطبّقان العربون مرتين.
        queryset = queryset.select_for_update()
    return list(queryset)


def assert_vehicles_sellable_on_invoice(invoice):
    """حارس بيع العربية على أي مسار ترحيل فاتورة — قبل أي خصم مخزون أو قيد.

    حارس ``sell_vehicle`` وحده لا يكفي: الفاتورة العادية تُنشأ من شاشة البيع
    على السيريال ولا تنادي أي شيء من موديول العربيات، فكانت العربية
    المحجوزة بعربون تُباع لغير حاجزها والعربية تبقى «محجوزة» والحجز فعّالًا.
    """
    for vehicle in vehicles_on_invoice(invoice, for_update=True):
        if vehicle.branch_id != invoice.branch_id:
            raise ValueError(
                f"العربية {vehicle.chassis_number} مسجّلة في فرع آخر — بِعها من فاتورة فرعها "
                "حتى تبقى حسابات الفرع مطابقة."
            )
        if vehicle.status == Vehicle.Status.SOLD:
            raise ValueError(f"العربية {vehicle.chassis_number} مباعة بالفعل — لا تُباع مرتين.")
        reservation = vehicle.reservations.select_for_update().filter(status=VehicleReservation.Status.ACTIVE).first()
        if reservation is not None and reservation.customer_id != invoice.customer_id:
            raise ValueError(
                f"العربية {vehicle.chassis_number} محجوزة لعميل آخر ({reservation.customer.name}) — "
                "ألغِ الحجز أو بِع للحاجز نفسه."
            )
        if vehicle.status not in (Vehicle.Status.AVAILABLE, Vehicle.Status.RESERVED):
            raise ValueError(f"العربية {vehicle.chassis_number} غير متاحة للبيع ({vehicle.get_status_display()}).")


def apply_reservation_deposits_to_invoice(invoice, *, user=None):
    """تطبيق عربون الحجز على فاتورة بيع العربية — مرة واحدة لكل حجز.

    الفاتورة قد تأتي من شاشة البيع العادية لا من «تحويل الحجز لبيع»، فالعربون
    يُطبَّق هنا كذلك: مدين 2140 «إيرادات مقدمة من العملاء» / دائن 1100
    «العملاء». بلا ذلك يبقى العربون التزامًا معلّقًا أبدًا والإيراد كاملًا،
    ولو حُوّل الحجز بعدها صارت للعربية فاتورتان: إيراد مزدوج بعربون معلّق.
    """
    pending = []
    for vehicle in vehicles_on_invoice(invoice, for_update=True):
        reservation = vehicle.reservations.select_for_update().filter(status=VehicleReservation.Status.ACTIVE).first()
        if reservation is None:
            _mark_vehicle_sold_on_invoice(vehicle, invoice)
            continue
        if reservation.deposit_application_entry_id:
            # العربون مطبَّق خلاص (تحويل حجز) — يتبقى ربط الحجز بالفاتورة
            # والعربية بها، لا تركه فعّالًا على عربية مباعة.
            reservation.sale_invoice = invoice
            reservation.status = VehicleReservation.Status.CONVERTED
            reservation.save(update_fields=["sale_invoice", "status", "updated_at"])
            _mark_vehicle_sold_on_invoice(vehicle, invoice)
            continue
        pending.append((vehicle, reservation))
    # سقف العربون تراكمي على مستوى الفاتورة لا لكل عربية: فاتورة فيها
    # عربيتان بعربون ٦٠٠٬٠٠٠ لكل منهما وقيمتها ١٬٠٠٠٬٠٠٠ كانت تمرّ فتجعل
    # 1100 دائنًا ٢٠٠٬٠٠٠ — عربون أكبر من قيمة ما بِيع.
    if sum((money(reservation.deposit_amount) for _vehicle, reservation in pending), Decimal("0")) > invoice.total:
        raise ValueError("إجمالي عربون الحجز أكبر من إجمالي البيع.")
    for vehicle, reservation in pending:
        deposit = money(reservation.deposit_amount)
        reservation.deposit_application_entry = post_journal(
            company=vehicle.company,
            entry_date=invoice.invoice_date,
            description=f"تطبيق عربون حجز عربية {vehicle.chassis_number}",
            lines=[
                {
                    "account": deposit_account_for(vehicle.company, reservation.deposit_account),
                    "debit": deposit,
                    "credit": Decimal("0"),
                },
                {"account": customer_control_account(vehicle.company), "debit": Decimal("0"), "credit": deposit},
            ],
            source_type="cartrade_reservation_apply",
            source_id=str(reservation.pk),
            created_by=user,
            branch=vehicle.branch,
        )
        reservation.sale_invoice = invoice
        reservation.status = VehicleReservation.Status.CONVERTED
        reservation.save(update_fields=["deposit_application_entry", "sale_invoice", "status", "updated_at"])
        _mark_vehicle_sold_on_invoice(vehicle, invoice)


def _mark_vehicle_sold_on_invoice(vehicle, invoice):
    """ربط العربية ببند فاتورتها ووسمها مباعة — بيع من أي مسار يُسجَّل هنا."""
    from retail.models import InvoiceLineSerial

    if vehicle.status == Vehicle.Status.SOLD and vehicle.sale_invoice_line_id:
        return
    line_serial = (
        InvoiceLineSerial.objects.filter(invoice_line__invoice=invoice, serial__serial_number=vehicle.chassis_number)
        .select_related("invoice_line")
        .first()
    )
    vehicle.status = Vehicle.Status.SOLD
    if line_serial is not None:
        vehicle.sale_invoice_line = line_serial.invoice_line
    vehicle.save(update_fields=["sale_invoice_line", "status", "updated_at"])


def release_reservations_for_invoice(invoice, *, user=None):
    """عكس بيع عربية: يُرجع الحجز فعّالًا والعربية محجوزة ويُلغي تطبيق العربون.

    بلا ذلك يبقى العكس على مستوى الفاتورة فقط: العربية SOLD والحجز CONVERTED
    وقيد تطبيق العربون قائمًا — فيبقى 2140/1100 بآثار بيع ملغى، والعربية لا
    تُباع مرة أخرى أبدًا.
    """
    for vehicle in vehicles_on_invoice(invoice, for_update=True):
        reservation = vehicle.reservations.select_for_update().filter(sale_invoice=invoice).order_by("-id").first()
        if reservation is not None:
            if reservation.deposit_application_entry_id:
                reverse_journal(reservation.deposit_application_entry, created_by=user)
                reservation.deposit_application_entry = None
            reservation.sale_invoice = None
            reservation.status = VehicleReservation.Status.ACTIVE
            reservation.save(update_fields=["deposit_application_entry", "sale_invoice", "status", "updated_at"])
        vehicle.sale_invoice_line = None
        vehicle.status = Vehicle.Status.RESERVED if reservation is not None else Vehicle.Status.AVAILABLE
        vehicle.save(update_fields=["sale_invoice_line", "status", "updated_at"])


def expired_reservations(company, branch=None):
    qs = VehicleReservation.objects.filter(
        company=company, status=VehicleReservation.Status.ACTIVE, reserved_until__lt=clock_today()
    )
    return qs.filter(branch=branch) if branch else qs


@transaction.atomic
def sell_vehicle(
    vehicle,
    *,
    customer,
    sale_price,
    sale_date,
    payment_method="CASH",
    treasury_account=None,
    tax_code=None,
    tax_rate=None,
    user=None,
    branch_scope=None,
):
    from retail.models import InvoiceLineSerial, ProductSerial, SalesInvoice, SalesInvoiceLine
    from retail.services import create_customer_receipt, post_sales_invoice

    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "product", "purchase_invoice_line__invoice")
        .get(pk=vehicle.pk)
    )
    scope(v, branch_scope)
    check(customer, v.company, "العميل")
    check(tax_code, v.company, "الكود الضريبي")
    check(treasury_account, v.company, "حساب الخزينة")
    reservation = v.reservations.filter(status=VehicleReservation.Status.ACTIVE).select_for_update().first()
    deposit = Decimal("0")
    if reservation:
        if reservation.customer_id != customer.pk:
            raise ValueError("العربية محجوزة لعميل آخر؛ ألغِ الحجز أولًا.")
        deposit = money(reservation.deposit_amount)
    elif v.status != Vehicle.Status.AVAILABLE:
        raise ValueError("العربية غير متاحة للبيع.")
    if not vehicle_has_stock_source(v):
        raise ValueError("العربية بلا شراء مرحّل ولا رصيد افتتاحي موثق بشاسيهها.")
    method = str(payment_method).upper()
    invoice_method = (
        SalesInvoice.PaymentMethod.CREDIT
        if method in ("CREDIT", "CHEQUES") or reservation
        else SalesInvoice.PaymentMethod.CASH
    )
    if invoice_method == SalesInvoice.PaymentMethod.CASH and not treasury_account:
        raise ValueError("حساب الخزينة مطلوب للبيع النقدي.")
    rate = tax_code.rate if tax_code else Decimal(str(tax_rate if tax_rate is not None else v.product.tax_rate))
    invoice = SalesInvoice.objects.create(
        company=v.company,
        branch=v.branch,
        customer=customer,
        invoice_date=sale_date,
        payment_method=invoice_method,
        treasury_account=treasury_account if invoice_method == SalesInvoice.PaymentMethod.CASH else None,
    )
    line = SalesInvoiceLine.objects.create(
        invoice=invoice,
        product=v.product,
        quantity=Decimal("1"),
        unit_price=money(sale_price),
        tax_rate=rate,
        tax_code=tax_code,
        description=f"عربية {v.chassis_number}",
    )
    serial = ProductSerial.objects.get(
        company=v.company, serial_number=v.chassis_number, product=v.product, branch=v.branch
    )
    InvoiceLineSerial.objects.create(invoice_line=line, serial=serial)
    invoice = post_sales_invoice(invoice, created_by=user)
    line.refresh_from_db()
    invoice.refresh_from_db()
    if reservation:
        # ترحيل الفاتورة نفسه بيطبّق العربون (apply_reservation_deposits_to_invoice)
        # لأن المسار مشترك مع شاشة البيع العادية — فلا نطبّقه مرتين.
        reservation.refresh_from_db()
    if reservation and not reservation.deposit_application_entry_id:
        if deposit > invoice.total:
            raise ValueError("العربون أكبر من إجمالي البيع.")
        reservation.deposit_application_entry = post_journal(
            company=v.company,
            entry_date=sale_date,
            description=f"تطبيق عربون حجز عربية {v.chassis_number}",
            lines=[
                {
                    "account": deposit_account_for(v.company, reservation.deposit_account),
                    "debit": deposit,
                    "credit": Decimal("0"),
                },
                {"account": customer_control_account(v.company), "debit": Decimal("0"), "credit": deposit},
            ],
            source_type="cartrade_reservation_apply",
            source_id=str(reservation.pk),
            created_by=user,
            branch=v.branch,
        )
        reservation.status = VehicleReservation.Status.CONVERTED
        reservation.sale_invoice = invoice
        reservation.save(update_fields=["deposit_application_entry", "sale_invoice", "status", "updated_at"])
    if reservation:
        # الباقي يُحصَّل سواء طبّقنا العربون هنا أو طبّقه ترحيل الفاتورة نفسه.
        remainder = money(invoice.total - deposit)
        if method == "CASH" and remainder > 0:
            if not treasury_account:
                raise ValueError("حساب الخزينة مطلوب لتحصيل باقي البيع.")
            create_customer_receipt(
                company=v.company,
                branch=v.branch,
                customer=customer,
                treasury_account=treasury_account,
                amount=remainder,
                receipt_date=sale_date,
                # التخصيص يُتحقق بمعرّفات الفواتير لا بكائناتها (_validate_allocations).
                allocations=[{"invoice": invoice.pk, "amount": remainder}],
                created_by=user,
            )
    v.sale_invoice_line = line
    v.status = Vehicle.Status.SOLD
    v.save(update_fields=["sale_invoice_line", "status", "updated_at"])
    audit(v, user, "post", {"sale_invoice": invoice.number})
    return v


@transaction.atomic
def write_off_damaged_vehicle(vehicle, *, reason, write_off_date=None, user=None, branch_scope=None):
    """شطب عربية تالفة: تخرج من المخزون بقيد خسارة، وسيريالها يصير «تالف».

    قبل هذا المسار لم يكن للسيارة التالفة أي طريق: التسوية الكمية ترفض
    الأصناف المتتبعة بالسيريال، و`Vehicle` حالاتها بلا «تالفة»، فيبقى
    السيريال AVAILABLE في المخزون والرصيد والتقييم بلا شطب ولا مصروف
    (CAR-4). الشطب هنا:

    - يصرف طبقة السيريال نفسه (تكلفة بعينها) بحركة DAMAGE، فتخرج من
      الكمية والقيمة الدفترية معًا؛
    - يُرحّل قيدًا: مدين 5200 «خسائر جرد وتلف» / دائن حساب مخزون الصنف
      بنفس القيمة المرحّلة على 1200 — فلا يبقى المخزون مقيَّمًا ببضاعة تالفة؛
    - يحوّل السيريال إلى DAMAGED فلا يُباع ولا يُحجز، والعربية إلى DAMAGED؛
    - سبب مكتوب إلزامي: شطب مخزون بلا سبب يجعل التدقيق أعمى.

    لا شطب لعربية محجوزة (حرّر الحجز أولًا) ولا مباعة ولا ملغاة ولا مشطوبة.
    """
    from accounting.services import post_journal
    from retail.accounts import ProductAccountResolver
    from retail.costing import consume_stock_detail
    from retail.models import ProductSerial, StockMovement

    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب شطب العربية مطلوب — شطب مخزون بلا سبب مكتوب لا يُقبل.")
    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "product", "purchase_invoice_line__invoice")
        .get(pk=vehicle.pk)
    )
    scope(v, branch_scope)
    if v.status == Vehicle.Status.DAMAGED:
        raise ValueError("العربية مشطوبة بالفعل.")
    if v.status == Vehicle.Status.SOLD:
        raise ValueError("العربية مباعة — اعكس البيع أولًا ثم اشطب.")
    if v.status == Vehicle.Status.CANCELLED:
        raise ValueError("العربية ملغاة — لا شطب لها.")
    if v.status == Vehicle.Status.RESERVED or v.reservations.filter(status=VehicleReservation.Status.ACTIVE).exists():
        # حالة «محجوزة» بلا حجز فعّال (حجز اتلغى أو انتهى بلا تحديث الحالة)
        # كانت تعدّي الشطب: عربية محجوزة عملاء بيشوفوها تتشطب.
        raise ValueError("العربية محجوزة — حرّر الحجز أولًا ثم اشطبها.")
    if not vehicle_has_stock_source(v):
        raise ValueError("العربية بلا شراء مرحّل ولا رصيد افتتاحي موثق — لا شيء يُشطب.")
    serial = (
        ProductSerial.objects.select_for_update()
        .filter(company=v.company, branch=v.branch, product=v.product, serial_number=v.chassis_number)
        .first()
    )
    if serial is None:
        raise ValueError("سيريال العربية غير موجود في المخزون — راجع استلامها.")
    if serial.status == ProductSerial.Status.DAMAGED:
        raise ValueError("سيريال العربية مشطوب بالفعل.")
    if serial.status != ProductSerial.Status.AVAILABLE:
        raise ValueError(f"سيريال العربية حالته «{serial.get_status_display()}» — لا يُشطب.")
    write_off_date = write_off_date or clock_today()
    # طبقة موسومة للسيريال نفسه: بلا هذا الفحص كان السيريال القديم (قبل ربط
    # الطبقات بالسيريال) يدخل FIFO غير الموسوم فيتحمّل 5200/1200 بتكلفة
    # عربية أخرى — خسارة على غير الحقيقة.
    from retail.models import StockCostLayer

    if not StockCostLayer.objects.filter(serial=serial, quantity__gt=0).exists():
        raise ValueError(
            "سيريال العربية بلا طبقة تكلفة موسومة — الشطب كان هياخد تكلفة طبقة عربية أخرى. "
            "لو العربية مستلمة قبل ربط الطبقات بالسيريال شغّل الأمر: "
            "python manage.py backfill_vehicle_cost_layers — يربط طبقة كل عربية بسيريالها، ثم أعد المحاولة."
        )
    value, breakdown = consume_stock_detail(
        company=v.company,
        branch=v.branch,
        product=v.product,
        quantity=Decimal("1"),
        kind=StockMovement.Kind.DAMAGE,
        source_type="cartrade_vehicle_writeoff",
        source_id=str(v.pk),
        created_by=user,
        # تكلفة بعينها: طبقة هذا السيريال وحده.
        serials=[serial],
        movement_date=write_off_date,
    )
    value = money(value)
    entry = None
    if value <= 0:
        # قيمة صفر أو سالبة = طبقة بلا قيمة أو بيانات فاسدة: الشطب بلا قيد
        # يُخرج المخزون بلا خسارة مسجّلة (أو بربح وهمي).
        raise ValueError("تكلفة شطب العربية صفر أو سالبة — راجع طبقات تكلفة الصنف قبل الشطب.")
    if value > 0:
        resolver = ProductAccountResolver(v.company)
        entry = post_journal(
            company=v.company,
            entry_date=write_off_date,
            description=f"شطب عربية تالفة {v.chassis_number} — {reason[:200]}",
            lines=[
                {"account": stock_count_variance_account(v.company), "debit": value, "credit": Decimal("0")},
                *resolver.lines([(v.product, value)], field="inventory_account", side="credit"),
            ],
            source_type="cartrade_vehicle_writeoff",
            source_id=str(v.pk),
            created_by=user,
            branch=v.branch,
        )
    serial.status = ProductSerial.Status.DAMAGED
    serial.save(update_fields=["status"])
    v.status = Vehicle.Status.DAMAGED
    v.save(update_fields=["status", "updated_at"])
    audit(v, user, "write_off", {"reason": reason[:500], "value": str(value), "breakdown": breakdown})
    return v, value, entry


@transaction.atomic
def reverse_write_off_damaged_vehicle(vehicle, *, reason="", user=None, branch_scope=None):
    """عكس شطب عربية تالفة: السيارة تعود متاحة والمخزون والقيد يرجعان.

    الشطب كان بلا أي طريق للتصحيح: شطبة بالخطأ كانت تُخرج العربية من
    المخزون بقيد خسارة 5200 لا رجعة فيه من البرنامج. العكس:

    - يقرأ قيمة الشطب من قيده المرحّل (مدين 5200) لا من قيمة اليوم؛
    - يعيد طبقة تكلفة بسيريال العربية بالقيمة نفسها (quantity +1 وbook_value + القيمة)؛
    - يعكس قيد الشطب، ويعيد السيريال والعربية إلى «متاحة»؛
    - بسبب مكتوب إلزامي وتدقيق، وبصلاحية عكس لا صلاحية ترحيل.
    """
    from accounting.models import JournalEntry
    from accounting.services import reverse_journal
    from retail.costing import receive_stock
    from retail.models import ProductSerial, StockMovement

    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب عكس الشطب مطلوب — عكس بلا سبب مكتوب لا يُقبل.")
    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "product")
        .get(pk=vehicle.pk)
    )
    scope(v, branch_scope)
    if v.status != Vehicle.Status.DAMAGED:
        raise ValueError("العربية ليست مشطوبة — لا شطب يُعكس.")
    serial = (
        ProductSerial.objects.select_for_update()
        .filter(company=v.company, branch=v.branch, product=v.product, serial_number=v.chassis_number)
        .first()
    )
    if serial is None or serial.status != ProductSerial.Status.DAMAGED:
        raise ValueError("سيريال العربية ليس مشطوبًا — راجع حالته قبل عكس الشطب.")
    entry = (
        JournalEntry.objects.select_for_update()
        .filter(
            company=v.company,
            source_type="cartrade_vehicle_writeoff",
            source_id=str(v.pk),
            status=JournalEntry.Status.POSTED,
        )
        .order_by("-id")
        .first()
    )
    if entry is None:
        raise ValueError("لا يوجد قيد شطب مرحّل لهذه العربية — لا شيء يُعكس.")
    # بند ١١ (مسح الموديولات): قيمة الشطب = مدين سطر مصروف الشطب (5200)
    # وحده. كان مجموع كل مدين في القيد، فأي سطر مدين إضافي (تسوية، فرق
    # تكلفة) يضخّم قيمة العربية العائدة للمخزون.

    write_off_account_id = stock_count_variance_account(v.company).pk
    value = sum(
        (line.debit for line in entry.lines.all() if line.account_id == write_off_account_id),
        Decimal("0"),
    )
    value = money(value)
    if value <= 0:
        raise ValueError(
            "قيد الشطب لا يحمل مدينًا على حساب مصروف الشطب (5200) — راجع القيد قبل العكس؛ "
            "لا تُقدَّر قيمة العربية من مجموع مدين القيد."
        )
    reversal_date = clock_today()
    receive_stock(
        company=v.company,
        branch=v.branch,
        product=v.product,
        quantity=Decimal("1"),
        unit_cost=value,
        kind=StockMovement.Kind.ADJUSTMENT_GAIN,
        source_type="cartrade_vehicle_writeoff_reversal",
        source_id=str(v.pk),
        created_by=user,
        serial=serial,
        movement_date=reversal_date,
    )
    reverse_journal(entry, created_by=user)
    serial.status = ProductSerial.Status.AVAILABLE
    serial.save(update_fields=["status"])
    v.status = Vehicle.Status.AVAILABLE
    v.save(update_fields=["status", "updated_at"])
    audit(v, user, "reverse_write_off", {"reason": reason[:500], "value": str(value)})
    return v, value


@transaction.atomic
def reverse_vehicle_sale(vehicle, user=None, branch_scope=None):
    from retail.services import reverse_sales_invoice

    v = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "sale_invoice_line__invoice")
        .get(pk=vehicle.pk)
    )
    scope(v, branch_scope)
    if v.status != Vehicle.Status.SOLD or not v.sale_invoice_line_id:
        raise ValueError("العربية ليست مباعة بفاتورة مرتبطة.")
    invoice = v.sale_invoice_line.invoice
    # reverse_sales_invoice itself refuses posted receipts/returns.
    reverse_sales_invoice(invoice, created_by=user, reason="عكس بيع عربية")
    # عكس الفاتورة نفسه أعاد الحجز فعّالًا والعربية محجوزة
    # (release_reservations_for_invoice) — لا نعيد العكس مرة ثانية هنا.
    v.refresh_from_db()
    if v.status != Vehicle.Status.SOLD:
        audit(v, user, "reverse")
        return v
    reservation = v.reservations.filter(status=VehicleReservation.Status.CONVERTED).order_by("-id").first()
    if reservation and reservation.deposit_application_entry_id:
        reverse_journal(reservation.deposit_application_entry, created_by=user)
        reservation.deposit_application_entry = None
        reservation.sale_invoice = None
        reservation.status = VehicleReservation.Status.ACTIVE
        reservation.save(update_fields=["deposit_application_entry", "sale_invoice", "status", "updated_at"])
        v.status = Vehicle.Status.RESERVED
    else:
        v.status = Vehicle.Status.AVAILABLE
    v.sale_invoice_line = None
    v.save(update_fields=["sale_invoice_line", "status", "updated_at"])
    audit(v, user, "reverse")
    return v


def _to_company_currency(invoice, amount):
    """مبلغ بند بعملة الفاتورة محوَّل للعملة الأساسية بسعر الترحيل."""
    from currency.services import posted_invoice_exchange_rate

    if invoice is None or amount is None:
        return money(amount or Decimal("0"))
    if invoice.currency_id is None or invoice.currency_id == invoice.company.currency_id:
        return money(amount)
    return money(Decimal(str(amount)) * posted_invoice_exchange_rate(invoice))


@transaction.atomic
def backfill_vehicle_cost_layers(*, company=None, dry_run=False):
    """ربط طبقات تكلفة العربيات المستلمة قبل CAR-1 بسيريالاتها — لمرة واحدة.

    هجرة 0060 أضافت العمود `StockCostLayer.serial` فقط: كل عربية استُلمت
    قبل الإصلاح طبقتها بلا سيريال، فصرفها يمشي FIFO على مستوى الصنف (الموديل)
    وتتحمّل تكلفة عربية أخرى — نفس عيب CAR-1 على البيانات القائمة، والأرقام
    التاريخية تفضل غلطًا حتى لو الكود الجديد سليم.

    المطابقة بدليل المستند لا بالتخمين: الطبقة تُنسب لبند فاتورة الشراء الذي
    أنشأها (`source_type="purchase_invoice_line"` و`source_id` = رقم البند)،
    والعربية تُنسب لبندها (`Vehicle.purchase_invoice_line`). البند الواحد كل
    وحداته بنفس تكلفة الوحدة، فترتيب الوحدات على السيريالات لا يغيّر أي رقم.

    التقسيم نفسه يتم بدالة الاستلام `bind_received_layers_to_serials` — لا
    نسخة ثانية من المنطق ([[erp-v3-work]]: لا تكرار).

    ما لا يُطابق لا يُخمَّن: يُرجع في `unmatched` بالسبب ليُراجع بالعين.
    آمن عند إعادة التشغيل: العربية المربوطة تُعدّ `already` ولا تُمسّ.
    """
    from retail.costing import bind_received_layers_to_serials
    from retail.models import ProductSerial, StockCostLayer

    def row(vehicle, reason=None):
        return {
            "vehicle_id": vehicle.pk,
            "chassis_number": vehicle.chassis_number,
            "company_id": vehicle.company_id,
            "branch_id": vehicle.branch_id,
            "purchase_invoice_line_id": vehicle.purchase_invoice_line_id,
            "reason": reason,
        }

    qs = Vehicle.objects.select_related("company", "branch", "product", "purchase_invoice_line__invoice")
    if company is not None:
        qs = qs.filter(company=company)
    result = {
        "dry_run": bool(dry_run),
        "bound": [],
        "already": [],
        "no_purchase": [],
        "not_in_stock": [],
        "not_serial_tracked": [],
        "unmatched": [],
    }
    groups = {}
    for v in qs.order_by("company_id", "purchase_invoice_line_id", "id"):
        line = v.purchase_invoice_line if v.purchase_invoice_line_id else None
        if line is None or line.invoice.status != "POSTED":
            # عربية لم تُستلم بفاتورة شراء مرحّلة: لا طبقة لها أصلًا، فلا شيء يُربط.
            result["no_purchase"].append(row(v, "بلا شراء مرحّل — لا طبقة تكلفة لها"))
            continue
        serial = ProductSerial.objects.filter(
            company_id=v.company_id,
            branch_id=v.branch_id,
            product_id=v.product_id,
            serial_number=v.chassis_number,
        ).first()
        if serial is None:
            result["unmatched"].append(row(v, "سيريال العربية غير موجود في المخزون"))
            continue
        if StockCostLayer.objects.filter(serial=serial, quantity__gt=0).exists():
            result["already"].append(row(v, "الطبقة مربوطة بسيريالها بالفعل"))
            continue
        if serial.status != ProductSerial.Status.AVAILABLE:
            # خرجت من المخزون (مباعة/مرتجعة/تالفة): طبقتها استُهلكت أو شُطبت،
            # ولا يُعاد ربط طبقة عربية أخرى بها.
            result["not_in_stock"].append(row(v, f"السيريال حالته «{serial.get_status_display()}» — خارج المخزون"))
            continue
        groups.setdefault((v.purchase_invoice_line_id, v.product_id, v.branch_id), []).append((v, serial))

    for (line_id, product_id, branch_id), items in groups.items():
        layers = list(
            StockCostLayer.objects.select_for_update().filter(
                source_type="purchase_invoice_line",
                source_id=str(line_id),
                product_id=product_id,
                branch_id=branch_id,
                quantity__gt=0,
            )
        )
        if not layers:
            for v, _serial in items:
                result["unmatched"].append(row(v, "لا طبقة استلام على بند الشراء — راجع استلامها"))
            continue
        if any(layer.serial_id for layer in layers):
            # بند مختلط: بعض طبقاته مربوطة. إعادة التقسيم كانت ستفكّ ربطها،
            # فلا تُلمس — تُعرض للمراجعة.
            for v, _serial in items:
                result["unmatched"].append(row(v, "طبقات البند مربوطة جزئيًا — راجعها بالعين"))
            continue
        total_quantity = sum((layer.quantity for layer in layers), Decimal("0"))
        if total_quantity != Decimal(len(items)):
            for v, _serial in items:
                result["unmatched"].append(
                    row(
                        v,
                        f"كمية طبقات البند {total_quantity} لا تساوي عدد العربيات غير المربوطة {len(items)}",
                    )
                )
            continue
        if dry_run:
            for v, _serial in items:
                result["bound"].append(row(v, "سيُربط (تجربة بلا كتابة)"))
            continue
        bound_count = bind_received_layers_to_serials(
            company=items[0][0].company,
            branch=items[0][0].branch,
            product=items[0][0].product,
            serial_numbers=[v.chassis_number for v, _serial in items],
            source_type="purchase_invoice_line",
            source_id=str(line_id),
            warehouse=layers[0].warehouse,
        )
        if bound_count:
            for v, _serial in items:
                result["bound"].append(row(v, "رُبطت طبقتها بسيريالها"))
        else:
            for v, _serial in items:
                result["unmatched"].append(row(v, "تعذّر ربط الطبقات — راجعها بالعين"))

    # الرصيد الافتتاحي: عربية داخلة برصيد افتتاحي مالهاش صف Vehicle خالص
    # (Vehicle مربوط ببند شراء)، فتمريرة الشراء فوق لا تراها. تُربط هنا بنفس
    # دالة الاستلام، بدليل بند الافتتاح نفسه: `OpeningStock.serial_numbers`
    # هي قائمة السيريالات اللي دخلت بالرصيد.
    from retail.models import OpeningStock

    def opening_row(entry, number, reason):
        return {
            "vehicle_id": None,
            "chassis_number": number,
            "company_id": entry.company_id,
            "branch_id": entry.branch_id,
            "purchase_invoice_line_id": None,
            "opening_stock_id": entry.pk,
            "reason": reason,
        }

    opening_layers = StockCostLayer.objects.select_for_update().filter(
        source_type="opening_stock", serial__isnull=True, quantity__gt=0
    )
    if company is not None:
        opening_layers = opening_layers.filter(company=company)
    opening_groups = {}
    for layer in opening_layers:
        opening_groups.setdefault((layer.source_id, layer.product_id, layer.branch_id), []).append(layer)
    for (entry_id, product_id, branch_id), layers in opening_groups.items():
        entry = OpeningStock.objects.filter(pk=entry_id).first() if str(entry_id).isdigit() else None
        if entry is None:
            for layer in layers:
                result["unmatched"].append(
                    {
                        "vehicle_id": None,
                        "chassis_number": "",
                        "company_id": layers[0].company_id,
                        "branch_id": branch_id,
                        "purchase_invoice_line_id": None,
                        "opening_stock_id": entry_id,
                        "reason": "طبقة افتتاحي بلا بند افتتاح مطابق — راجعها بالعين",
                    }
                )
            continue
        numbers = [str(number).strip() for number in (entry.serial_numbers or []) if str(number).strip()]
        if not numbers:
            # صنف غير متتبَّع بالسيريال (أو تشغيلي): الافتتاحي ما بيدخلش سيريالات،
            # فمالوش طبقات تُوسم. مش «محتاج مراجعة» — لو دخل التقرير ده هيدفن
            # الحالات الحقيقية تحت عشرات سطور فارغة.
            result["not_serial_tracked"].append(
                {
                    "vehicle_id": None,
                    "chassis_number": "",
                    "company_id": entry.company_id,
                    "branch_id": entry.branch_id,
                    "purchase_invoice_line_id": None,
                    "opening_stock_id": entry.pk,
                    "reason": "رصيد افتتاحي لصنف غير متتبَّع بالسيريال — لا يحتاج ربط",
                }
            )
            continue
        serials = {
            serial.serial_number: serial
            for serial in ProductSerial.objects.filter(
                company_id=entry.company_id,
                branch_id=entry.branch_id,
                product_id=product_id,
                serial_number__in=numbers,
            )
        }
        if len(serials) != len(numbers):
            missing = [number for number in numbers if number not in serials]
            for number in missing or [""]:
                result["unmatched"].append(
                    opening_row(entry, number, "سيريالات بند الافتتاح غير موجودة في المخزون — راجعها بالعين")
                )
            continue
        free = [
            number
            for number in numbers
            if serials[number].status == ProductSerial.Status.AVAILABLE
            and not StockCostLayer.objects.filter(serial=serials[number], quantity__gt=0).exists()
        ]
        total_quantity = sum((layer.quantity for layer in layers), Decimal("0"))
        # حارس البند المختلط — نفس حارس مسار فواتير الشراء (سطر ٩٧٩):
        # `bind_received_layers_to_serials` تحذف طبقات المصدر وتعيد إنشاءها
        # (costing.py:1024)، فهي بتمسّ **كل** طبقات البند لا غير الموسومة فقط.
        # لو بعضها مربوط بسيريال (داتا تاريخية غير متسقة) ومجموع الكميات
        # يصادف عدد السيريالات الحرة، الربط كان هيعيد تقسيمها ويحذف طبقة
        # مربوطة من سيريالها. فلا تُلمس: تُعرض للمراجعة.
        if StockCostLayer.objects.filter(
            source_type="opening_stock", source_id=str(entry.pk), quantity__gt=0, serial__isnull=False
        ).exists():
            for number in free or [""]:
                result["unmatched"].append(
                    opening_row(entry, number, "طبقات بند الافتتاح مربوطة جزئيًا — راجعها بالعين")
                )
            continue
        if total_quantity != Decimal(len(free)):
            for number in free or [""]:
                result["unmatched"].append(
                    opening_row(
                        entry,
                        number,
                        f"كمية طبقات الافتتاحي {total_quantity} لا تساوي عدد السيريالات غير المربوطة {len(free)}",
                    )
                )
            continue
        if dry_run:
            for number in free:
                result["bound"].append(opening_row(entry, number, "سيُربط (تجربة بلا كتابة)"))
            continue
        bound_count = bind_received_layers_to_serials(
            company=entry.company,
            branch=entry.branch,
            product=entry.product,
            serial_numbers=free,
            source_type="opening_stock",
            source_id=str(entry.pk),
            warehouse=layers[0].warehouse,
        )
        if bound_count:
            for number in free:
                result["bound"].append(opening_row(entry, number, "رُبطت طبقتها بسيريالها"))
        else:
            for number in free:
                result["unmatched"].append(opening_row(entry, number, "تعذّر ربط الطبقات — راجعها بالعين"))
    return result


def vehicle_profitability(company, branch=None, date_from=None, date_to=None):
    if date_from and date_to and str(date_from) > str(date_to):
        from django.core.exceptions import ValidationError

        raise ValidationError(f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}.")
    qs = (
        Vehicle.objects.filter(company=company)
        .select_related("purchase_invoice_line__invoice", "sale_invoice_line__invoice")
        .prefetch_related("sale_invoice_line__invoice__lines")
    )
    if branch:
        qs = qs.filter(branch=branch)
    # شطب التالف: خسارة 5200 من قيد الشطب نفسه، بتاريخه — سيارة مشطوبة
    # كانت تظهر بتكلفة كاملة وربح صفر فلا تدخل خسارتها مجموع الربح.
    from accounting.models import JournalEntry
    from accounting.services import linked_account_code

    writeoffs = {}
    for entry in JournalEntry.objects.filter(
        company=company, source_type="cartrade_vehicle_writeoff", status__in=("POSTED", "REVERSED")
    ).prefetch_related("lines__account"):
        # كود فروق الجرد من ربط الشركة، لا 5200 المحفور: شركة بدليل مخصص
        # قد ترحّل الفروق على كود آخر، فيقرأ التقرير صفرًا بلا سبب ظاهر.
        variance_code = linked_account_code(company, "stock_count_variance_account", "5200")
        amount = sum(
            (line.debit - line.credit for line in entry.lines.all() if line.account.code == variance_code),
            Decimal("0"),
        )
        if entry.source_id and str(entry.source_id).isdigit():
            writeoffs[int(entry.source_id)] = (entry.entry_date, money(amount))
    rows = []
    for v in qs:
        sale = v.sale_invoice_line
        # فاتورة مسودة/معكوسة ليست بيعًا: بلا فلتر حالة كانت السيارة
        # تظهر مباعة بربح قبل ترحيل فاتورتها أو بعد عكسها.
        if sale is not None and sale.invoice.status != "POSTED":
            sale = None
        sale_date = sale.invoice.invoice_date if sale else None
        damaged = v.status == Vehicle.Status.DAMAGED
        writeoff_date, writeoff_amount = writeoffs.get(v.pk, (None, None))
        event_date = writeoff_date if damaged else sale_date
        if date_from and (not event_date or str(event_date) < str(date_from)):
            continue
        if date_to and (not event_date or str(event_date) > str(date_to)):
            continue
        purchase = _to_company_currency(
            v.purchase_invoice_line.invoice if v.purchase_invoice_line_id else None, v.purchase_cost
        )
        landed = money(v.landed_cost_total)
        total = money(purchase + landed)
        # بند ٢٣٥: إجمالي البند بعملة الفاتورة، وتكلفة السيارة بالأساسي.
        # طرحهما كما هما كان يعطي ربحًا −68,000 لمبيعات بعملة أجنبية بدل
        # 20,000؛ التحويل بسعر ترحيل الفاتورة (لا بسعر اليوم).
        sale_invoice = sale.invoice if sale else None
        gross_price = _to_company_currency(sale_invoice, sale.line_total) if sale else Decimal("0.00")
        # خصم المستند يُوزَّع على بنوده بنسبة إجمالي البند: بند 100,000
        # وخصم 10,000 وتكلفة 70,000 كان يعرض ربح 30,000 والدفتر 20,000.
        # discount_total مخزَّن بالأساسي فلا يُضرب في سعر الصرف، ونسبة
        # البند من مجموع البنود بلا عملة فتصح بعملة أجنبية أيضًا (قسمة
        # السعر المحوَّل على subtotal بعملة الفاتورة كانت تخلط عملتين).
        discount_share = Decimal("0.00")
        if sale is not None and (sale_invoice.discount_total or Decimal("0")) > 0:
            lines_total = sum((line.line_total or Decimal("0") for line in sale_invoice.lines.all()), Decimal("0"))
            if lines_total > 0:
                discount_share = money(
                    Decimal(sale_invoice.discount_total) * Decimal(sale.line_total or 0) / lines_total
                )
        price = money(gross_price - discount_share)
        tax = money(price * money(sale.tax_rate) / Decimal("100")) if sale else Decimal("0.00")
        if damaged:
            # سيارة تالفة مشطوبة: ربحها −خسارة الشطب من قيدها (5200)
            # لا صفر، وإلا غابت الخسارة عن مجموع ربح السيارات؛ وبلا
            # قيد شطب فالخسارة تكلفتها كاملة.
            profit = money(-(writeoff_amount if writeoff_amount is not None else total))
        elif sale:
            profit = money(price - total)
        else:
            profit = Decimal("0.00")
        rows.append(
            {
                "vehicle_id": v.pk,
                "chassis_number": v.chassis_number,
                "make": v.make,
                "model_name": v.model_name,
                "year": v.year,
                "status": v.status,
                "purchase_date": str(v.purchase_invoice_line.invoice.invoice_date)
                if v.purchase_invoice_line_id
                else None,
                "purchase_cost": str(purchase),
                "landed_cost_total": str(landed),
                "total_cost": str(total),
                "sale_price": str(price),
                "discount_share": str(discount_share),
                "document_discount_share": str(discount_share),
                "sale_invoice_status": sale_invoice.status if sale_invoice else None,
                "tax_amount": str(tax),
                "profit": str(profit),
                "margin_percent": str(money(profit * 100 / price)) if price else "0.00",
                "write_off_date": str(writeoff_date) if damaged and writeoff_date else None,
                "write_off_loss": str(money(writeoff_amount if writeoff_amount is not None else total))
                if damaged
                else None,
            }
        )
    return rows


def _vehicles_for_sales_return(sales_return):
    """سيارات مرتجع بيع: بربط بند فاتورة البيع أو برقم الشاسيه."""
    line_ids = [line.invoice_line_id for line in sales_return.lines.all() if line.invoice_line_id]
    chassis = []
    for line in sales_return.lines.all():
        chassis.extend(str(n) for n in (line.serial_numbers or []))
    from django.db.models import Q

    query = Q()
    if line_ids:
        query |= Q(sale_invoice_line_id__in=line_ids)
    if chassis:
        query |= Q(chassis_number__in=chassis, product_id__in=[line.product_id for line in sales_return.lines.all()])
    if not query:
        return Vehicle.objects.none()
    rows = Vehicle.objects.select_for_update().filter(company=sales_return.company).filter(query).order_by("pk")
    seen, vehicles = set(), []
    for vehicle in rows:
        if vehicle.pk not in seen:
            seen.add(vehicle.pk)
            vehicles.append(vehicle)
    return vehicles


def release_vehicles_on_sales_return(sales_return):
    """NCAR-1 (سيارات ٩، دفعة ٣): مرتجع البيع يعيد السيارة متاحة.

    كان السيريال يعود AVAILABLE وسجل السيارة يبقى SOLD مربوطًا ببند
    الفاتورة، فلا تُحجز ولا تُباع من الموديول وتقرير الربحية يعدّها
    مباعة. الآن الحالة والربط والفرع يتبعون المرتجع.
    """
    released = []
    for vehicle in _vehicles_for_sales_return(sales_return):
        if vehicle.status != Vehicle.Status.SOLD:
            continue
        vehicle.status = Vehicle.Status.AVAILABLE
        vehicle.sale_invoice_line = None
        if sales_return.branch_id:
            vehicle.branch_id = sales_return.branch_id
        vehicle.save(update_fields=("status", "sale_invoice_line", "branch", "updated_at"))
        released.append(vehicle.pk)
    return released


def mark_vehicles_returned_to_supplier(*, company, branch, product, serial_numbers):
    """مرتجع شراء سيارة: سجل العربية يصير «مرتجعة للمورّد».

    السيريال كان يعود RETURNED والمخزون ينقص، وسجل العربية يبقى AVAILABLE
    قابلًا للحجز والبيع — أي حجز/بيع عربية غير موجودة. المرتجع المرحّل
    يحوّل حالتها فلا تُحجز؛ ومرتجعها على عربية محجوزة يُرفض بسبب مكتوب
    (حرّر الحجز أولًا) كي لا يبقى حجز فعّال على سيارة رجعت للمورّد.
    """
    serials = [str(n) for n in (serial_numbers or []) if str(n).strip()]
    if not serials:
        return []
    rows = list(
        Vehicle.objects.select_for_update()
        .filter(company=company, product=product, chassis_number__in=serials)
        .order_by("pk")
    )
    blocked = [
        v.chassis_number
        for v in rows
        if v.status == Vehicle.Status.RESERVED
        or v.reservations.filter(status=VehicleReservation.Status.ACTIVE).exists()
    ]
    if blocked:
        raise ValueError("العربية محجوزة — حرّر الحجز أولًا ثم رحّل مرتجع الشراء: " + "، ".join(blocked[:5]))
    returned = []
    for v in rows:
        if v.status in (Vehicle.Status.SOLD, Vehicle.Status.DAMAGED, Vehicle.Status.RETURNED):
            continue
        v.status = Vehicle.Status.RETURNED
        if branch is not None:
            v.branch_id = branch.pk if hasattr(branch, "pk") else branch
        v.save(update_fields=("status", "branch", "updated_at"))
        returned.append(v.pk)
    return returned


def restore_vehicles_on_purchase_return_reversal(*, company, product, serial_numbers):
    """عكس مرتجع شراء يعيد العربية «متاحة» — كانت مرتجعة بلا رجعة."""
    serials = [str(n) for n in (serial_numbers or []) if str(n).strip()]
    if not serials:
        return []
    restored = []
    for v in Vehicle.objects.select_for_update().filter(
        company=company, product=product, chassis_number__in=serials, status=Vehicle.Status.RETURNED
    ):
        v.status = Vehicle.Status.AVAILABLE
        v.save(update_fields=("status", "updated_at"))
        restored.append(v.pk)
    return restored


def restore_vehicles_on_return_reversal(sales_return):
    """عكس مرتجع سيارة يعيدها مباعة مربوطة ببند فاتورتها الأصلي."""
    restored = []
    for line in sales_return.lines.all():
        if not line.invoice_line_id:
            continue
        for vehicle in Vehicle.objects.select_for_update().filter(
            company=sales_return.company,
            product_id=line.product_id,
            chassis_number__in=[str(n) for n in (line.serial_numbers or [])],
            status=Vehicle.Status.AVAILABLE,
        ):
            vehicle.status = Vehicle.Status.SOLD
            vehicle.sale_invoice_line_id = line.invoice_line_id
            vehicle.save(update_fields=("status", "sale_invoice_line", "updated_at"))
            restored.append(vehicle.pk)
    return restored


# ---------------------------------------------------------------------------
# بند ٥٣: تقسيط بيع العربية للعميل — جدول أقساط على فاتورة البيع.
#
# القرار المحاسبي (المعيار المتعارف عليه، «الشركات بتعمله كده»):
# 1) الإيراد يُثبت عند البيع بسعر البيع كاملًا (استحقاق)، لا عند التحصيل.
# 2) فائدة التقسيط ليست إيراد بيع: تُثبت إيرادًا على مدة التمويل، وتُقيَّد
#    عند تحصيل كل قسط (مدين 1100 / دائن 4230) ثم يقفلها الإيصال نفسه —
#    فلا يبقى في 1100 رصيد فوائد مؤجلة يخالف تقرير الأعمار، ولا يُعجَّل
#    الإيراد قبل استحقاقه.
# 3) القسط = أصل + فائدة. الأصل يوزَّع بالتساوي (والباقي قرشيًا على آخر
#    قسط)، والفائدة إما ثابتة على أصل التمويل (FLAT) أو على الرصيد
#    المتناقص (DECLINING) — وكلتاهما شائعة في تقسيط السيارات.
# ---------------------------------------------------------------------------
INTEREST_INCOME_CODE = "4230"


def _add_months(day, months):
    """إضافة شهور لتاريخ مع ضبط آخر الشهر (٣١ يناير + شهر = آخر فبراير)."""
    from calendar import monthrange

    index = day.month - 1 + int(months)
    year = day.year + index // 12
    month = index % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, monthrange(year, month)[1]))


def build_installment_schedule(
    *,
    principal,
    finance_charge=0,
    count,
    first_due_date,
    frequency_months=1,
    interest_rate=0,
    method="NONE",
):
    """بناء جدول الأقساط: [(تاريخ الاستحقاق، أصل، فائدة)] — الباقي قرشيًا على الأخير.

    DECLINING: قسط ثابت (annuity) على الرصيد المتناقص بسعر شهري = السنوي/12.
    FLAT: إجمالي فائدة معلوم يوزَّع بالتساوي على عدد الأقساط.
    NONE: أصل بلا فائدة.
    """
    principal = money(principal)
    count = int(count)
    if principal <= 0:
        raise ValueError("أصل التمويل يجب أن يكون أكبر من صفر.")
    if count <= 0:
        raise ValueError("عدد الأقساط يجب أن يكون أكبر من صفر.")
    if int(frequency_months or 1) <= 0:
        raise ValueError("دورية القسط يجب أن تكون شهرًا أو أكثر.")
    method = str(method or "NONE").upper()
    rate = Decimal(str(interest_rate or 0))
    if rate < 0:
        raise ValueError("نسبة الفائدة لا تكون سالبة.")
    if method == "DECLINING":
        monthly = rate / Decimal("100") / Decimal("12")
        if monthly > 0:
            growth = (Decimal("1") + monthly) ** count
            payment = principal * monthly * growth / (growth - Decimal("1"))
        else:
            payment = principal / Decimal(count)
        rows = []
        balance = principal
        for index in range(count):
            interest = money(balance * monthly)
            if index == count - 1:
                part = balance
                interest = money(balance * monthly)
            else:
                part = money(payment - interest)
                if part > balance:
                    part = balance
            rows.append([part, interest])
            balance -= part
        # تسوية القرش الأخير: أي فرق في الأصل يُحمَّل على آخر قسط.
        diff = principal - sum((row[0] for row in rows), Decimal("0"))
        rows[-1][0] += diff
    else:
        charge = money(finance_charge)
        if charge < 0:
            raise ValueError("إجمالي الفائدة لا يكون سالبًا.")
        share = money(principal / Decimal(count))
        parts = [share] * (count - 1)
        parts.append(principal - sum(parts, Decimal("0")))
        if charge:
            each = money(charge / Decimal(count))
            interests = [each] * (count - 1)
            interests.append(charge - sum(interests, Decimal("0")))
        else:
            interests = [Decimal("0")] * count
        rows = [[parts[i], interests[i]] for i in range(count)]
    schedule = []
    for index, (part, interest) in enumerate(rows):
        due = _add_months(first_due_date, index * int(frequency_months or 1))
        if part + interest <= 0:
            raise ValueError("قسط بقيمة صفر — قلّل عدد الأقساط أو ارفع أصل التمويل.")
        schedule.append((due, money(part), money(interest)))
    return schedule


@transaction.atomic
def create_installment_plan(
    invoice,
    *,
    installments_count,
    first_due_date,
    down_payment=0,
    finance_charge=0,
    interest_rate=0,
    interest_method="NONE",
    frequency_months=1,
    vehicle=None,
    notes="",
    user=None,
    branch_scope=None,
):
    """جدول أقساط على فاتورة بيع عربية مرحّلة (بند ٥٣)."""
    from accounting.services import get_or_create_account
    from retail.models import SalesInvoice
    from .models import VehicleInstallment, VehicleInstallmentPlan

    inv = (
        SalesInvoice.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer")
        .get(pk=invoice.pk)
    )
    if branch_scope and inv.branch_id != branch_scope.pk:
        raise ValueError("خارج نطاق فرعك.")
    if inv.status != SalesInvoice.Status.POSTED:
        raise ValueError("جدول الأقساط يُبنى على فاتورة بيع مرحّلة فقط.")
    if inv.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        raise ValueError("التقسيط للفاتورة الآجلة فقط — الفاتورة النقدية محصّلة بالفعل.")
    if inv.customer_id is None:
        raise ValueError("الفاتورة بلا عميل — لا جدول أقساط.")
    if hasattr(inv, "cartrade_installment_plan"):
        raise ValueError("للفاتورة جدول أقساط بالفعل — لا يُكرَّر.")
    down = money(down_payment)
    if down < 0:
        raise ValueError("المقدم لا يكون سالبًا.")
    if down >= inv.total:
        raise ValueError("المقدم يساوي الفاتورة أو يزيد عنها — لا شيء يُقسَّط.")
    principal = money(inv.total - down)
    method = str(interest_method or "NONE").upper()
    if method not in ("NONE", "FLAT", "DECLINING"):
        raise ValueError("طريقة فائدة غير معروفة.")
    if vehicle is not None:
        check(vehicle, inv.company, "العربية")
    schedule = build_installment_schedule(
        principal=principal,
        finance_charge=finance_charge,
        count=installments_count,
        first_due_date=first_due_date,
        frequency_months=frequency_months,
        interest_rate=interest_rate,
        method=method,
    )
    plan = VehicleInstallmentPlan(
        company=inv.company,
        branch=inv.branch,
        invoice=inv,
        customer=inv.customer,
        vehicle=vehicle,
        plan_date=inv.invoice_date,
        down_payment=down,
        principal_amount=principal,
        finance_charge=money(sum((row[2] for row in schedule), Decimal("0"))),
        interest_rate=Decimal(str(interest_rate or 0)),
        interest_method=method,
        installments_count=int(installments_count),
        frequency_months=int(frequency_months or 1),
        first_due_date=first_due_date,
        notes=notes,
        created_by=user,
    )
    plan.full_clean()
    assign_number(plan, "cartrade_installment_counter", "VINST")
    plan.save()
    for index, (due, part, interest) in enumerate(schedule, start=1):
        VehicleInstallment.objects.create(
            plan=plan,
            sequence=index,
            due_date=due,
            principal_amount=part,
            interest_amount=interest,
            amount=money(part + interest),
        )
    if plan.finance_charge > 0:
        # إثبات فائدة التقسيط كاملة عند إنشاء الجدول: مدين 1100 / دائن 4230.
        # الذمة تحملها مع الأصل، وتُقفل عند تحصيل كل قسط بحركة خزينة.
        plan.charge_entry = post_journal(
            company=inv.company,
            entry_date=plan.plan_date,
            description=f"فوائد تقسيط مستحقة — جدول {plan.display_number}",
            lines=[
                {
                    "account": customer_control_account(inv.company),
                    "debit": plan.finance_charge,
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(inv.company, INTEREST_INCOME_CODE),
                    "debit": Decimal("0"),
                    "credit": plan.finance_charge,
                },
            ],
            source_type="cartrade_installment_charge",
            source_id=str(plan.pk),
            created_by=user,
            branch=plan.branch,
        )
        plan.save(update_fields=["charge_entry", "updated_at"])
    audit(plan, user, "post", {"installments": int(installments_count), "principal": str(principal)})
    return plan


@transaction.atomic
def pay_installment(installment, *, treasury_account, payment_date, amount=None, user=None, branch_scope=None):
    """تحصيل قسط: إيصال عميل على أصل القسط + حركة خزينة تقفل فائدته.

    الفائدة أُثبتت كاملة عند إنشاء الجدول (مدين 1100 / دائن 4230)، فتحصيل
    القسط يقفل الجزءين معًا: الأصل بتخصيص الإيصال على الفاتورة، والفائدة
    بحركة خزينة مدين خزينة / دائن 1100 — فلا يبقى أي جزء من الفائدة دفعة
    مقدمة عند العميل، والنقد يدخل مرة واحدة بالقسط كاملًا.
    """
    from retail.services import create_customer_receipt
    from .models import VehicleInstallment, VehicleInstallmentPayment

    inst = (
        VehicleInstallment.objects.select_for_update()
        .select_related("plan__invoice", "plan__customer", "plan__company", "plan__branch")
        .get(pk=installment.pk)
    )
    plan = inst.plan
    if branch_scope and plan.branch_id != branch_scope.pk:
        raise ValueError("خارج نطاق فرعك.")
    if plan.status == plan.Status.CANCELLED:
        raise ValueError("جدول الأقساط ملغى.")
    check(treasury_account, plan.company, "حساب الخزينة")
    # خزينة فرع الجدول: جزء الأصل يمرّ بإيصال عميل فيه حارس فرع، لكن جزء
    # الفائدة يُرحَّل بحركة خزينة مباشرة — فبلا هذا الحارس كان سداد فائدة
    # قسط (أو أي سداد لا يمسّ الأصل) يضع النقد في خزينة فرع آخر ويقيّده في
    # فرع الجدول.
    check_treasury_branch(treasury_account, plan.branch, label="حساب الخزينة")
    remaining = money(inst.remaining_amount)
    if remaining <= 0:
        raise ValueError("القسط مسدد بالفعل.")
    pay = money(amount if amount is not None else remaining)
    if pay <= 0:
        raise ValueError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    if pay > remaining:
        raise ValueError(f"مبلغ السداد أكبر من متبقي القسط ({remaining}).")
    # توزيع السداد: الفائدة المتبقية أولًا ثم الأصل — ترتيب السداد المتعارف
    # عليه في عقود التقسيط (الفائدة عن المدة المنقضية تُستحق قبل الأصل).
    interest_part = min(pay, money(inst.remaining_interest))
    principal_part = money(pay - interest_part)
    payment = VehicleInstallmentPayment.objects.create(
        installment=inst,
        treasury_account=treasury_account,
        payment_date=payment_date,
        amount=pay,
        principal_amount=principal_part,
        interest_amount=interest_part,
        created_by=user,
    )
    if principal_part > 0:
        payment.receipt = create_customer_receipt(
            company=plan.company,
            branch=plan.branch,
            customer=plan.customer,
            treasury_account=treasury_account,
            amount=principal_part,
            receipt_date=payment_date,
            notes=f"قسط {inst.sequence} من {plan.installments_count} — جدول {plan.display_number}",
            allocations=[{"invoice": plan.invoice_id, "amount": principal_part}],
            created_by=user,
        )
    if interest_part > 0:
        payment.interest_txn = post_treasury_transaction(
            company=plan.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=interest_part,
            transaction_date=payment_date,
            description=f"فائدة قسط {inst.sequence} — جدول {plan.display_number}",
            counterpart_account=customer_control_account(plan.company),
            created_by=user,
            branch=plan.branch,
            journal_source_type="cartrade_installment_interest",
            journal_source_id=str(payment.pk),
        )
    payment.save(update_fields=["receipt", "interest_txn"])
    inst.paid_principal = money(inst.paid_principal + principal_part)
    inst.paid_interest = money(inst.paid_interest + interest_part)
    inst.paid_at = payment_date
    inst.status = inst.Status.PAID if money(inst.remaining_amount) <= 0 else inst.Status.PARTIAL
    inst.save(update_fields=["paid_principal", "paid_interest", "paid_at", "status", "updated_at"])
    if not plan.installments.exclude(status=inst.Status.PAID).exists():
        plan.status = plan.Status.CLOSED
        plan.save(update_fields=["status", "updated_at"])
    audit(plan, user, "post", {"installment": inst.sequence, "amount": str(pay)})
    return payment


def installment_aging(company, as_of_date, branch=None):
    """أعمار الأقساط: أرصدة الأقساط غير المسددة في شرائح التأخير (بند ٥٣).

    المسدد يُقرأ من سدادات تاريخها <= تاريخ التقرير، لا من الحقل الجاري:
    سداد ٥ يناير كان يخفض تقرير ٣١ ديسمبر. والجدول الذي أُغلق بسداد لاحق
    يبقى في التقرير القديم برصيده كما كان — وإلا اختفى جملةً من تاريخ لا
    يعرفه.
    """
    from django.db.models import Sum

    from .models import VehicleInstallment, VehicleInstallmentPayment, VehicleInstallmentPlan

    rows = list(
        VehicleInstallment.objects.filter(
            plan__company=company,
            plan__status__in=(
                VehicleInstallmentPlan.Status.ACTIVE,
                VehicleInstallmentPlan.Status.CLOSED,
                VehicleInstallmentPlan.Status.CANCELLED,
            ),
            plan__plan_date__lte=as_of_date,
            **({"plan__branch": branch} if branch is not None else {}),
        )
        .select_related("plan__customer", "plan__invoice")
        .order_by("due_date", "plan_id", "sequence")
    )
    paid_as_of = {
        row["installment_id"]: (row["principal"] or Decimal("0"), row["interest"] or Decimal("0"))
        for row in VehicleInstallmentPayment.objects.filter(
            installment_id__in=[inst.pk for inst in rows],
            payment_date__lte=as_of_date,
        )
        .values("installment_id")
        .annotate(principal=Sum("principal_amount"), interest=Sum("interest_amount"))
    }
    buckets = {
        "current": Decimal("0"),
        "1_30": Decimal("0"),
        "31_60": Decimal("0"),
        "61_90": Decimal("0"),
        "over_90": Decimal("0"),
    }
    out_rows = []
    per_customer = {}
    for inst in rows:
        # جدول أُلغي بعد تاريخ التقرير كان قائمًا فيه؛ والملغى بلا تاريخ
        # إلغاء (بيانات قديمة) يُعامل كملغى من بدايته.
        if inst.plan.status == VehicleInstallmentPlan.Status.CANCELLED:
            cancelled_at = inst.plan.cancelled_at
            if cancelled_at is None or cancelled_at <= as_of_date:
                continue
        paid_principal, paid_interest = paid_as_of.get(inst.pk, (Decimal("0"), Decimal("0")))
        remaining = money((inst.principal_amount - paid_principal) + (inst.interest_amount - paid_interest))
        if remaining <= 0:
            continue
        late = max(0, (as_of_date - inst.due_date).days)
        bucket = (
            "current"
            if late <= 0
            else ("1_30" if late <= 30 else ("31_60" if late <= 60 else ("61_90" if late <= 90 else "over_90")))
        )
        buckets[bucket] += remaining
        entry = per_customer.setdefault(
            inst.plan.customer_id,
            {
                "customer_id": inst.plan.customer_id,
                "customer_name": inst.plan.customer.name,
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[bucket] += remaining
        entry["total"] += remaining
        out_rows.append(
            {
                "plan_id": inst.plan_id,
                "plan_number": inst.plan.display_number,
                "invoice_id": inst.plan.invoice_id,
                "invoice_number": inst.plan.invoice.number,
                "customer_id": inst.plan.customer_id,
                "customer_name": inst.plan.customer.name,
                "sequence": inst.sequence,
                "due_date": inst.due_date.isoformat(),
                "amount": str(inst.amount),
                "remaining": str(remaining),
                "days_late": late,
                "bucket": bucket,
            }
        )
    return {
        "as_of": as_of_date.isoformat(),
        "buckets": {key: str(value) for key, value in buckets.items()},
        "total": str(sum(buckets.values(), Decimal("0"))),
        "rows": out_rows,
        "per_customer": list(per_customer.values()),
    }


def due_installments(company, as_of_date, days=30, branch=None):
    """الأقساط المستحقة خلال عدد أيام (بما فيها المتأخرة) — للتحصيل (بند ٥٣)."""
    from django.db.models import F, Q
    from datetime import timedelta
    from .models import VehicleInstallment, VehicleInstallmentPlan

    horizon = as_of_date + timedelta(days=int(days))
    qs = (
        VehicleInstallment.objects.filter(
            plan__company=company,
            plan__status=VehicleInstallmentPlan.Status.ACTIVE,
            due_date__lte=horizon,
            **({"plan__branch": branch} if branch is not None else {}),
        )
        .filter(Q(principal_amount__gt=F("paid_principal")) | Q(interest_amount__gt=F("paid_interest")))
        .select_related("plan__customer", "plan__invoice")
        .order_by("due_date", "plan_id", "sequence")
    )
    out = []
    for inst in qs:
        remaining = money(inst.remaining_amount)
        if remaining <= 0:
            continue
        out.append(
            {
                "plan_id": inst.plan_id,
                "plan_number": inst.plan.display_number,
                "invoice_id": inst.plan.invoice_id,
                "invoice_number": inst.plan.invoice.number,
                "customer_id": inst.plan.customer_id,
                "customer_name": inst.plan.customer.name,
                "sequence": inst.sequence,
                "due_date": inst.due_date.isoformat(),
                "amount": str(inst.amount),
                "remaining": str(remaining),
                "days_late": max(0, (as_of_date - inst.due_date).days),
            }
        )
    return {
        "as_of": as_of_date.isoformat(),
        "days": int(days),
        "total": str(sum((Decimal(r["remaining"]) for r in out), Decimal("0"))),
        "rows": out,
    }


# ---------------------------------------------------------------------------
# بند ٥٤: مبادلة — استلام عربية العميل القديمة جزءًا من تمن الجديدة.
#
# القرار المحاسبي (المعيار المتعارف عليه): القديمة تُشترى من العميل بفاتورة
# شراء (هو مورّد فرد) فتدخل المخزون بتكلفتها وتُصبح قابلة للبيع بسجل عربية
# كامل؛ وذمتها على 2000 تُقاصّ ذمة فاتورة البيع على 1100 بقيمة المبادلة.
# الفرق (التمن ناقص المبادلة) يبقى نقدًا أو آجلًا كما تحدده فاتورة البيع.
# تمويل/رهن على القديمة يُسدَّد للمرتهن من قيمة المبادلة بدفعة مورّد موثقة؛
# وفائض التمويل فوق قيمة المبادلة (تمويل سالب) يُقيَّد على العميل.
# ---------------------------------------------------------------------------
@transaction.atomic
def create_trade_in(
    sale_invoice,
    *,
    old_vehicle,
    appraised_value,
    trade_in_value,
    appraisal_date,
    appraiser="",
    appraisal_notes="",
    lien_amount=0,
    lien_holder="",
    treasury_account=None,
    notes="",
    allow_above_appraisal=False,
    user=None,
    branch_scope=None,
):
    from retail.models import SalesInvoice
    from .models import VehicleTradeIn

    inv = (
        SalesInvoice.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer")
        .get(pk=sale_invoice.pk)
    )
    if branch_scope and inv.branch_id != branch_scope.pk:
        raise ValueError("خارج نطاق فرعك.")
    if inv.status != SalesInvoice.Status.POSTED:
        raise ValueError("المبادلة تُربط بفاتورة بيع مرحّلة.")
    if inv.customer_id is None:
        raise ValueError("فاتورة البيع بلا عميل — لا مبادلة.")
    old = (
        Vehicle.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "product")
        .get(pk=old_vehicle.pk)
    )
    scope(old, branch_scope)
    check(old, inv.company, "العربية القديمة")
    if old.branch_id != inv.branch_id:
        raise ValueError("العربية القديمة في فرع آخر — بِع الجديدة من فرعها حتى تبقى حسابات الفرع مطابقة.")
    if old.status != Vehicle.Status.AVAILABLE:
        raise ValueError(f"العربية القديمة غير متاحة للاستلام ({old.get_status_display()}).")
    if old.purchase_invoice_line_id:
        raise ValueError("العربية القديمة مستلمة بفاتورة شراء بالفعل.")
    if VehicleTradeIn.objects.filter(old_vehicle=old).exists():
        raise ValueError("العربية القديمة مسجلة في مبادلة بالفعل.")
    if VehicleTradeIn.objects.filter(sale_invoice=inv).exists():
        raise ValueError("لفاتورة البيع مبادلة مسجلة بالفعل — مبادلة واحدة لكل فاتورة.")
    appraised = money(appraised_value)
    value = money(trade_in_value)
    if appraised <= 0:
        raise ValueError("قيمة التقييم مطلوبة وأكبر من صفر.")
    if value <= 0:
        raise ValueError("قيمة المبادلة أكبر من صفر.")
    if value > appraised and not allow_above_appraisal:
        raise ValueError(f"قيمة المبادلة ({value}) أعلى من التقييم ({appraised}) — اعتماد القيمة الأعلى قرار مدير.")
    lien = money(lien_amount)
    if lien < 0:
        raise ValueError("تمويل العربية القديمة لا يكون سالبًا.")
    if lien > 0 and not lien_holder.strip():
        raise ValueError("جهة التمويل/المرتهن مطلوبة عند وجود رهن على العربية القديمة.")
    if lien > 0 and treasury_account is None:
        raise ValueError("حساب الخزينة مطلوب لسداد تمويل العربية القديمة.")
    check(treasury_account, inv.company, "حساب الخزينة")
    check_treasury_branch(treasury_account, inv.branch)

    supplier = get_or_create_individual_supplier(
        company=inv.company,
        name=inv.customer.name,
        phone=inv.customer.phone or "",
        user=user,
    )
    # 1) شراء القديمة: فاتورة شراء مرحّلة تُدخلها المخزون بتكلفتها وتفتح ذمة 2000.
    receive_vehicle_purchase(
        old,
        supplier=supplier,
        purchase_date=appraisal_date,
        unit_cost=value,
        user=user,
    )
    old.refresh_from_db()
    doc = VehicleTradeIn.objects.create(
        company=inv.company,
        branch=inv.branch,
        sale_invoice=inv,
        customer=inv.customer,
        old_vehicle=old,
        supplier=supplier,
        purchase_invoice=old.purchase_invoice_line.invoice if old.purchase_invoice_line_id else None,
        appraisal_date=appraisal_date,
        appraised_value=appraised,
        appraiser=appraiser or "",
        appraisal_notes=appraisal_notes or "",
        trade_in_value=value,
        above_appraisal_approved=bool(allow_above_appraisal and value > appraised),
        lien_amount=lien,
        lien_holder=lien_holder or "",
        notes=notes or "",
        created_by=user,
    )
    covered = min(lien, value)
    excess = money(lien - covered)
    applied = money(value - covered)
    # 2) المقاصة وسداد المرتهن في قيد واحد: مدين 2000 بكامل مبلغ فاتورة
    #    شراء القديمة (فلا تبقى ذمتها مفتوحة)، ودائن 1100 بالمطبَّق على
    #    فاتورة البيع، والفرق (التمويل) نقدًا من الخزينة. ولو التمويل أكبر
    #    من قيمة المبادلة (تمويل سالب) يُقيَّد الفائض مدينًا على العميل.
    #    بلا رهن: قيد مقاصة بلا خزينة، نفس الأطراف.
    if lien > 0:
        lines = [{"account": supplier_control_account(inv.company), "debit": value, "credit": Decimal("0")}]
        if applied > 0:
            lines.append({"account": customer_control_account(inv.company), "debit": Decimal("0"), "credit": applied})
        if excess > 0:
            lines.append({"account": customer_control_account(inv.company), "debit": excess, "credit": Decimal("0")})
        doc.lien_payment = post_treasury_transaction(
            company=inv.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=lien,
            transaction_date=appraisal_date,
            description=f"سداد تمويل مبادلة عربية {old.chassis_number} — {doc.lien_holder}",
            counterpart_lines=lines,
            created_by=user,
            branch=inv.branch,
            journal_source_type="cartrade_tradein_settle",
            journal_source_id=str(doc.pk),
        )
        doc.settlement_entry = doc.lien_payment.journal_entry
    elif applied > 0:
        doc.settlement_entry = post_journal(
            company=inv.company,
            entry_date=appraisal_date,
            description=f"مقاصة مبادلة عربية {old.chassis_number} على فاتورة {inv.number}",
            lines=[
                {"account": supplier_control_account(inv.company), "debit": value, "credit": Decimal("0")},
                {"account": customer_control_account(inv.company), "debit": Decimal("0"), "credit": applied},
            ],
            source_type="cartrade_tradein_settle",
            source_id=str(doc.pk),
            created_by=user,
            branch=inv.branch,
        )
    doc.status = doc.Status.POSTED
    doc.save(update_fields=["lien_payment", "settlement_entry", "status", "updated_at"])
    audit(doc, user, "post", {"trade_in_value": str(value), "lien": str(lien), "net_applied": str(applied)})
    return doc


@transaction.atomic
def reverse_trade_in(trade_in, *, reason="", user=None, branch_scope=None):
    """عكس مبادلة: يُلغي المقاصة وسداد المرتهن وشراء القديمة، ويرجّعها للمخزون.

    لا تُعكس قبل عكس بيع القديمة (لو بيعت): عكس الشراء وعربية مباعة يترك
    مبيعات بلا مخزون.
    """
    from purchasing.services import reverse_purchase_invoice
    from .models import VehicleTradeIn

    doc = (
        VehicleTradeIn.objects.select_for_update(of=("self",))
        .select_related("old_vehicle", "sale_invoice", "purchase_invoice", "settlement_entry", "lien_payment")
        .get(pk=trade_in.pk)
    )
    scope(doc, branch_scope)
    if doc.status != doc.Status.POSTED:
        raise ValueError("المبادلة معكوسة بالفعل.")
    if doc.old_vehicle.status == Vehicle.Status.SOLD:
        raise ValueError("العربية القديمة مباعة — اعكس بيعها أولًا ثم اعكس المبادلة.")
    if doc.lien_payment_id:
        from treasury.services import reverse_treasury_transaction

        reverse_treasury_transaction(doc.lien_payment, created_by=user, from_document=True)
    elif doc.settlement_entry_id:
        reverse_journal(doc.settlement_entry, created_by=user)
    if doc.purchase_invoice_id and doc.purchase_invoice.status == "POSTED":
        reverse_purchase_invoice(doc.purchase_invoice, user=user)
    old = doc.old_vehicle
    old.purchase_invoice_line = None
    old.status = Vehicle.Status.CANCELLED
    old.save(update_fields=["purchase_invoice_line", "status", "updated_at"])
    doc.status = doc.Status.REVERSED
    doc.notes = (doc.notes + "\n" if doc.notes else "") + f"عكس: {reason}".strip()
    doc.save(update_fields=["status", "notes", "updated_at"])
    audit(doc, user, "reverse", {"reason": reason})
    return doc


def trade_in_report(company, *, date_from=None, date_to=None, branch=None):
    """تقرير المبادلات: التقييم وقيمة المبادلة والفرق والصافي المخصوم (بند ٥٤)."""
    from .models import VehicleTradeIn

    qs = (
        VehicleTradeIn.objects.filter(company=company, status=VehicleTradeIn.Status.POSTED)
        .select_related("customer", "old_vehicle", "sale_invoice")
        .order_by("appraisal_date", "id")
    )
    if branch is not None:
        qs = qs.filter(branch=branch)
    if date_from:
        qs = qs.filter(appraisal_date__gte=date_from)
    if date_to:
        qs = qs.filter(appraisal_date__lte=date_to)
    rows = []
    for doc in qs:
        rows.append(
            {
                "id": doc.pk,
                "appraisal_date": doc.appraisal_date.isoformat(),
                "customer_id": doc.customer_id,
                "customer_name": doc.customer.name,
                "old_vehicle": doc.old_vehicle.chassis_number,
                "old_vehicle_id": doc.old_vehicle_id,
                "sale_invoice_id": doc.sale_invoice_id,
                "sale_invoice_number": doc.sale_invoice.number,
                "appraised_value": str(doc.appraised_value),
                "trade_in_value": str(doc.trade_in_value),
                "variance": str(doc.appraisal_variance),
                "lien_amount": str(doc.lien_amount),
                "net_applied": str(doc.net_applied),
                "negative_equity": str(doc.negative_equity),
            }
        )
    return {
        "rows": rows,
        "total_appraised": str(sum((Decimal(r["appraised_value"]) for r in rows), Decimal("0"))),
        "total_trade_in": str(sum((Decimal(r["trade_in_value"]) for r in rows), Decimal("0"))),
        "total_net_applied": str(sum((Decimal(r["net_applied"]) for r in rows), Decimal("0"))),
        "total_negative_equity": str(sum((Decimal(r["negative_equity"]) for r in rows), Decimal("0"))),
    }


def tradein_supplier_offsets(company, supplier):
    """مقاصات مبادلة فعّالة على مورد: مدين 2000 بلا دفعة مورّد.

    الرصيد المستحق للمورّد يُبنى من الفواتير ناقص المدفوعات، فمقاصة المبادلة
    (مدين 2000 / دائن 1100) لا يراها إلا هذه الدالة — وبلا طرحها يبقى مستحق
    المورّد أعلى من رصيد 2000 بمقدار المقاصة.
    """
    from accounting.models import JournalEntry
    from .models import VehicleTradeIn

    doc_ids = list(
        VehicleTradeIn.objects.filter(
            company=company, supplier=supplier, status=VehicleTradeIn.Status.POSTED
        ).values_list("pk", flat=True)
    )
    if not doc_ids:
        return Decimal("0")
    entries = JournalEntry.objects.filter(
        company=company,
        source_type="cartrade_tradein_settle",
        source_id__in=[str(pk) for pk in doc_ids],
        status=JournalEntry.Status.POSTED,
    ).prefetch_related("lines__account")
    supplier_account_id = supplier_control_account(company).pk
    total = Decimal("0")
    for entry in entries:
        for line in entry.lines.all():
            if line.account_id == supplier_account_id:
                total += line.debit
    return money(total)


def tradein_customer_offsets(company, customer):
    """مقاصات مبادلة فعّالة على عميل: دائن 1100 بلا إيصال (بند ٥٤).

    `customer_outstanding` (وحارس حد الائتمان) يُبنى من الفواتير ناقص
    الإيصالات، فلا يرى مقاصة المبادلة — وبلا طرحها يبقى المستحق أعلى من
    رصيد 1100 ويرفض حارس الائتمان بيعًا مشروعًا.
    """
    from accounting.models import JournalEntry
    from .models import VehicleTradeIn

    doc_ids = list(
        VehicleTradeIn.objects.filter(
            company=company, customer=customer, status=VehicleTradeIn.Status.POSTED
        ).values_list("pk", flat=True)
    )
    if not doc_ids:
        return Decimal("0")
    entries = JournalEntry.objects.filter(
        company=company,
        source_type="cartrade_tradein_settle",
        source_id__in=[str(pk) for pk in doc_ids],
        status=JournalEntry.Status.POSTED,
    ).prefetch_related("lines__account")
    customer_account_id = customer_control_account(company).pk
    total = Decimal("0")
    for entry in entries:
        for line in entry.lines.all():
            if line.account_id == customer_account_id:
                total += line.credit
    return money(total)


# ---------------------------------------------------------------------------
# تعجيل سداد أقساط العربية: سياسة الشركة (غرامة أو خصم) على المتبقي.
# ---------------------------------------------------------------------------
EARLY_SETTLEMENT_DISCOUNT_CODE = "4235"
EARLY_SETTLEMENT_PENALTY_CODE = "4240"


def early_settlement_policy(company):
    """سياسة تعجيل السداد للشركة (تُنشأ بالافتراضي عند أول طلب)."""
    from .models import EarlySettlementPolicy

    row, _created = EarlySettlementPolicy.objects.get_or_create(company=company)
    return row


def early_settlement_account(company, mode, policy=None):
    """حساب أثر التعجيل: ربط السياسة إن وُجد، وإلا الحساب الافتراضي ويُربط."""
    from accounting.services import get_or_create_account

    policy = policy or early_settlement_policy(company)
    if mode == "DISCOUNT":
        field, code = "discount_account", EARLY_SETTLEMENT_DISCOUNT_CODE
    elif mode == "PENALTY":
        field, code = "penalty_account", EARLY_SETTLEMENT_PENALTY_CODE
    else:
        return None
    account = getattr(policy, field)
    if account is not None:
        if account.company_id != company.pk:
            raise ValueError("حساب تعجيل السداد يتبع شركة أخرى.")
        return account
    account = get_or_create_account(company, code)
    setattr(policy, field, account)
    policy.save(update_fields=[field, "updated_at"])
    return account


def early_settlement_quote(plan):
    """أرقام تعجيل السداد قبل الترحيل — نفس ما تُرحّله `settle_early`.

    الغرامة على أصل المتبقي، والخصم على فائدة المتبقي (الفائدة غير
    المكتسبة عن المدة الباقية) ولا يتجاوزها. الفائدة المحتسبة = متبقي
    الفائدة ناقص الخصم، والمقبوض = الأصل + الفائدة المحتسبة + الغرامة.
    """
    policy = early_settlement_policy(plan.company)
    mode = policy.mode
    rate = Decimal(str(policy.rate or 0))
    principal = Decimal("0")
    interest = Decimal("0")
    remaining_count = 0
    for row in plan.installments.all():
        part = money(row.principal_amount) - money(row.paid_principal)
        charge = money(row.interest_amount) - money(row.paid_interest)
        if part <= 0 and charge <= 0:
            continue
        principal += max(Decimal("0"), part)
        interest += max(Decimal("0"), charge)
        remaining_count += 1
    principal = money(principal)
    interest = money(interest)
    discount = Decimal("0")
    penalty = Decimal("0")
    if mode == "DISCOUNT" and rate > 0:
        discount = min(interest, money(interest * rate / Decimal("100")))
    if mode == "PENALTY" and rate > 0:
        penalty = money(principal * rate / Decimal("100"))
    charged_interest = money(interest - discount)
    total = money(principal + charged_interest + penalty)
    discount_account = early_settlement_account(plan.company, "DISCOUNT", policy) if mode == "DISCOUNT" else None
    penalty_account = early_settlement_account(plan.company, "PENALTY", policy) if mode == "PENALTY" else None
    return {
        "plan_id": plan.pk,
        "plan_number": plan.display_number,
        "invoice_number": plan.invoice.number,
        "customer_id": plan.customer_id,
        "customer_name": plan.customer.name,
        "settlement_mode": mode,
        "settlement_mode_label": policy.get_mode_display(),
        "rate": str(rate),
        "remaining_installments": remaining_count,
        "remaining_principal": str(principal),
        "remaining_interest": str(interest),
        "discount_amount": str(discount),
        "penalty_amount": str(penalty),
        "charged_interest": str(charged_interest),
        "total_due": str(total),
        "discount_account_code": discount_account.code if discount_account is not None else "",
        "penalty_account_code": penalty_account.code if penalty_account is not None else "",
        "basis_ar": (
            "المتبقي من الأصل وفائدة الأقساط غير المسددة. الغرامة = نسبة السياسة × أصل المتبقي، "
            "والخصم = نسبة السياسة × فائدة المتبقي (ولا يتجاوزها). المقبوض = الأصل + الفائدة "
            "المحتسبة بعد الخصم + الغرامة."
        ),
    }


@transaction.atomic
def settle_early(plan, *, treasury_account, settlement_date, user=None, branch_scope=None, notes=""):
    """تعجيل سداد جدول أقساط: تصفية المتبقي مرة واحدة وإقفال الجدول.

    الأثر: إيصال عميل على أصل المتبقي مخصَّص على الفاتورة، وحركة خزينة
    على الفائدة المحتسبة تقفل 1100، ثم قيد منفصل بحساب واضح: خصم (مدين
    4235 / دائن 1100) أو غرامة (مدين 1100 / دائن 4240) وتُحصَّل بحركة
    خزينة ثانية. بعدها 1100 على الفاتورة صفر، وكل قسط مسدد، والجدول مغلق.
    """
    from retail.services import create_customer_receipt
    from .models import VehicleEarlySettlement, VehicleInstallment, VehicleInstallmentPlan

    p = (
        # of=("self",): مع select_related يصبح القفل على الجانب الأيسر من
        # outer join، وPostgreSQL يرفضه ("FOR UPDATE cannot be applied to
        # the nullable side of an outer join"). نقفل صف الجدول وحده.
        VehicleInstallmentPlan.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer", "invoice", "vehicle")
        .get(pk=plan.pk)
    )
    if branch_scope and p.branch_id != branch_scope.pk:
        raise ValueError("خارج نطاق فرعك.")
    if p.status == VehicleInstallmentPlan.Status.CANCELLED:
        raise ValueError("جدول الأقساط ملغى.")
    if p.status == VehicleInstallmentPlan.Status.CLOSED:
        raise ValueError("الجدول مسدد بالكامل — لا تعجيل سداد عليه.")
    if hasattr(p, "early_settlement"):
        raise ValueError("الجدول مسوّى بتعجيل سداد بالفعل.")
    check(treasury_account, p.company, "حساب الخزينة")
    if treasury_account.branch_id is not None and treasury_account.branch_id != p.branch_id:
        raise ValueError("حساب الخزينة من فرع آخر — اختر خزينة فرع الجدول.")
    quote = early_settlement_quote(p)
    principal = Decimal(quote["remaining_principal"])
    interest = Decimal(quote["remaining_interest"])
    discount = Decimal(quote["discount_amount"])
    penalty = Decimal(quote["penalty_amount"])
    charged_interest = Decimal(quote["charged_interest"])
    total = Decimal(quote["total_due"])
    if principal + interest <= 0:
        raise ValueError("لا متبقي على الجدول — لا شيء يُسوّى.")
    mode = quote["settlement_mode"]
    doc = VehicleEarlySettlement(
        company=p.company,
        branch=p.branch,
        plan=p,
        settlement_date=settlement_date,
        mode=mode,
        rate=Decimal(quote["rate"]),
        remaining_principal=principal,
        remaining_interest=interest,
        discount_amount=discount,
        penalty_amount=penalty,
        charged_interest=charged_interest,
        total_paid=total,
        treasury_account=treasury_account,
        notes=notes,
        created_by=user,
    )
    doc.full_clean()
    assign_number(doc, "cartrade_early_settlement_counter", "VES")
    doc.save()
    if principal > 0:
        doc.receipt = create_customer_receipt(
            company=p.company,
            branch=p.branch,
            customer=p.customer,
            treasury_account=treasury_account,
            amount=principal,
            receipt_date=settlement_date,
            notes=f"تعجيل سداد جدول {p.display_number} — أصل المتبقي",
            allocations=[{"invoice": p.invoice_id, "amount": principal}],
            created_by=user,
        )
    if charged_interest > 0:
        doc.interest_txn = post_treasury_transaction(
            company=p.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=charged_interest,
            transaction_date=settlement_date,
            description=f"فائدة تعجيل سداد — جدول {p.display_number}",
            counterpart_account=customer_control_account(p.company),
            created_by=user,
            branch=p.branch,
            journal_source_type="cartrade_early_settlement_interest",
            journal_source_id=str(doc.pk),
        )
    if discount > 0:
        account = early_settlement_account(p.company, "DISCOUNT")
        doc.adjustment_entry = post_journal(
            company=p.company,
            entry_date=settlement_date,
            description=f"خصم تعجيل سداد — جدول {p.display_number}",
            lines=[
                {"account": account, "debit": discount, "credit": Decimal("0")},
                {"account": customer_control_account(p.company), "debit": Decimal("0"), "credit": discount},
            ],
            source_type="cartrade_early_settlement",
            source_id=str(doc.pk),
            created_by=user,
            branch=p.branch,
        )
    if penalty > 0:
        account = early_settlement_account(p.company, "PENALTY")
        doc.adjustment_entry = post_journal(
            company=p.company,
            entry_date=settlement_date,
            description=f"غرامة تعجيل سداد — جدول {p.display_number}",
            lines=[
                {"account": customer_control_account(p.company), "debit": penalty, "credit": Decimal("0")},
                {"account": account, "debit": Decimal("0"), "credit": penalty},
            ],
            source_type="cartrade_early_settlement",
            source_id=str(doc.pk),
            created_by=user,
            branch=p.branch,
        )
        doc.penalty_txn = post_treasury_transaction(
            company=p.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=penalty,
            transaction_date=settlement_date,
            description=f"تحصيل غرامة تعجيل سداد — جدول {p.display_number}",
            counterpart_account=customer_control_account(p.company),
            created_by=user,
            branch=p.branch,
            journal_source_type="cartrade_early_settlement_penalty",
            journal_source_id=str(doc.pk),
        )
    doc.save(update_fields=["receipt", "interest_txn", "penalty_txn", "adjustment_entry"])
    for row in p.installments.exclude(status=VehicleInstallment.Status.PAID):
        row.paid_principal = money(row.principal_amount)
        row.paid_interest = money(row.interest_amount)
        row.paid_at = settlement_date
        row.status = VehicleInstallment.Status.PAID
        row.save(update_fields=["paid_principal", "paid_interest", "paid_at", "status", "updated_at"])
    p.status = VehicleInstallmentPlan.Status.CLOSED
    p.save(update_fields=["status", "updated_at"])
    audit(doc, user, "post", {"plan": p.display_number, "mode": mode, "total": str(total)})
    return doc
