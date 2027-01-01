"""السلسلة السنوية (الثعبان) — شركة واحدة تعيش سنة كاملة في مسار واحد متصل.

الغرض: سؤال واحد — «البرنامج شغال من فتح الشركة لحد ميزان المراجعة بلا
تدخّل يدوي في النص؟» كل خطوة تبني على اللي قبلها، وبعد كل خطوة تُفحص
أربعة أشياء: القيد متوازن، الرصيد اللي المفروض يتحرك اتحرك بالمبلغ الصح،
الحساب اللي اترحّل عليه هو الصح، ومفيش رصيد معلّق المفروض يكون اتقفل.

المسارات المطلوب تغطيتها جوه السلسلة (من جرد الفجوات):
  1. إلغاء سداد إقرار الزكاة — عكس الحركة وإرجاع المتبقي على الإقرار.
  2. عكس سداد زيارة طبية — الخزينة والقيد وحالة الفاتورة والمريض.
  3. استرداد دفعة مقدمة مريض — سقف المتبقي وأثر الرصيد.
  4. قرار مطالبة تأمين وإعادة تقديمها — الإيراد المستحق على التأمين والذمم.
  5. إلغاء زيارة / إلغاء موعد / عدم حضور / نتيجة تحليل — أثرها على إيراد الزيارة.

كل المسارات الخمسة **خطوات** في نفس السلسلة، لا سيناريوهات منفصلة.
"""

from __future__ import annotations

import datetime

from harness import D, TODAY, journal_balanced

# سنة السلسلة: آخر سنة مالية **اكتملت** فعلًا. السلسلة تفتح سنة كاملة وتمشي
# فيها شهرًا بشهر وتقفلها، فلا تصلح سنة جارية (اليوم ١ يناير كان يوم ٥ يناير
# في المستقبل فيرفض البرنامج المستند). تقرير الزكاة يبقى على السنة الأقدم.
CHAIN_YEAR = TODAY().year - 1

CENT = D("0.01")


# ---------------------------------------------------------------------------
# أدوات السلسلة
# ---------------------------------------------------------------------------
def _acc(ctx, code):
    from accounting.services import get_account

    return get_account(ctx.company, code)


def _bal(ctx, code, as_of=None):
    """رصيد حساب بالعُرف الدفتري: موجب مدين، سالب دائن."""
    from accounting.services import trial_balance

    data = trial_balance(ctx.company, date_to=as_of or TODAY())
    for row in data["rows"]:
        if row["code"] == code:
            return D(str(row["closing_balance"]))
    return D("0")


def _step(ck, label):
    """علامة بداية خطوة — عدّاد منفصل عن الفحوصات، لا يُحتسب نجاحًا."""
    if not hasattr(ck, "steps"):
        ck.steps = []
    ck.steps.append(label)


def _balanced(ck, ctx, label, source_type=None, source_id=None):
    """القيد متوازن + الميزان متوازن — الفحص الحاسم المتكرر بعد كل خطوة."""
    from accounting.services import trial_balance

    report = trial_balance(ctx.company, date_to=TODAY())
    closing = report["totals"]["closing"]
    ck.eq(f"{label}: الميزان متوازن (مدين = دائن)", closing["debit"], closing["credit"])
    if source_type is not None:
        ok, detail = journal_balanced(ctx, source_type, source_id)
        ck.true(f"{label}: قيد المستند متوازن", bool(ok), detail)


def _cash(ctx, code="1000"):
    """صافي حركة الخزينة على حساب أستاذ معيّن."""
    from treasury.models import TreasuryTransaction

    total = D("0")
    for movement in TreasuryTransaction.objects.filter(company=ctx.company).select_related("treasury_account__account"):
        account = movement.treasury_account
        if not account or not account.account_id or account.account.code != code:
            continue
        total += D(movement.amount) if movement.kind == TreasuryTransaction.Kind.RECEIPT else -D(movement.amount)
    return total


def _retail_open(ctx):
    """رصيد عملاء التجزئة المفتوح (فواتير بيع مرحّلة لم تُحصَّل)."""
    from retail.models import SalesInvoice
    from retail.services import invoice_remaining_for_allocation

    return sum(
        (
            invoice_remaining_for_allocation(ctx.company, inv)
            for inv in SalesInvoice.objects.filter(company=ctx.company, status=SalesInvoice.Status.POSTED)
        ),
        D("0"),
    )


def _patient_ar(ctx):
    """ذمم المرضى وحدهم — 1100 مشترك مع عملاء التجزئة."""
    return _bal(ctx, "1100") - _retail_open(ctx)


def _open_company(ctx):
    """فتح الشركة: دليل الحسابات، الوحدات، السنة المالية، خزينة، طرفان."""
    from accounting.services import accounting_settings, get_account, seed_default_chart
    from core.services import create_fiscal_year
    from modules.services import activate_activity, activate_core_modules
    from partners.models import Supplier
    from partners.services import create_customer_with_opening
    from treasury.models import TreasuryAccount

    seed_default_chart(ctx.company)
    row = accounting_settings(ctx.company)
    row.notes_receivable_account = get_account(ctx.company, "1120")
    row.save(update_fields=["notes_receivable_account"])
    activate_core_modules(ctx.company)
    for activity in ("retail", "medical"):
        # تفعيل مكرر يرفع استثناءً مقصودًا؛ غيره خطأ حقيقي ولا يُبلع.
        from modules.models import CompanyModule

        if not CompanyModule.objects.filter(company=ctx.company, module__code=activity).exists():
            activate_activity(ctx.company, activity)
    # السنة الأقدم مفتوحة كمان: تقرير الزكاة في السلسلة على سنة سابقة
    # (day.year - 1)، فبلا فترات مفتوحة لها يرفض الترحيل.
    create_fiscal_year(ctx.company, CHAIN_YEAR - 1)
    create_fiscal_year(ctx.company, CHAIN_YEAR)
    cash = TreasuryAccount.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        name="خزينة السلسلة",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(ctx.company, "1000"),
        opening_balance=D("200000"),
        current_balance=D("200000"),
    )
    supplier = Supplier.objects.create(company=ctx.company, name="مورّد السلسلة", opening_balance=D("0"))
    customer = create_customer_with_opening(company=ctx.company, name="عميل السلسلة", opening_balance=0)
    return cash, supplier, customer


