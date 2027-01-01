"""سيناريوهات تكميلية: زكاة شركة سعودية، ومسار مرتبات غير مغطى.

كل سيناريو دالة (ctx, ck) تعمل على قاعدة PostgreSQL حقيقية داخل معاملة
تُلغى في آخرها. الفحص بعد كل خطوة: القيد متوازن، الرصيد بالمبلغ الصح،
والحساب الصح، ومفيش رصيد معلّق المفروض يكون اتقفل.
"""

from __future__ import annotations

import datetime

from harness import D, TODAY, journal_balanced


def _bal(ctx, code, as_of=None):
    from accounting.services import trial_balance

    data = trial_balance(ctx.company, date_to=as_of or TODAY())
    for row in data["rows"]:
        if row["code"] == code:
            return D(str(row["closing_balance"]))
    return D("0")


def _balanced(ck, ctx, label):
    from accounting.services import trial_balance

    closing = trial_balance(ctx.company, date_to=TODAY())["totals"]["closing"]
    ck.eq(f"{label}: الميزان متوازن (مدين = دائن)", closing["debit"], closing["credit"])


def _step(ck, label):
    if not hasattr(ck, "steps"):
        ck.steps = []
    ck.steps.append(label)


# ---------------------------------------------------------------------------
# ١) زكاة شركة سعودية: خريطة → إقرار → اعتماد → سداد جزئي → إلغاء السداد
# ---------------------------------------------------------------------------
def zak01_saudi_zakat(ctx, ck):
    from accounting.services import get_account, seed_default_chart
    from core.services import create_fiscal_year
    from integrations.models import ZakatReturn
    from integrations.services import (
        approve_zakat,
        cancel_zakat_payment,
        compute_zakat,
        confirm_zakat_mapping,
        pay_zakat,
        seed_zakat_roles,
    )
    from modules.services import activate_core_modules
    from treasury.models import TreasuryAccount, TreasuryTransaction

    _step(ck, "شركة سعودية ودليل حسابات")
    # الشركة الافتراضية في Ctx مصرية؛ السيناريو يبني شركة سعودية بنفس المستخدم.
    from core.models import User
    from core.services import create_company_with_setup
    from permissions.services import assign_role, seed_default_roles

    company = create_company_with_setup(name=f"زكاة {ctx.tag}", currency_code="SAR", country="SA")
    seed_default_chart(company)
    activate_core_modules(company)
    branch = company.branches.filter(is_main=True).first()
    roles = seed_default_roles(company)
    user = User.objects.create_user(
        username=f"zak{ctx.tag}", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, TODAY().year - 1)
    create_fiscal_year(company, TODAY().year)
    ctx.company, ctx.branch, ctx.user = company, branch, user

    approver = User.objects.create_user(
        username=f"zakappr{ctx.tag}", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(approver, roles["admin"], company, branch)

    cash = TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name="خزينة الزكاة",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        opening_balance=D("500000"),
        current_balance=D("500000"),
    )
    ck.true("الشركة سعودية", company.country == "SA", company.country)
    _balanced(ck, ctx, "الافتتاح")

    _step(ck, "خريطة الحسابات الزكوية")
    seeded = seed_zakat_roles(company)
    confirm_zakat_mapping(company, user=user)
    # الأدوار تُبذر فقط لو دليل الشركة مطابق حرفيًا لدليل حزمة البلد؛ غير ذلك
    # تبقى الخريطة «مؤكَّدة يدويًا» — تُسجَّل النتيجة ولا تُعدّ فشلًا.
    ck.notes = getattr(ck, "notes", [])
    ck.notes.append(f"أدوار الزكاة المبذورة: {seeded}")

    _step(ck, "إقرار زكاة السنة")
    period_start = datetime.date(TODAY().year - 1, 1, 1)
    period_end = datetime.date(TODAY().year - 1, 12, 31)
    obj = ZakatReturn.objects.create(
        company=company,
        period_start=period_start,
        period_end=period_end,
        equity=D("1000000"),
        total_assets=D("1000000"),
        book_profit=D("400000"),
        rate_days=365,
        created_by=user,
    )
    compute_zakat(obj)
    obj.save()
    amount = D(str(obj.amount))
    ck.true("الزكاة المستحقة > 0", amount > D("0"), amount)

    _step(ck, "اعتماد الإقرار (قيد الاستحقاق)")
    approve_zakat(obj, user=approver)
    obj.refresh_from_db()
    ck.eq("الإقرار معتمد", str(obj.status), ZakatReturn.Status.APPROVED)
    ck.eq("استحقاق الزكاة 2220 = -المبلغ", _bal(ctx, "2220"), -amount)
    ck.eq("مصروف الزكاة 6220 = المبلغ", _bal(ctx, "6220"), amount)
    ck.true("قيد الاستحقاق متوازن", journal_balanced(ctx, "zakat_return", obj.pk)[0] is True)
    _balanced(ck, ctx, "اعتماد الإقرار")

    _step(ck, "سداد جزئي")
    part = (amount / D("2")).quantize(D("0.01"))
    cash_before = cash.current_balance
    pay_zakat(obj, cash, user=user, payment_date=period_end, amount=part)
    obj.refresh_from_db()
    cash.refresh_from_db()
    ck.eq("بعد السداد الجزئي: 2220 = -الباقي", _bal(ctx, "2220"), -(amount - part))
    ck.eq("الخزينة نقصت بالمسدَّد", D(str(cash.current_balance)), D(str(cash_before)) - part)
    ck.eq("الإقرار يبقى معتمدًا", str(obj.status), ZakatReturn.Status.APPROVED)
    _balanced(ck, ctx, "السداد الجزئي")

    _step(ck, "إلغاء السداد (عكس الحركة والقيد)")
    txn = (
        TreasuryTransaction.objects.filter(
            company=company, journal_entry__source_type="zakat_payment", journal_entry__source_id=str(obj.pk)
        )
        .order_by("-pk")
        .first()
    )
    ck.true("حركة سداد موجودة", txn is not None, "لا حركة سداد")
    cancel_zakat_payment(obj, txn, reason="دفعة بمبلغ خاطئ", user=user)
    obj.refresh_from_db()
    cash.refresh_from_db()
    ck.eq("بعد الإلغاء: 2220 = -كامل المستحق", _bal(ctx, "2220"), -amount)
    ck.eq("بعد الإلغاء: الخزينة رجعت لما قبل السداد", D(str(cash.current_balance)), D(str(cash_before)))
    ck.eq("الإقرار رجع معتمد", str(obj.status), ZakatReturn.Status.APPROVED)
    ck.eq("قيد السداد لم يبقَ مرحّلًا", obj.payment_entry_id, None)
    _balanced(ck, ctx, "إلغاء السداد")

    _step(ck, "سداد كامل")
    pay_zakat(obj, cash, user=user, payment_date=period_end)
    obj.refresh_from_db()
    ck.eq("الإقرار مسدد", str(obj.status), ZakatReturn.Status.PAID)
    ck.eq("2220 اتقفل", _bal(ctx, "2220"), D("0"))
    _balanced(ck, ctx, "السداد الكامل")


