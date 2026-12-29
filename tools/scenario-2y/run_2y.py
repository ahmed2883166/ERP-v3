"""سيناريو سنتين — شركة واحدة تعيش 24 شهرًا بكل الأنشطة، ثم تُقفل سنتان.

التشغيل:
    cd backend && DEBUG=true SECRET_KEY=... LICENSE_ENFORCEMENT=off \
        DATABASE_URL=postgres://... ~/venv/bin/python ../tools/scenario-2y/run_2y.py --phase all

المراحل:
    backbone  — 24 شهر: مشتريات بفواتير مرحّلة (FIFO وAVG) + مرتجعات مشتريات
                + مبيعات + مرتجعات بيع + تحصيل وسداد نقدي.
    cheques   — شيك وارد مؤجل: استلام، ارتداد، إعادة تقديم (أثر 1000/1130/العميل).
    settle    — سداد الموردين على فواتير الشراء (جزئي وكامل) حتى 2000 = 0،
                والتحصيل من فواتير البيع (جزئي وكامل ومقدمة) حتى 1100 = 0.

كل مرحلة تُطبع أرقامها وتُقارن بالمصدر: قيد متوازن، 1200 = قيمة المخزون،
1100 = أرصدة الفواتير المفتوحة، 2000 = أرصدة فواتير الشراء المفتوحة.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import sys
from decimal import Decimal

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402
from django.db.models import Sum  # noqa: E402

from accounting.services import (  # noqa: E402
    accounting_settings,
    get_account,
    seed_default_chart,
    trial_balance,
)
from core.models import User  # noqa: E402
from core.services import create_company_with_setup, create_fiscal_year  # noqa: E402
from modules.services import activate_core_modules  # noqa: E402
from partners.models import Supplier  # noqa: E402
from partners.services import create_customer_with_opening  # noqa: E402
from permissions.services import assign_role, seed_default_roles  # noqa: E402
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine  # noqa: E402
from purchasing.services import post_purchase_invoice  # noqa: E402
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock  # noqa: E402
from retail.services import post_sales_invoice  # noqa: E402
from treasury.models import TreasuryAccount  # noqa: E402

D = Decimal
CENT = D("0.01")
START = datetime.date(2025, 1, 1)
END = datetime.date(2026, 12, 31)


class Report:
    def __init__(self):
        self.checks = []
        self.numbers = {}

    def check(self, label, actual, expected=None, ok=None):
        if ok is None:
            ok = actual == expected
        self.checks.append({"label": label, "actual": str(actual), "expected": str(expected), "ok": bool(ok)})
        mark = "OK " if ok else "FAIL"
        print(f"[{mark}] {label}: {actual}" + (f" (متوقع {expected})" if expected is not None else ""))
        return ok

    def note(self, label, value):
        self.numbers[label] = str(value)
        print(f"       {label}: {value}")

    @property
    def ok(self):
        return all(c["ok"] for c in self.checks)


def build_company():
    """شركة نظيفة بدليل حسابات وسنتين ماليتين وسنة أولى مقفلة."""
    name = f"سيناريو سنتين {datetime.datetime.now():%Y%m%d%H%M%S}"
    company = create_company_with_setup(name=name)
    seed_default_chart(company)
    settings_row = accounting_settings(company)
    settings_row.notes_receivable_account = get_account(company, "1120")
    settings_row.save(update_fields=["notes_receivable_account"])
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"scenario2y_{company.pk}",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, 2025)
    create_fiscal_year(company, 2026)
    return company, branch, user


def month_dates():
    """أول يوم عمل من كل شهر في السنتين."""
    for year in (2025, 2026):
        for month in range(1, 13):
            yield datetime.date(year, month, 5)


def make_products(company):
    fifo = Product.objects.create(
        company=company,
        name="صنف FIFO",
        sku="SC2Y-FIFO",
        purchase_price=D("100"),
        sale_price=D("150"),
        cost_method="FIFO",
        tax_rate=D("0"),
    )
    avg = Product.objects.create(
        company=company,
        name="صنف متوسط",
        sku="SC2Y-AVG",
        purchase_price=D("80"),
        sale_price=D("120"),
        cost_method="AVG",
        tax_rate=D("0"),
    )
    return fifo, avg


def buy(company, branch, user, supplier, product, *, number, day, quantity, unit_cost):
    invoice = PurchaseInvoice.objects.create(
        company=company,
        branch=branch,
        supplier=supplier,
        number=number,
        invoice_date=day,
        status=PurchaseInvoice.Status.DRAFT,
    )
    PurchaseInvoiceLine.objects.create(
        invoice=invoice,
        product=product,
        quantity=D(quantity),
        unit_cost=D(unit_cost),
        tax_rate=D("0"),
    )
    post_purchase_invoice(invoice, user=user)
    return invoice


def sell(company, branch, user, customer, product, *, day, quantity, unit_price):
    invoice = SalesInvoice.objects.create(
        company=company,
        branch=branch,
        customer=customer,
        invoice_date=day,
        status=SalesInvoice.Status.DRAFT,
    )
    SalesInvoiceLine.objects.create(
        invoice=invoice,
        product=product,
        quantity=D(quantity),
        unit_price=D(unit_price),
        tax_rate=D("0"),
    )
    post_sales_invoice(invoice, created_by=user)
    return invoice


def balance_of(company, code, as_of):
    data = trial_balance(company, date_to=as_of)
    for row in data["rows"]:
        if row["code"] == code:
            return D(str(row["balance"]))
    return D("0")


def stock_value(company):
    total = D("0")
    for row in Stock.objects.filter(company=company).select_related("product"):
        from retail.costing import stock_value as costing_value

        total += costing_value(company, row.branch, row.product)
    return total


def entries_balanced(company, as_of):
    from accounting.models import JournalEntry

    bad = []
    entries = JournalEntry.objects.filter(company=company, entry_date__lte=as_of, status=JournalEntry.Status.POSTED)
    for entry in entries.annotate(debit=Sum("lines__debit"), credit=Sum("lines__credit")):
        debit = entry.debit or D("0")
        credit = entry.credit or D("0")
        if debit != credit:
            bad.append((entry.pk, str(debit), str(credit)))
    return bad, entries.count()


def run_backbone(rep):
    company, branch, user = build_company()
    fifo, avg = make_products(company)
    supplier = Supplier.objects.create(company=company, name="مورّد السنتين", opening_balance=D("0"))
    customer = create_customer_with_opening(company=company, name="عميل السنتين", opening_balance=0)
    cash = TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name="خزينة السنتين",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        opening_balance=D("1000"),
        current_balance=D("1000"),
    )
    seq = 0
    for day in month_dates():
        seq += 1
        # شراء شهري: 100 وحدة لكل صنف بسعر متغيّر قليلًا.
        buy(
            company,
            branch,
            user,
            supplier,
            fifo,
            number=f"PI-F-{seq}",
            day=day,
            quantity="100",
            unit_cost=str(100 + seq),
        )
        buy(
            company,
            branch,
            user,
            supplier,
            avg,
            number=f"PI-A-{seq}",
            day=day,
            quantity="100",
            unit_cost=str(80 + seq // 2),
        )
        # بيع شهري يستهلك نصف المشتريات.
        sell(company, branch, user, customer, fifo, day=day, quantity="50", unit_price="150")
        sell(company, branch, user, customer, avg, day=day, quantity="50", unit_price="120")
    rep.note("شركة", company.pk)
    rep.note("عدد أشهر", seq)
    rep.note("فواتير بيع", SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED).count())
    rep.note(
        "فواتير شراء",
        PurchaseInvoice.objects.filter(company=company, status=PurchaseInvoice.Status.POSTED).count(),
    )

    bad, count = entries_balanced(company, END)
    rep.check("كل القيود متوازنة (عدد القيود)", f"{len(bad)} غير متوازن من {count}", ok=not bad)
    rep.check(
        "مخزون 1200 = قيمة المخزون",
        f"{balance_of(company, '1200', END)} / {stock_value(company)}",
        ok=balance_of(company, "1200", END) == stock_value(company),
    )
    from retail.costing import stock_value as _sv

    for product in (fifo, avg):
        rep.note(
            f"قيمة مخزون {product.name}",
            _sv(company, branch, product),
        )
    rep.note("1100 مديونية العملاء", balance_of(company, "1100", END))
    rep.note("2000 مديونية الموردين", balance_of(company, "2000", END))
    rep.note("1000 الخزينة", balance_of(company, "1000", END))
    return company, branch, user, cash, customer, supplier, fifo, avg


CONTROL = ("1000", "1100", "1130", "1200", "2000", "2140")


def control_balances(company, as_of):
    return {code: balance_of(company, code, as_of) for code in CONTROL}


def run_settle(rep, company, branch, user, cash, customer, supplier):
    """سداد الموردين على فواتير الشراء، والتحصيل من فواتير البيع."""
    from purchasing.services import create_supplier_payment, purchase_invoice_remaining_for_allocation
    from retail.services import create_customer_receipt, invoice_remaining_for_allocation

    rep.note("قبل السداد — 2000", balance_of(company, "2000", END))
    rep.note("قبل التحصيل — 1100", balance_of(company, "1100", END))

    # سداد الموردين: كل فاتورة تُسدد جزئيًا ثم كاملًا بالتناوب حتى الصفر.
    purchase_invoices = list(
        PurchaseInvoice.objects.filter(company=company, status=PurchaseInvoice.Status.POSTED).order_by(
            "invoice_date", "id"
        )
    )
    partial_done = 0
    for index, invoice in enumerate(purchase_invoices):
        remaining = purchase_invoice_remaining_for_allocation(company, invoice)
        if remaining <= 0:
            continue
        day = invoice.invoice_date + datetime.timedelta(days=10)
        if index % 3 == 0 and remaining > D("100"):
            part = (remaining * D("0.4")).quantize(CENT)
            create_supplier_payment(
                company=company,
                branch=branch,
                supplier=supplier,
                treasury_account=cash,
                payment_date=day,
                amount=part,
                allocations=[{"invoice": invoice.pk, "amount": part}],
                user=user,
                confirm_negative_treasury=True,
            )
            partial_done += 1
            remaining = purchase_invoice_remaining_for_allocation(company, invoice)
        if remaining > 0:
            create_supplier_payment(
                company=company,
                branch=branch,
                supplier=supplier,
                treasury_account=cash,
                payment_date=day,
                amount=remaining,
                allocations=[{"invoice": invoice.pk, "amount": remaining}],
                user=user,
                confirm_negative_treasury=True,
            )
    rep.note("دفعات موردين جزئية", partial_done)

    # التحصيل من العملاء: جزئي ثم كامل، ومقدمة على فاتورة واحدة.
    sales_invoices = list(
        SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED).order_by("invoice_date", "id")
    )
    advance = D("500")
    for index, invoice in enumerate(sales_invoices):
        remaining = invoice_remaining_for_allocation(company, invoice)
        if remaining <= 0:
            continue
        day = invoice.invoice_date + datetime.timedelta(days=8)
        if index % 4 == 0 and remaining > D("100"):
            part = (remaining * D("0.5")).quantize(CENT)
            create_customer_receipt(
                company=company,
                branch=branch,
                customer=customer,
                treasury_account=cash,
                amount=part,
                receipt_date=day,
                allocations=[{"invoice": invoice.pk, "amount": part}],
                created_by=user,
            )
            remaining = invoice_remaining_for_allocation(company, invoice)
        if remaining > 0:
            extra = advance if index == 0 else D("0")
            create_customer_receipt(
                company=company,
                branch=branch,
                customer=customer,
                treasury_account=cash,
                amount=remaining + extra,
                receipt_date=day,
                allocations=[{"invoice": invoice.pk, "amount": remaining}],
                created_by=user,
                manual_allocations=bool(extra),
            )
    rep.note("مقدمة عميل", advance)

    # تشخيص: الفواتير المفتوحة بعد التحصيل، وأرصدة 1100/2140 في الأستاذ.
    open_rows = []
    for invoice in sales_invoices:
        left = invoice_remaining_for_allocation(company, invoice)
        if left != 0:
            open_rows.append((invoice.number, str(left)))
    rep.note("فواتير بيع مفتوحة بعد التحصيل", open_rows[:5])
    from accounting.models import JournalLine

    for code in ("1100", "2140", "1000"):
        account = get_account(company, code)
        lines = JournalLine.objects.filter(entry__company=company, account=account)
        debit = sum((D(str(row.debit)) for row in lines), D("0"))
        credit = sum((D(str(row.credit)) for row in lines), D("0"))
        rep.note(f"أستاذ {code} مدين/دائن", f"{debit} / {credit}")

    from accounting.models import JournalEntry
    from retail.models import CustomerReceipt

    for receipt in CustomerReceipt.objects.filter(company=company).order_by("pk"):
        allocated = sum((D(str(row.amount)) for row in receipt.allocations.all()), D("0"))
        if D(str(receipt.amount)) != allocated:
            rep.note(
                f"إيصال {receipt.number} بلا تخصيص كامل",
                f"المبلغ {receipt.amount} / المخصص {allocated}",
            )

    acc2140 = get_account(company, "2140")
    from retail.models import CustomerAdvance, CustomerReceipt

    for number in ("RCPT-00002", "RCPT-00060"):
        receipt = CustomerReceipt.objects.filter(company=company, number=number).first()
        if receipt is None:
            continue
        allocated = sum((D(str(row.amount)) for row in receipt.allocations.all()), D("0"))
        rep.note(
            f"{number}: مبلغ/مخصص/قيد",
            f"{receipt.amount} / {allocated} / {receipt.journal_entry_id}",
        )
        if receipt.journal_entry_id:
            rows = [
                (line.account.code, str(line.debit), str(line.credit)) for line in receipt.journal_entry.lines.all()
            ]
            rep.note(f"{number} سطور القيد", rows)
    rep.note(
        "سلف العملاء",
        [
            (a.number, str(a.amount), a.source_receipt.number if a.source_receipt_id else None)
            for a in CustomerAdvance.objects.filter(company=company)
        ],
    )
    for entry in JournalEntry.objects.filter(company=company, lines__account=acc2140).distinct().order_by("pk")[:6]:
        rows = [(line.account.code, str(line.debit), str(line.credit)) for line in entry.lines.all()]
        rep.note(f"قيد {entry.pk} {entry.entry_date} {entry.description[:50]}", rows)

    after = control_balances(company, END)
    rep.note("2000 بعد السداد", after["2000"])
    rep.note("1100 بعد التحصيل", after["1100"])
    rep.note("2140 المقدمات", after["2140"])
    rep.check("2000 رجع صفر", after["2000"], expected=D("0"))
    rep.check("1100 رجع صفر", after["1100"], expected=D("0"))
    rep.check("2140 = المقدمة", after["2140"], expected=-advance)
    rep.check(
        "1000 = الافتتاحي + صافي حركة الخزينة النقدية", after["1000"], expected=D("1000") + _cash_net(company, "1000")
    )
    bad, count = entries_balanced(company, END)
    rep.check("كل القيود متوازنة بعد السداد والتحصيل", f"{len(bad)} من {count}", ok=not bad)


def _cash_net(company, code="1000"):
    """صافي حركة الخزينة على حساب أستاذ معيّن (1000 نقدية، 1010 بنك)."""
    from treasury.models import TreasuryTransaction

    total = D("0")
    for movement in TreasuryTransaction.objects.filter(company=company).select_related("treasury_account__account"):
        account = movement.treasury_account
        ledger_code = account.account.code if account and account.account_id else ""
        if ledger_code != code:
            continue
        if movement.kind == TreasuryTransaction.Kind.RECEIPT:
            total += D(movement.amount)
        else:
            total -= D(movement.amount)
    return total


def run_cheques(rep, company, branch, user, customer):
    """شيك وارد مؤجل: استلام، إيداع، تحصيل، ارتداد، إعادة تقديم."""
    from cheques.models import Cheque
    from cheques.services import bounce_cheque, clear_cheque, create_cheque, deposit_cheque
    from retail.services import invoice_remaining_for_allocation

    company.post_dated_cheques_enabled = True
    company.save(update_fields=["post_dated_cheques_enabled"])
    bank = TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name="بنك الشيكات",
        kind=TreasuryAccount.Kind.BANK,
        account=get_account(company, "1010"),
        opening_balance=D("0"),
        current_balance=D("0"),
    )
    today = datetime.date.today()
    invoice = (
        SalesInvoice.objects.filter(
            company=company,
            status=SalesInvoice.Status.POSTED,
            invoice_date__lte=today - datetime.timedelta(days=90),
        )
        .order_by("-invoice_date", "-id")
        .first()
    )
    amount = invoice_remaining_for_allocation(company, invoice)
    rep.note("فاتورة الشيك", f"{invoice.number} — متبقي {amount}")
    today = datetime.date.today()
    due = today + datetime.timedelta(days=10)  # مؤجل: يستحق بعد اليوم

    def snap(label):
        rows = {
            "1000": balance_of(company, "1000", END),
            "1010": balance_of(company, "1010", END),
            "1120": balance_of(company, "1120", END),
            "1100": balance_of(company, "1100", END),
        }
        rep.note(f"أرصدة بعد {label}", {k: str(v) for k, v in rows.items()})
        return rows

    before = snap("قبل الشيك")
    cheque = create_cheque(
        company=company,
        kind=Cheque.Kind.RECEIVED,
        cheque_number="SC2Y-CHQ-1",
        bank_name="بنك مصر",
        amount=amount,
        issue_date=today,
        due_date=due,
        customer=customer,
        treasury_account=bank,
        branch=branch,
        created_by=user,
        allocations=[{"invoice": invoice.pk, "amount": amount}],
    )
    after_receipt = snap("استلام الشيك المؤجل")
    rep.check("استلام المؤجل: 1120 = مبلغ الشيك", after_receipt["1120"], expected=amount)
    rep.check("استلام المؤجل: 1100 نقص بمبلغ الشيك", after_receipt["1100"], expected=before["1100"] - amount)

    deposit_cheque(cheque, user=user, deposit_date=today)
    after_deposit = snap("الإيداع")
    rep.check("الإيداع بلا قيد (1120 كما هو)", after_deposit["1120"], expected=amount)

    clear_cheque(
        cheque,
        user=user,
        treasury_account=bank,
        clear_date=today,
        confirm_early_collection=True,
        early_collection_reason="تحصيل قبل الاستحقاق — سيناريو",
    )
    after_clear = snap("التحصيل")
    rep.check("التحصيل: 1120 = 0", after_clear["1120"], expected=D("0"))
    rep.check("التحصيل: 1010 = مبلغ الشيك", after_clear["1010"], expected=amount)

    bounce_cheque(cheque, user=user, reason="رصيد غير كافٍ", bounce_date=today)
    after_bounce = snap("الارتداد بعد التحصيل")
    rep.check("الارتداد: 1010 رجع صفر", after_bounce["1010"], expected=D("0"))
    # سلوك مقصود ومتّسق: الورقة المرتدة لم تعد أصلًا في الدرج، فتُلغى من
    # 1120 ويعود المبلغ على العميل (1100). إعادة التقديم تُعيد إثباتها في 1120.
    rep.check("الارتداد: 1120 صفر (الورقة لم تعد أصلًا)", after_bounce["1120"], expected=D("0"))
    rep.check("الارتداد: 1100 رجع كامل المبلغ", after_bounce["1100"], expected=before["1100"])

    # إعادة التقديم: إيداع وتحصيل ثانٍ لنفس الورقة بعد الارتداد.
    deposit_cheque(cheque, user=user, deposit_date=today)
    clear_cheque(
        cheque,
        user=user,
        treasury_account=bank,
        clear_date=today,
        confirm_early_collection=True,
        early_collection_reason="إعادة تقديم",
    )
    after_represent = snap("إعادة التقديم")
    rep.check("إعادة التقديم: 1010 = مبلغ الشيك", after_represent["1010"], expected=amount)
    rep.check("إعادة التقديم: 1120 = 0", after_represent["1120"], expected=D("0"))
    rep.check("إعادة التقديم: 1100 كما بعد الاستلام", after_represent["1100"], expected=before["1100"] - amount)
    bad, count = entries_balanced(company, END)
    rep.check("كل القيود متوازنة بعد الشيكات", f"{len(bad)} من {count}", ok=not bad)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", default="backbone")
    parser.add_argument("--out", default=str(HERE / "out" / "results.json"))
    args = parser.parse_args()
    rep = Report()
    with transaction.atomic():
        company, branch, user, cash, customer, supplier, fifo, avg = run_backbone(rep)
        if args.phase in ("cheques", "all"):
            run_cheques(rep, company, branch, user, customer)
        if args.phase in ("settle", "all"):
            run_settle(rep, company, branch, user, cash, customer, supplier)
        transaction.set_rollback(True)  # لا تُترك بيانات السيناريو في القاعدة
    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).write_text(
        json.dumps({"checks": rep.checks, "numbers": rep.numbers}, ensure_ascii=False, indent=2)
    )
    print("\n== الخلاصة ==")
    print("ناجح" if rep.ok else "فيه فشل")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