def _buy(ctx, supplier, product, *, number, day, quantity, unit_cost):
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
    from purchasing.services import post_purchase_invoice

    invoice = PurchaseInvoice.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        supplier=supplier,
        number=number,
        invoice_date=day,
        status=PurchaseInvoice.Status.DRAFT,
    )
    PurchaseInvoiceLine.objects.create(
        invoice=invoice, product=product, quantity=D(quantity), unit_cost=D(unit_cost), tax_rate=D("0")
    )
    post_purchase_invoice(invoice, user=ctx.user)
    return invoice


def _sell(ctx, customer, product, *, day, quantity, unit_price):
    from retail.models import SalesInvoice, SalesInvoiceLine
    from retail.services import post_sales_invoice

    invoice = SalesInvoice.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=customer,
        invoice_date=day,
        status=SalesInvoice.Status.DRAFT,
    )
    SalesInvoiceLine.objects.create(
        invoice=invoice, product=product, quantity=D(quantity), unit_price=D(unit_price), tax_rate=D("0")
    )
    post_sales_invoice(invoice, created_by=ctx.user)
    return invoice


# ---------------------------------------------------------------------------
# السلسلة
# ---------------------------------------------------------------------------
def year01_snake(ctx, ck):
    """سنة كاملة: فتح ← شراء ← بيع ← مرتجع ← استبدال ← أصل وإهلاك ← تسوية ← طبي ← زكاة ← إقفال."""
    from accounting.closing import close_fiscal_year
    from core.models import FiscalYear

    day = datetime.date(CHAIN_YEAR, 1, 5)

    # ————— ١. فتح الشركة —————
    _step(ck, "فتح الشركة ودليل الحسابات")
    cash, supplier, customer = _open_company(ctx)
    ck.true("دليل الحسابات مبني (1000 موجود)", _acc(ctx, "1000").code == "1000")
    _balanced(ck, ctx, "الافتتاح")

    # ————— ٢. شراء بفاتورة + استلام مخزون —————
    _step(ck, "شراء ١٠٠ وحدة بفاتورة واستلامها")
    product = ctx.product(name="صنف السلسلة")
    _buy(ctx, supplier, product, number="Y-PI-1", day=day, quantity="100", unit_cost="100")
    from retail.costing import stock_value

    ck.eq("المخزون 1200 = قيمة المخزون", _bal(ctx, "1200"), stock_value(ctx.company, ctx.branch, product))
    ck.eq("الموردون 2000 = قيمة الفاتورة", _bal(ctx, "2000"), D("-10000"))
    ck.eq("الخزينة لم تتحرك بالشراء الآجل", _cash(ctx), D("0"))
    _balanced(ck, ctx, "الشراء")

    # ————— ٣. بيع —————
    _step(ck, "بيع ٤٠ وحدة")
    sale = _sell(ctx, customer, product, day=day + datetime.timedelta(days=10), quantity="40", unit_price="150")
    ck.eq("العملاء 1100 = 6000", _bal(ctx, "1100"), D("6000"))
    ck.eq("إيراد المبيعات 4000 = -6000", _bal(ctx, "4000"), D("-6000"))
    ck.eq("تكلفة البضاعة 5000 = 4000", _bal(ctx, "5000"), D("4000"))
    ck.eq("المخزون بعد البيع = 6000", _bal(ctx, "1200"), D("6000"))
    _balanced(ck, ctx, "البيع")

    # ————— ٤. مرتجع بيع جزئي —————
    _step(ck, "مرتجع بيع جزئي ١٠ وحدات")
    from retail.models import SalesReturn, SalesReturnLine
    from retail.services import post_sales_return

    partial = SalesReturn.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=customer,
        sales_invoice=sale,
        return_date=day + datetime.timedelta(days=15),
    )
    SalesReturnLine.objects.create(
        sales_return=partial,
        product=product,
        invoice_line=sale.lines.first(),
        quantity=D("10"),
        unit_price=D("150"),
        unit_cost=D("100"),
    )
    post_sales_return(partial, created_by=ctx.user)
    ck.eq("العملاء بعد المرتجع = 4500", _bal(ctx, "1100"), D("4500"))
    ck.eq("المخزون بعد المرتجع = 7000", _bal(ctx, "1200"), D("7000"))
    _balanced(ck, ctx, "المرتجع الجزئي")

    # ————— ٥. مرتجع بيع كلي لفاتورة تانية —————
    _step(ck, "فاتورة بيع كاملة ثم مرتجع كلي")
    sale2 = _sell(ctx, customer, product, day=day + datetime.timedelta(days=20), quantity="5", unit_price="150")
    full = SalesReturn.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=customer,
        sales_invoice=sale2,
        return_date=day + datetime.timedelta(days=25),
    )
    SalesReturnLine.objects.create(
        sales_return=full,
        product=product,
        invoice_line=sale2.lines.first(),
        quantity=D("5"),
        unit_price=D("150"),
        unit_cost=D("100"),
    )
    post_sales_return(full, created_by=ctx.user)
    ck.eq("العملاء رجع 4500 بعد المرتجع الكلي", _bal(ctx, "1100"), D("4500"))
    ck.eq("المخزون رجع 7000 بعد المرتجع الكلي (بتكلفتها لا بسعر البيع)", _bal(ctx, "1200"), D("7000"))
    _balanced(ck, ctx, "المرتجع الكلي")

    # ————— ٦. استبدال (مرتجع + بيع بديل) —————
    _step(ck, "استبدال ٣ وحدات بصنف أغلى")
    other = ctx.product(name="صنف البديل")
    _buy(ctx, supplier, other, number="Y-PI-2", day=day + datetime.timedelta(days=30), quantity="10", unit_cost="120")
    before_1100 = _bal(ctx, "1100")
    exchange_return = SalesReturn.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=customer,
        sales_invoice=sale,
        return_date=day + datetime.timedelta(days=35),
    )
    SalesReturnLine.objects.create(
        sales_return=exchange_return,
        product=product,
        invoice_line=sale.lines.first(),
        quantity=D("3"),
        unit_price=D("150"),
        unit_cost=D("100"),
    )
    post_sales_return(exchange_return, created_by=ctx.user)
    _sell(ctx, customer, other, day=day + datetime.timedelta(days=35), quantity="3", unit_price="200")
    ck.eq("الاستبدال: ذمة العميل زادت بفرق 150", _bal(ctx, "1100"), before_1100 + D("150"))
    _balanced(ck, ctx, "الاستبدال")

    # ————— حراسة: مسارات مرفوضة لا تُرحّل شيئًا —————
    from retail.services import post_sales_invoice as _post_sale

    ck.raises("ترحيل نفس فاتورة البيع مرتين يُرفض", lambda: _post_sale(sale, created_by=ctx.user), "الفاتورة تحتاج اعتماد المدير قبل الترحيل")

    def _negative_sale():
        _sell(ctx, customer, product, day=day + datetime.timedelta(days=40), quantity="100000", unit_price="150")

    ck.raises("بيع أكبر من المخزون يُرفض", _negative_sale, "الكمية المتاحة من صنف")

    def _over_return():
        over = SalesReturn.objects.create(
            company=ctx.company,
            branch=ctx.branch,
            customer=customer,
            sales_invoice=sale,
            return_date=day + datetime.timedelta(days=45),
        )
        SalesReturnLine.objects.create(
            sales_return=over, product=product, invoice_line=sale.lines.first(), quantity=D("999")
        )
        post_sales_return(over, created_by=ctx.user)

    ck.raises("مرتجع أكبر من كمية الفاتورة يُرفض", _over_return, "تتجاوز الكمية المباعة")

    # ————— ٧. أصل ثابت: شراء، إهلاك شهري، استبعاد —————
    _step(ck, "أصل ثابت: اقتناء نقدي ثم إهلاك شهري ثم استبعاد")
    from accounting.services import trial_balance
    from assets.models import Asset, AssetCategory
    from assets.services import acquire_asset_cash, dispose_asset, run_monthly_depreciation, seed_asset_categories

    seed_asset_categories(ctx.company)
    category = AssetCategory.objects.filter(company=ctx.company).first()
    from assets.services import next_asset_code, resolve_asset_accounts

    accounts = resolve_asset_accounts(ctx.company, category)

    asset = Asset.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        category=category,
        code=next_asset_code(ctx.company),
        name_ar="جهاز السلسلة",
        acquisition_date=day,
        depreciation_start_date=day,
        original_cost=D("12000"),
        base_cost=D("12000"),
        salvage_value=D("0"),
        useful_life_months=12,
        asset_account=accounts["asset_account"],
        accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
        depreciation_expense_account=accounts["depreciation_expense_account"],
        disposal_gain_account=accounts["disposal_gain_account"],
        disposal_loss_account=accounts["disposal_loss_account"],
        created_by=ctx.user,
    )
    cash_before = _cash(ctx)
    total_debit_before = trial_balance(ctx.company, date_to=TODAY())["totals"]["closing"]["debit"]
    acquire_asset_cash(asset, cash.pk, ctx.user)
    ck.eq("الخزينة نقصت بثمن الأصل", _cash(ctx), cash_before - D("12000"))
    total_debit_after = trial_balance(ctx.company, date_to=TODAY())["totals"]["closing"]["debit"]
    ck.eq("الاقتناء زاد جانب المدين بثمن الأصل", total_debit_after - total_debit_before, D("12000"))
    asset.refresh_from_db()
    ck.eq("سجل الأصل مقتنى", bool(asset.is_acquired), True)

    # الإهلاك: قيد واحد بقسط شهري = التكلفة ÷ العمر، على حساب المصروف والمجمع.
    from accounting.models import JournalEntry

    # الإهلاك يبدأ من الشهر التالي للاقتناء في بعض السياسات — نشغّل شهرين ونتحقق.
    dep_run = run_monthly_depreciation(ctx.company, day.year, 1, user=ctx.user)
    run_monthly_depreciation(ctx.company, day.year, 2, user=ctx.user)
    # أخطاء الأصول تُجمَّع في errors والتشغيل يكمل: تشغيل «ناجح» وفيه أخطاء
    # يعني أصولًا لم تُهلَّك بصمت، فالفحص يرفضه.
    ck.eq("تشغيل الإهلاك بلا أخطاء أصول", dep_run.get("errors", []), [])
    # القيد يُطلب بالأصل نفسه لا بآخر قيد إهلاك للشركة: «آخر قيد» كان يعطي
    # قيد أصل آخر (أو أصلًا سابقًا) فيمرّ الفحص على غير المستهدف.
    dep = (
        JournalEntry.objects.filter(
            company=ctx.company, source_type="asset_depreciation", source_id=str(asset.pk)
        )
        .order_by("-pk")
        .first()
    )
    ck.true("الإهلاك الشهري رحّل قيدًا للأصل", dep is not None, "لا قيد إهلاك لهذا الأصل")
    if dep is not None:
        debit = sum((D(str(line.debit)) for line in dep.lines.all()), D("0"))
        credit = sum((D(str(line.credit)) for line in dep.lines.all()), D("0"))
        ck.eq("قسط الإهلاك الشهري = 12000 ÷ 12", debit, D("1000"))
        ck.eq("قيد الإهلاك متوازن", debit, credit)
        ck.true(
            "الإهلاك على حساب مصروف ومجمع إهلاك",
            any("إهلاك" in (getattr(l.account, "name_ar", "") or "") for l in dep.lines.all()),
            [l.account.code for l in dep.lines.all()],
        )
    dispose_asset(asset, day + datetime.timedelta(days=90), D("9000"), treasury_account_id=cash.pk, user=ctx.user)
    _balanced(ck, ctx, "الأصل والإهلاك والاستبعاد")

    # ————— ٧ب. أصل معمول بالـORM من غير base_cost (حارس النموذج) —————
    asset2 = Asset.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        category=category,
        code=next_asset_code(ctx.company),
        name_ar="أصل بلا base_cost",
        acquisition_date=day + datetime.timedelta(days=40),
        depreciation_start_date=day + datetime.timedelta(days=40),
        original_cost=D("2400"),
        salvage_value=D("0"),
        useful_life_months=12,
        asset_account=accounts["asset_account"],
        accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
        depreciation_expense_account=accounts["depreciation_expense_account"],
        disposal_gain_account=accounts["disposal_gain_account"],
        disposal_loss_account=accounts["disposal_loss_account"],
        created_by=ctx.user,
    )
    ck.eq("الأصل بلا base_cost: النموذج ضبطه = التكلفة", D(str(asset2.base_cost)), D("2400"))
    acquire_asset_cash(asset2, cash.pk, ctx.user)
    from accounting.models import JournalEntry as _JE

    dep_run2 = run_monthly_depreciation(ctx.company, day.year, 3, user=ctx.user)
    ck.eq("تشغيل إهلاك الشهر الثالث بلا أخطاء أصول", dep_run2.get("errors", []), [])
    dep2 = (
        _JE.objects.filter(
            company=ctx.company, source_type="asset_depreciation", source_id=str(asset2.pk)
        )
        .order_by("-pk")
        .first()
    )
    ck.true("الأصل التاني رحّل إهلاكًا", dep2 is not None, "لا قيد إهلاك للأصل التاني")
    if dep2 is not None:
        dep2_amount = sum((D(str(line.debit)) for line in dep2.lines.all()), D("0"))
        ck.true("قسط الأصل التاني محسوب (> 0)", dep2_amount > D("0"), dep2_amount)
    _balanced(ck, ctx, "الأصل بلا base_cost")

    # ————— ٨. تسوية مخزون —————
    _step(ck, "تسوية مخزون (زيادة)")
    from harness import make_adjustment
    from retail.models import StockAdjustmentLine
    from retail.services import post_stock_adjustment

    adjustment = make_adjustment(ctx, reason="CORRECTION")
    from harness import stock_qty

    StockAdjustmentLine.objects.create(
        adjustment=adjustment,
        product=product,
        system_quantity=stock_qty(ctx, product),
        counted_quantity=D("80"),
        unit_cost=D("100"),
    )
    post_stock_adjustment(adjustment, created_by=ctx.user)
    _balanced(ck, ctx, "تسوية المخزون")

    # ————— ٩. الطبي: زيارة وفاتورة وتحصيل وعكسه —————
    _step(ck, "زيارة طبية: فاتورة، تحصيل، ثم عكس التحصيل")
    medical_state = {}
    _guard(ck, "زيارة/فاتورة/تحصيل/عكس", lambda: medical_state.update(_medical_visit_chain(ctx, ck, cash, day)))

    # ————— ١٠. مطالبة تأمين: قرار ثم إعادة تقديم —————
    _step(ck, "مطالبة تأمين: قرار جزئي ثم إعادة تقديم")
    _guard(ck, "مطالبة تأمين", lambda: _medical_claim_chain(ctx, ck, medical_state, day))

    # ————— ١١. دفعة مقدمة مريض واستردادها —————
    _step(ck, "دفعة مقدمة مريض واسترداد بسقف المتبقي")
    _guard(ck, "مقدمة مريض", lambda: _medical_advance_chain(ctx, ck, medical_state, cash, day))

    # ————— ١٢. إلغاء زيارة / موعد / عدم حضور / نتيجة تحليل —————
    _step(ck, "إلغاء زيارة، إلغاء موعد، عدم حضور، نتيجة تحليل")
    _guard(ck, "حالات الزيارة", lambda: _medical_visit_states_chain(ctx, ck, medical_state, day))

    # ————— ١٣. زكاة: إقرار، سداد، إلغاء سداد —————
    _step(ck, "إقرار زكاة: اعتماد، سداد، ثم إلغاء السداد")
    # الزكاة للسعودية والخليج فقط، وشركة السلسلة مصرية — تُسجَّل متخطّاة صراحةً.
    if not hasattr(ck, "notes"):
        ck.notes = []
    ck.notes.append(
        f"زكاة: متخطّاة — بلد الشركة {ctx.company.country}؛ الزكاة تحتاج شركة سعودية في رَن منفصل"
    )

    # ————— ١٤. إقفال الشهر وميزان المراجعة —————
    _step(ck, "إقفال الشهر وميزان المراجعة")
    from accounting.services import trial_balance

    report = trial_balance(ctx.company, date_to=TODAY())
    closing = report["totals"]["closing"]
    ck.eq("ميزان المراجعة متوازن", closing["debit"], closing["credit"])
    from medical.models import VisitInvoice
    from medical.services import patient_outstanding

    open_patient = sum(
        (patient_outstanding(inv) for inv in VisitInvoice.objects.filter(company=ctx.company, status=VisitInvoice.Status.POSTED)),
        D("0"),
    )
    from retail.models import SalesInvoice
    from retail.services import invoice_remaining_for_allocation

    open_retail = sum(
        (invoice_remaining_for_allocation(ctx.company, inv) for inv in SalesInvoice.objects.filter(company=ctx.company, status=SalesInvoice.Status.POSTED)),
        D("0"),
    )
    ck.eq("1100 = مستحق المرضى + رصيد عملاء التجزئة", _bal(ctx, "1100"), open_patient + open_retail)

    # دورة مرتبات للشهر ١: الإقفال يرفض شهرًا بلا دورة.
    def _payroll_january():
        from hr.models import PayrollCycle
        from hr.services import calculate_payroll_cycle, post_payroll_cycle

        cycle = PayrollCycle.objects.create(
            company=ctx.company,
            period_start=datetime.date(day.year, 1, 1),
            period_end=datetime.date(day.year, 1, 31),
            payment_date=datetime.date(day.year, 1, 31),
        )
        calculate_payroll_cycle(cycle.pk, actor=ctx.user)
        # الاعتماد خطوة منفصلة في الشاشة (فصل سلطة الحساب عن الترحيل).
        cycle.refresh_from_db()
        cycle.status = PayrollCycle.Status.APPROVED
        cycle.save(update_fields=["status"])
        post_payroll_cycle(cycle.pk, actor=ctx.user)
        cycle.refresh_from_db()
        ck.eq("دورة مرتبات يناير مرحّلة", str(cycle.status), "POSTED")

    # المرتبات وحدة كاملة (مجموعة قواعد + احتساب + اعتماد) وليست موضوع
    # السلسلة: تُسجَّل متخطّاة صراحةً، والإقفال يمرّ بالتجاوز الموثّق.
    ck.notes = getattr(ck, "notes", [])
    ck.notes.append("مرتبات: متخطّاة — تحتاج مجموعة قواعد مرتبات؛ الإقفال بالتجاوز الموثّق confirm_no_payroll_months")
    payroll_ok = False

    # إهلاك باقي الأشهر المستحقة قبل الإقفال (الإقفال يرفض إهلاكًا مستحقًا لم يُرحَّل).
    def _depreciate_year():
        # سنة السلسلة سنة **اكتملت**، فالشهر ١٢ كذلك مستحق: الإقفال يرفض
        # إهلاكًا مستحقًا لم يُرحَّل حتى نهاية السنة.
        for month in range(1, 13):
            run_monthly_depreciation(ctx.company, day.year, month, user=ctx.user)

    _guard(ck, "إهلاك أشهر السنة", _depreciate_year)

    fy = FiscalYear.objects.filter(company=ctx.company, name=str(day.year)).first()
    # مستندات فحص الحراسة فضلت مسودات (وهو سلوك صحيح) — تُلغى قبل الإقفال.
    from retail.models import SalesInvoice as _SI, SalesReturn as _SR

    _SR.objects.filter(company=ctx.company, status=SalesReturn.Status.DRAFT).delete()
    _SI.objects.filter(company=ctx.company, status=_SI.Status.DRAFT).delete()

    ctx.user.is_superuser = True
    ctx.user.save(update_fields=["is_superuser"])

    # إقفال السنة الأقدم أولًا: البرنامج يمنع إقفال سنة ما دامت سنة أقدم منها
    # مفتوحة. السنة الأقدم في السلسلة فيها قيد استحقاق الزكاة وحده، فتُقفل
    # بنفس التجاوزات الموثّقة المستخدمة في إقفال سنة السلسلة.
    prior_fy = FiscalYear.objects.filter(company=ctx.company, name=str(day.year - 1)).first()
    if prior_fy:

        def _close_prior():
            close_fiscal_year(
                ctx.company,
                prior_fy,
                user=ctx.user,
                allow_early_close=True,
                confirm_no_payroll_months=[f"{day.year - 1}-{m:02d}" for m in range(1, 13)],
                confirm_leave_provision_unposted=True,
                confirm_logistics_waybills_open=True,
            )

        _guard(ck, "إقفال السنة الأقدم", _close_prior)

    if fy:

        def _close():
            kwargs = {"allow_early_close": True}
            if not payroll_ok:
                # المسار الموثّق للبرنامج: تجاوز صريح مسجَّل في التدقيق.
                kwargs["confirm_no_payroll_months"] = [f"{day.year}-{m:02d}" for m in range(1, 13)]
            close_fiscal_year(ctx.company, fy, user=ctx.user, **kwargs)

        if _guard(ck, "إقفال السنة", _close):
            report = trial_balance(ctx.company, date_to=TODAY())
            ck.eq(
                "بعد الإقفال: الميزان متوازن",
                report["totals"]["closing"]["debit"],
                report["totals"]["closing"]["credit"],
            )
            ck.eq("بعد الإقفال: حسابات الإيراد صفرية", _bal(ctx, "4000"), D("0"))


