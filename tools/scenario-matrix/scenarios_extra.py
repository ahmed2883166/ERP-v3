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


SCENARIOS_EXTRA = [
    ("ZAK-01", "زكاة شركة سعودية: خريطة ← إقرار ← اعتماد ← سداد جزئي ← إلغاء ← سداد كامل", zak01_saudi_zakat),
]