# ---------------------------------------------------------------------------
# ٢) مرتبات — تصفية نهاية الخدمة ودفعها (المسار G)
# ---------------------------------------------------------------------------
def pay01_eos_settlement(ctx, ck):
    """مكافأة → خصم سلف → ترحيل → صرف من الخزينة → قفل ملف الموظف."""
    import datetime as dt

    from accounting.services import get_account, seed_default_chart
    from core.models import User
    from core.services import create_company_with_setup, create_fiscal_year
    from hr.models import Employee, EmployeeContract, EmployeeLoan, EndOfServiceSettlement
    from hr.services import (
        create_eos_settlement,
        disburse_loan,
        pay_eos_settlement,
        post_eos_settlement,
    )
    from modules.services import activate_core_modules
    from permissions.services import assign_role, seed_default_roles
    from treasury.models import TreasuryAccount

    _step(ck, "شركة وموظف بخمس سنوات خدمة")
    # شركة سعودية: مكافأة نهاية الخدمة لها أساس قانوني واضح (م84/85)،
    # وشركة مصرية بالاستقالة مكافأتها صفر بحكم القانون لا بحكم البرنامج.
    company = create_company_with_setup(name=f"تصفية {ctx.tag}", currency_code="SAR", country="SA")
    seed_default_chart(company)
    activate_core_modules(company)
    branch = company.branches.filter(is_main=True).first()
    roles = seed_default_roles(company)
    user = User.objects.create_user(
        username=f"eos{ctx.tag}", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    # السنة السابقة مفتوحة كمان: صرف السلفة مؤرَّخ قبل اليوم بتسعين يومًا،
    # فبعد عبور رأس السنة يقع في سنة مالية سابقة بلا فترة مفتوحة فيتوقف
    # الترحيل بـ«لا توجد فترة محاسبية مفتوحة».
    create_fiscal_year(company, TODAY().year - 1)
    create_fiscal_year(company, TODAY().year)
    ctx.company, ctx.branch, ctx.user = company, branch, user

    cash = TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name="خزينة التصفية",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        opening_balance=D("200000"),
        current_balance=D("200000"),
    )
    hire = dt.date(TODAY().year - 5, 1, 1)
    employee = Employee.objects.create(
        company=company,
        branch=branch,
        code=f"EOS-{ctx.tag}",
        full_name_ar="موظف التصفية",
        hire_date=hire,
        basic_salary=D("10000"),
        insurance_wage=D("10000"),
    )
    from hr.services import assign_default_components

    assign_default_components(employee)
    EmployeeContract.objects.create(
        employee=employee,
        contract_type=Employee.ContractType.PERMANENT,
        start_date=hire,
        salary=D("10000"),
    )
    status_before = str(employee.employment_status)
    ck.true("الموظف على رأس العمل قبل التصفية", status_before not in ("resigned", "retired", "terminated"), status_before)
    _balanced(ck, ctx, "الافتتاح")

    _step(ck, "سلفة قائمة تُخصم من التسوية")
    loan = EmployeeLoan.objects.create(
        employee=employee,
        company=company,
        reference=f"LN-{ctx.tag}",
        issue_date=TODAY() - dt.timedelta(days=90),
        principal=D("6000"),
        installment_count=6,
        installment_amount=D("1000"),
        outstanding_balance=D("6000"),
        receivable_account=get_account(company, "1150"),
    )
    disburse_loan(loan, cash, actor=user, disbursement_date=TODAY() - dt.timedelta(days=90))
    loan.refresh_from_db()
    ck.true("السلفة مصروفة", loan.disbursement_transaction_id is not None, loan.pk)
    ck.eq("ذمة السلفة 1150 = 6000", _bal(ctx, "1150"), D("6000"))
    _balanced(ck, ctx, "صرف السلفة")

    _step(ck, "تسوية نهاية الخدمة (مسودة)")
    settlement = create_eos_settlement(
        employee,
        termination_date=TODAY(),
        reason="termination",
        actor=user,
        branch=branch,
    )
    settlement.refresh_from_db()
    eos = D(str(settlement.eos_amount))
    deduction = D(str(settlement.loan_deduction))
    net = D(str(settlement.net_amount))
    ck.true("مكافأة نهاية الخدمة > 0", eos > D("0"), eos)
    ck.eq("خصم السلفة من التسوية", deduction, D("6000"))
    leave_pay = D(str(settlement.unused_leave_amount))
    ck.eq("الصافي = المكافأة + بدل الإجازات − السلفة", net, eos + leave_pay - deduction)
    ck.eq("التسوية مسودة قبل الترحيل", str(settlement.status), EndOfServiceSettlement.Status.DRAFT)

    _step(ck, "الترحيل المحاسبي للتسوية")
    post_eos_settlement(settlement.pk, actor=user, branch=branch)
    settlement.refresh_from_db()
    ck.eq("التسوية مرحّلة", str(settlement.status), EndOfServiceSettlement.Status.POSTED)
    ck.eq("التزام التسوية 2200 = -الصافي", _bal(ctx, "2200"), -net)
    ck.eq("ذمة السلفة اتقفلت بالخصم", _bal(ctx, "1150"), D("0"))
    ck.true("قيد التسوية متوازن", journal_balanced(ctx, "eos_settlement", settlement.pk)[0] is True)
    _balanced(ck, ctx, "ترحيل التسوية")

    _step(ck, "الصرف من الخزينة")
    cash.refresh_from_db()
    cash_before = D(str(cash.current_balance))
    pay_eos_settlement(settlement.pk, treasury_account=cash, actor=user, branch=branch, payment_date=TODAY())
    settlement.refresh_from_db()
    cash.refresh_from_db()
    ck.eq("التسوية مصروفة", str(settlement.status), EndOfServiceSettlement.Status.PAID)
    ck.eq("2200 اتقفل", _bal(ctx, "2200"), D("0"))
    ck.eq("الخزينة نقصت بالصافي", D(str(cash.current_balance)), cash_before - net)
    _balanced(ck, ctx, "صرف التسوية")

    _step(ck, "قفل ملف الموظف")
    employee.refresh_from_db()
    ck.true(
        "الموظف خرج من الخدمة",
        str(employee.employment_status) != status_before,
        employee.employment_status,
    )
    ck.raises(
        "تسوية تانية لنفس الموظف مرفوضة",
        lambda: create_eos_settlement(employee, termination_date=TODAY(), reason="resignation", actor=user, branch=branch),
        "توجد تسوية نهاية خدمة مسجلة لهذا الموظف من قبل",
    )


SCENARIOS_EXTRA = [
    ("ZAK-01", "زكاة شركة سعودية: خريطة ← إقرار ← اعتماد ← سداد جزئي ← إلغاء ← سداد كامل", zak01_saudi_zakat),
    ("PAY-01", "مرتبات/نهاية خدمة: مكافأة ← خصم سلف ← ترحيل ← صرف ← قفل الملف", pay01_eos_settlement),
]