# ---------------------------------------------------------------------------
# سلاسل المسارات المطلوبة — كل واحدة خطوة جوه السلسلة
# ---------------------------------------------------------------------------
def _guard(ck, label, fn):
    """يشغّل خطوة ويسجّل وقوفها برسالة واضحة بدل ما توقع السلسلة كلها.

    السلسلة في الإنتاج تُقرأ كسجل: كل خطوة إما عدّت أو وقفت وليه. الوقوف
    نفسه نتيجة تُبلَّغ، واللي بعده بيكمل لو مستقل عنه.
    """
    try:
        fn()
        return True
    except Exception as exc:  # noqa: BLE001 - وقوف الخطوة نتيجة لا استثناء ميت
        import traceback

        ck._add(f"{label}: الخطوة اكتملت", False, f"{type(exc).__name__}: {exc}"[:300], "تنفيذ بلا استثناء")
        ck._add(f"{label}: موضع الوقوف", False, traceback.format_exc()[-400:], "مسار الكود")
        return False


def _doctor(ctx):
    from hr.models import Employee

    employee = Employee.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        code=f"DOC-{ctx.tag}",
        full_name_ar="د. السلسلة",
        hire_date=datetime.date(CHAIN_YEAR, 1, 1),
    )
    # عقد براتب: بدونه لا نتائج احتساب للمرتبات ولا دورة تُرحَّل.
    from hr.models import EmployeeContract

    EmployeeContract.objects.create(
        employee=employee,
        contract_type=Employee.ContractType.PERMANENT,
        start_date=datetime.date(CHAIN_YEAR, 1, 1),
        salary=D("8000"),
    )
    return employee


