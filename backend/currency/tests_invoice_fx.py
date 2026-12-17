"""اختبارات إعادة تقييم العملة لكل فاتورة مفتوحة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from retail.models import CustomerReceipt, SalesInvoice
from treasury.models import TreasuryAccount

from .models import ExchangeRate, FxInvoiceRevaluation
from .services import (
    invoice_revaluation_preview,
    revaluation_preview,
    reverse_invoice_revaluation,
    revalue_open_invoices,
)
from .tests import make_company


def past_today(days=30):
    """تاريخ مرجعي في الماضي بدل اليوم.

    حارس التاريخ المستقبلي يرفض أي مستند بتاريخ بعد اليوم، وهذه الوحدة تبني
    سيناريوها من اليوم + أيام (تحصيل بعد يومين، دفع بعد ثلاثة)، فتقع في
    المستقبل. الإزاحة ثابتة فتحفظ المسافات بين التواريخ كما هي."""
    return datetime.date.today() - datetime.timedelta(days=days)


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((l.debit - l.credit for l in lines), Decimal("0"))


class InvoiceFxRevaluationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.today = past_today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        # فاتورة بيع 100$ بسعر 40 = 4000، حُصّل نصفها (2000) فيتبقى 50$.
        self.sales = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-USD-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("4000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("100"),
        )
        CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            number="R-1",
            receipt_date=self.today,
            amount=Decimal("2000"),
        )
        # فاتورة شراء 200$ بسعر 40 = 8000 بلا سداد.
        self.purchase = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-USD-1",
            invoice_date=self.today,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("8000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("200"),
        )
        self.tomorrow = self.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.tomorrow, rate=Decimal("50")
        )

    def test_preview_remaining_fc_and_differences(self):
        preview = invoice_revaluation_preview(self.company, self.usd, self.tomorrow)
        by_kind = {d["invoice_kind"]: d for d in preview["details"]}
        # بيع: متبقٍ 50$ × 50 = 2500 مقابل دفتري 2000 → +500 ربح.
        self.assertEqual(by_kind["SALES"]["remaining_fc"], "50.00")
        self.assertEqual(by_kind["SALES"]["difference"], "500.00")
        # شراء: 200$ × 50 = 10000 مقابل 8000 → +2000 زيادة التزام (خسارة).
        self.assertEqual(by_kind["PURCHASE"]["remaining_fc"], "200.00")
        self.assertEqual(by_kind["PURCHASE"]["difference"], "2000.00")
        self.assertEqual(FxInvoiceRevaluation.objects.count(), 0)

    def test_post_same_rate_noop_cumulative_and_reverse(self):
        rows, _ = revalue_open_invoices(self.company, self.usd, self.tomorrow, user=self.user)
        self.assertEqual(len(rows), 2)
        # 1100 مدين 500، 2000 دائن 2000، 4710 دائن 500، 5710 مدين 2000.
        self.assertEqual(gl(self.company, "1100"), Decimal("500"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-2000"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-500"))
        self.assertEqual(gl(self.company, "5720"), Decimal("2000"))
        sales_row = next(r for r in rows if r.invoice_kind == "SALES")
        self.assertEqual(sales_row.cumulative_difference, Decimal("500"))
        # إعادة التشغيل بالسعر نفسه: لا صفوف ولا قيود جديدة.
        rows2, preview2 = revalue_open_invoices(self.company, self.usd, self.tomorrow, user=self.user)
        self.assertEqual(rows2, [])
        self.assertEqual(preview2["invoices_with_difference"], 0)
        self.assertEqual(FxInvoiceRevaluation.objects.count(), 2)
        # سعر أعلى لاحقًا: الفرق الإضافي فقط (تراكمي بلا ازدواج).
        day3 = self.tomorrow + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=day3, rate=Decimal("60"))
        rows3, _ = revalue_open_invoices(self.company, self.usd, day3, user=self.user)
        sales3 = next(r for r in rows3 if r.invoice_kind == "SALES")
        self.assertEqual(sales3.difference, Decimal("500"))  # 50×60 − (2000+500)
        self.assertEqual(sales3.cumulative_difference, Decimal("1000"))
        # عكس آخر صف بيع يعيد أثره من الأرصدة الفعّالة والتراكمي.
        reverse_invoice_revaluation(sales3.pk, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("500"))
        preview4 = invoice_revaluation_preview(self.company, self.usd, day3)
        sales_preview = next(d for d in preview4["details"] if d["invoice_kind"] == "SALES")
        self.assertEqual(sales_preview["cumulative_difference"], "500.00")
        self.assertEqual(sales_preview["difference"], "500.00")

    def test_account_level_revaluation_excludes_ar_ap(self):
        # حتى مع قيود أجنبية على 1100/2000، إعادة تقييم الحساب للخزينة
        # فقط — الذمم لكل فاتورة، فلا ازدواج.
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=self.today,
            description="ذمة دولارية",
            currency=self.usd,
            lines=[
                {
                    "account": get_account(self.company, "1100"),
                    "debit_fc": Decimal("100"),
                    "credit_fc": Decimal("0"),
                },
                {
                    "account": get_account(self.company, "4000"),
                    "debit_fc": Decimal("0"),
                    "credit_fc": Decimal("100"),
                },
            ],
        )
        preview = revaluation_preview(self.company, self.usd, self.tomorrow)
        codes = {d["account_code"] for d in preview["details"]}
        self.assertNotIn("1100", codes)
        self.assertNotIn("2000", codes)

    def test_api_preview_post_list_reverse(self):
        url = "/api/currency/invoice-revaluation/"
        resp = self.client.get(url, {"currency": "USD", "date": str(self.tomorrow)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["invoices_with_difference"], 2)
        resp = self.client.post(url, {"currency": "USD", "date": str(self.tomorrow)}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["posted"], 2)
        resp = self.client.get("/api/currency/invoice-revaluations/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 2)
        row_id = resp.data["results"][0]["id"]
        resp = self.client.post(f"/api/currency/invoice-revaluations/{row_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")


class RealizedFxSettlementTests(TestCase):
    """فرق عملة محقق عند سداد فاتورة أجنبية مخصصة صراحةً."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = past_today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        self.day2 = self.today + datetime.timedelta(days=1)
        self.day3 = self.today + datetime.timedelta(days=2)

    def _journal(self, debit_code, credit_code, amount, entry_date=None):
        from accounting.services import post_journal

        return post_journal(
            company=self.company,
            entry_date=entry_date or self.today,
            description="قيد اختبار",
            lines=[
                {"account": get_account(self.company, debit_code), "debit": amount, "credit": 0},
                {"account": get_account(self.company, credit_code), "debit": 0, "credit": amount},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _lines(self, entry):
        return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account").all()}

    def test_supplier_payment_realized_loss_exact_scenario(self):
        from purchasing.services import create_supplier_payment, purchase_invoice_payment_map

        # شراء 200$ @40 = 8000، إعادة تقييم @42، دفع 100$ @43 = 4300.
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-USD-FX",
            invoice_date=self.today,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("8000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("200"),
        )
        self._journal("1200", "2000", 8000)
        self._journal("1000", "3000", 10000)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day2, rate=Decimal("42"))
        revalue_open_invoices(self.company, self.usd, self.day2, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("43"))
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.day3,
            amount=Decimal("4300"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "4300"}],
        )
        lines = self._lines(payment.treasury_transaction.journal_entry)
        self.assertEqual(lines["2000"], (Decimal("4200"), Decimal("0")))
        self.assertEqual(lines["5710"], (Decimal("100"), Decimal("0")))
        self.assertEqual(lines["1000"], (Decimal("0"), Decimal("4300")))
        allocation = payment.allocations.get()
        self.assertEqual(allocation.amount_fc, Decimal("100"))
        self.assertEqual(allocation.settled_base, Decimal("4000"))
        self.assertEqual(payment.settled_base, Decimal("4000"))
        remaining = purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"]
        # المتبقي بالقيمة الدفترية بعد إعادة التقييم: 100$ المتبقية × 42
        # = 4200 (رصيد 2000 في الدفتر)، لا 4000 بالسعر الأصلي.
        self.assertEqual(remaining, Decimal("4200"))

    def test_customer_receipt_realized_gain(self):
        from retail.services import create_customer_receipt, sales_invoice_payment_map

        # بيع 100$ @40 = 4000، إعادة تقييم @42، تحصيل 50$ @43 = 2150.
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-USD-FX",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("4000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("100"),
        )
        self._journal("1100", "4000", 4000)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day2, rate=Decimal("42"))
        revalue_open_invoices(self.company, self.usd, self.day2, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("43"))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=self.day3,
            allocations=[{"invoice": invoice.pk, "amount": "2150"}],
            created_by=self.user,
        )
        lines = self._lines(receipt.treasury_transaction.journal_entry)
        self.assertEqual(lines["1000"], (Decimal("2150"), Decimal("0")))
        self.assertEqual(lines["1100"], (Decimal("0"), Decimal("2100")))
        self.assertEqual(lines["4710"], (Decimal("0"), Decimal("50")))
        allocation = receipt.allocations.get()
        self.assertEqual(allocation.amount_fc, Decimal("50"))
        self.assertEqual(allocation.settled_base, Decimal("2000"))
        remaining = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"]
        self.assertEqual(remaining, Decimal("2000"))

    def test_reversed_receipt_journal_restores_carrying_before_revalue(self):
        from accounting.services import reverse_journal
        from retail.services import create_customer_receipt

        # بيع 100$ @40 = 4000، إعادة تقييم @42 = 4200 (فرق 200)،
        # تحصيل 50$ @43 بقيمة دفترية 2100 ثم عكس قيد الإيصال من
        # دفتر اليومية: الرصيد يرجع 4200 كاملة، فلا يُخصم نصيب
        # التسوية الملغاة (100) من الفرق عند إعادة التقييم التالية.
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-USD-REV",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("4000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("100"),
        )
        self._journal("1100", "4000", 4000)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day2, rate=Decimal("42"))
        revalue_open_invoices(self.company, self.usd, self.day2, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("43"))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=self.day3,
            allocations=[{"invoice": invoice.pk, "amount": "2150"}],
            created_by=self.user,
        )
        reverse_journal(receipt.treasury_transaction.journal_entry, created_by=self.user)
        preview = invoice_revaluation_preview(self.company, self.usd, self.day3)
        detail = next(d for d in preview["details"] if d["invoice_id"] == invoice.pk)
        # دفتري 4200 لا 4100، والفرق المستحق @43 هو 100 فقط لا 200.
        self.assertEqual(detail["carrying_base"], "4200.00")
        self.assertEqual(detail["difference"], "100.00")
        rows, _ = revalue_open_invoices(self.company, self.usd, self.day3, user=self.user)
        self.assertEqual([r.difference for r in rows], [Decimal("100")])
        self.assertEqual(gl(self.company, "1100"), Decimal("4300"))