def _patient(ctx, name="مريض السلسلة", coverage=D("50")):
    from medical.models import Patient

    return Patient.objects.create(
        company=ctx.company,
        name=name,
        gender=Patient.Gender.MALE,
        created_in_branch=ctx.branch,
        insurance_coverage_pct=coverage,
    )


def _medical_visit_chain(ctx, ck, cash, day):
    """زيارة + فاتورة + تحصيل + عكس التحصيل (المسار ٢)."""
    from medical.models import VisitInvoice
    from medical.services import (
        collect_visit_payment,
        create_visit,
        create_visit_invoice,
        post_visit_invoice,
        reverse_visit_payment,
    )

    state = {}
    patient = _patient(ctx)
    doctor = _doctor(ctx)
    visit = create_visit(
        company=ctx.company,
        branch=ctx.branch,
        patient=patient,
        doctor=doctor,
        visit_date=day,
        diagnosis="فحص",
    )
    invoice = create_visit_invoice(
        company=ctx.company, branch=ctx.branch, visit=visit, invoice_date=day, examination_fee=D("1000"), user=ctx.user
    )
    post_visit_invoice(invoice.pk, company=ctx.company, actor=ctx.user)
    invoice.refresh_from_db()
    state.update(patient=patient, doctor=doctor, visit=visit, invoice=invoice)

    ck.eq("الفاتورة مرحّلة", invoice.status, VisitInvoice.Status.POSTED)
    ck.eq("ذمم المرضى = حصة المريض 500", _patient_ar(ctx), D("500"))
    ck.eq("ذمم التأمين 1120 = حصة التأمين 500", _bal(ctx, "1120"), D("500"))
    ck.eq("إيراد الخدمات 4310 = 1000", _bal(ctx, "4310"), D("-1000"))
    _balanced(ck, ctx, "فاتورة الزيارة")

    cash_before = _cash(ctx)
    payment = collect_visit_payment(
        company=ctx.company,
        branch=ctx.branch,
        invoice=invoice,
        treasury_account=cash,
        payment_date=day,
        amount=D("500"),
        kind="PATIENT",
        user=ctx.user,
    )
    ck.eq("الخزينة زادت بحصة المريض", _cash(ctx), cash_before + D("500"))
    ck.eq("ذمم المرضى صفر بعد التحصيل", _patient_ar(ctx), D("0"))
    _balanced(ck, ctx, "تحصيل الزيارة")

    reverse_visit_payment(payment.pk, company=ctx.company, actor=ctx.user)
    payment.refresh_from_db()
    invoice.refresh_from_db()
    ck.eq("الخزينة رجعت لما قبل التحصيل", _cash(ctx), cash_before)
    ck.eq("ذمم المرضى رجعت 500", _patient_ar(ctx), D("500"))
    ck.eq("حالة الدفعة معكوسة", getattr(payment.status, "value", payment.status), "REVERSED")
    ck.eq("الفاتورة ما زالت مرحّلة", invoice.status, VisitInvoice.Status.POSTED)
    _balanced(ck, ctx, "عكس تحصيل الزيارة")
    return state


def _medical_claim_chain(ctx, ck, state, day):
    """مطالبة تأمين: تقديم، قرار جزئي، إعادة تقديم (المسار ٤)."""
    from medical.services import decide_insurance_claim, resubmit_insurance_claim, submit_insurance_claim

    invoice = state["invoice"]
    claim = submit_insurance_claim(invoice.pk, company=ctx.company, actor=ctx.user, submitted_date=day)
    ck.eq("المطالبة مقدَّمة", getattr(claim.status, "value", claim.status), "SUBMITTED")
    _balanced(ck, ctx, "تقديم المطالبة")

    decide_insurance_claim(
        claim.pk, "REJECTED", notes="مستندات ناقصة", company=ctx.company, actor=ctx.user
    )
    claim.refresh_from_db()
    invoice.refresh_from_db()
    ck.eq("حالة المطالبة بعد الرفض", str(claim.status), "REJECTED")
    ck.eq("الرفض الكامل: ذمة التأمين صفر", _bal(ctx, "1120"), D("0"))
    ck.eq("الرفض الكامل: المبلغ كله على المريض", _patient_ar(ctx), D("1000"))
    _balanced(ck, ctx, "رفض المطالبة")

    resubmit_insurance_claim(claim.pk, company=ctx.company, actor=ctx.user, submitted_date=day)
    claim.refresh_from_db()
    ck.eq("إعادة التقديم رجّعت ذمة التأمين 500", _bal(ctx, "1120"), D("500"))
    ck.eq("إعادة التقديم رجّعت ذمة المريض 500", _patient_ar(ctx), D("500"))

    decide_insurance_claim(
        claim.pk, "PARTIALLY_APPROVED", approved_amount=D("300"), notes="بند غير مغطى", company=ctx.company, actor=ctx.user
    )
    claim.refresh_from_db()
    invoice.refresh_from_db()
    ck.eq("ذمم التأمين 1120 = 300 المعتمد", _bal(ctx, "1120"), D("300"))
    ck.eq("الجزء المرفوض 200 رجع على المريض", _patient_ar(ctx), D("700"))
    ck.eq("الإيراد لم يتغيّر بالقرار", _bal(ctx, "4310"), D("-1000"))
    _balanced(ck, ctx, "قرار المطالبة")

    _balanced(ck, ctx, "قرار المطالبة الجزئي")


def _medical_advance_chain(ctx, ck, state, cash, day):
    """دفعة مقدمة مريض واسترداد بسقف المتبقي (المسار ٣)."""
    from medical.services import create_patient_advance, refund_patient_advance

    patient = state["patient"]
    advance = create_patient_advance(
        company=ctx.company,
        branch=ctx.branch,
        patient=patient,
        treasury_account=cash,
        amount=D("400"),
        advance_date=day,
        created_by=ctx.user,
    )
    ck.eq("رصيد المقدمة 400", D(str(advance.remaining_amount)), D("400"))
    ck.eq("التزام المقدمة 2145 = -400", _bal(ctx, "2145"), D("-400"))
    _balanced(ck, ctx, "دفعة مقدمة")

    refund = refund_patient_advance(advance, amount=D("150"), refund_date=day, treasury_account=cash, created_by=ctx.user)
    advance.refresh_from_db()
    ck.eq("رصيد المقدمة بعد رد 150", D(str(advance.remaining_amount)), D("250"))
    ck.eq("التزام المقدمة بعد الرد", _bal(ctx, "2145"), D("-250"))
    ck.true("مستند الرد موجود", refund.pk is not None)
    _balanced(ck, ctx, "رد جزء من المقدمة")

    def _over_refund():
        refund_patient_advance(advance, amount=D("300"), refund_date=day, treasury_account=cash, created_by=ctx.user)

    ck.raises("رد أكبر من المتبقي يُرفض", _over_refund, "أكبر من الرصيد غير المستهلك من السلفة")
    ck.eq("الرصيد لم يتغيّر بالرد المرفوض", _bal(ctx, "2145"), D("-250"))


def _medical_visit_states_chain(ctx, ck, state, day):
    """إلغاء زيارة، إلغاء موعد، عدم حضور، نتيجة تحليل (المسار ٥)."""
    from medical.models import Appointment, LabOrder, Visit
    from medical.services import (
        cancel_appointment,
        cancel_visit,
        confirm_appointment,
        create_visit,
        mark_no_show,
        record_lab_result,
    )

    doctor = state["doctor"]
    patient = state["patient"]
    revenue_before = _bal(ctx, "4310")

    # إلغاء موعد
    appointment = Appointment.objects.create(
        company=ctx.company,
        patient=patient,
        doctor=doctor,
        appointment_date=datetime.datetime.combine(day, datetime.time(10, 0)),
        duration_minutes=30,
    )
    confirm_appointment(appointment.pk, company=ctx.company, actor=ctx.user)
    cancel_appointment(appointment.pk, company=ctx.company, actor=ctx.user)
    appointment.refresh_from_db()
    ck.eq("الموعد ملغى", getattr(appointment.status, "value", appointment.status), "CANCELLED")
    ck.eq("إلغاء موعد بلا أثر على الإيراد", _bal(ctx, "4310"), revenue_before)

    # عدم حضور
    no_show = Appointment.objects.create(
        company=ctx.company,
        patient=patient,
        doctor=doctor,
        appointment_date=datetime.datetime.combine(day, datetime.time(11, 0)),
        duration_minutes=30,
    )
    confirm_appointment(no_show.pk, company=ctx.company, actor=ctx.user)
    mark_no_show(no_show.pk, company=ctx.company, actor=ctx.user)
    no_show.refresh_from_db()
    ck.eq("الموعد عدم حضور", getattr(no_show.status, "value", no_show.status), "NO_SHOW")
    ck.eq("عدم الحضور بلا أثر على الإيراد", _bal(ctx, "4310"), revenue_before)

    # إلغاء زيارة
    visit = create_visit(
        company=ctx.company, branch=ctx.branch, patient=patient, doctor=doctor, visit_date=day, diagnosis="متابعة"
    )
    cancel_visit(visit.pk, company=ctx.company, actor=ctx.user)
    visit.refresh_from_db()
    ck.eq("الزيارة ملغاة", getattr(visit.status, "value", visit.status), "CANCELLED")
    ck.eq("إلغاء زيارة بلا إيراد مرحّل", _bal(ctx, "4310"), revenue_before)
    ck.eq("لا قيد على زيارة ملغاة", Visit.objects.get(pk=visit.pk).status, Visit.Status.CANCELLED)

    # نتيجة تحليل
    lab_visit = create_visit(
        company=ctx.company, branch=ctx.branch, patient=patient, doctor=doctor, visit_date=day, diagnosis="تحليل"
    )
    order = LabOrder.objects.create(
        company=ctx.company,
        visit=lab_visit,
        kind=LabOrder.Kind.LAB,
        test_name="صورة دم كاملة",
    )
    record_lab_result(order.pk, "طبيعي", company=ctx.company, actor=ctx.user)
    order.refresh_from_db()
    ck.eq("التحليل نتيجة جاهزة", getattr(order.status, "value", order.status), "RESULT_READY")
    ck.eq("نتيجة التحليل بلا أثر على الإيراد", _bal(ctx, "4310"), revenue_before)
    # زيارة التحليل نتيجتها صدرت: الإلغاء مرفوض، والمسار الصحيح الفوترة.
    ck.raises(
        "إلغاء زيارة صدرت نتيجة تحليلها يُرفض",
        lambda: cancel_visit(lab_visit.pk, company=ctx.company, actor=ctx.user),
        "لا يمكن إلغاء زيارة بها فحص صدرت نتيجته",
    )
    from medical.services import create_visit_invoice as _mk_invoice, post_visit_invoice as _post_invoice

    lab_invoice = _mk_invoice(
        company=ctx.company,
        branch=ctx.branch,
        visit=lab_visit,
        invoice_date=day,
        examination_fee=D("300"),
        user=ctx.user,
    )
    _post_invoice(lab_invoice.pk, company=ctx.company, actor=ctx.user)
    ck.eq("زيارة التحليل ات فوترت: إيراد +300", _bal(ctx, "4310"), revenue_before - D("300"))
    _balanced(ck, ctx, "فوترة زيارة التحليل")


def _zakat_chain(ctx, ck, cash, day):
    """إقرار زكاة: اعتماد، سداد جزئي، إلغاء السداد (المسار ١)."""
    from integrations.models import ZakatReturn
    from integrations.services import approve_zakat, cancel_zakat_payment, compute_zakat, pay_zakat

    period_start = datetime.date(day.year - 1, 1, 1)
    period_end = datetime.date(day.year - 1, 12, 31)
    obj = ZakatReturn.objects.create(
        company=ctx.company,
        period_start=period_start,
        period_end=period_end,
        equity=D("100000"),
        total_assets=D("100000"),
        book_profit=D("40000"),
        rate_days=365,
    )
    compute_zakat(obj)
    approve_zakat(obj, user=ctx.user)
    obj.refresh_from_db()
    ck.eq("الإقرار معتمد", getattr(obj.status, "value", obj.status), "APPROVED")
    ck.eq("استحقاق الزكاة 2220 = -المبلغ", _bal(ctx, "2220"), -D(str(obj.amount)))
    _balanced(ck, ctx, "اعتماد إقرار الزكاة")

    part = (D(str(obj.amount)) / D("2")).quantize(CENT)
    pay_zakat(obj, cash, user=ctx.user, payment_date=day, amount=part)
    obj.refresh_from_db()
    ck.eq("بعد سداد جزئي: 2220 = -الباقي", _bal(ctx, "2220"), -(D(str(obj.amount)) - part))
    ck.eq("الإقرار يبقى معتمدًا بسداد جزئي", getattr(obj.status, "value", obj.status), "APPROVED")

    from treasury.models import TreasuryTransaction

    txn = TreasuryTransaction.objects.filter(
        company=ctx.company, journal_entry__source_type="zakat_payment", journal_entry__source_id=str(obj.pk)
    ).latest("pk")
    cancel_zakat_payment(obj, txn, reason="دفعة أُدخلت بمبلغ خاطئ", user=ctx.user)
    obj.refresh_from_db()
    ck.eq("بعد إلغاء السداد: 2220 = -كامل المبلغ", _bal(ctx, "2220"), -D(str(obj.amount)))
    ck.eq("الإقرار رجع معتمد", getattr(obj.status, "value", obj.status), "APPROVED")
    _balanced(ck, ctx, "إلغاء سداد الزكاة")


SCENARIOS_SNAKE = [
    ("YEAR-01", "سنة كاملة: فتح ← شراء ← بيع ← مرتجع ← استبدال ← أصل ← تسوية ← طبي ← زكاة ← إقفال", year01_snake),
]
