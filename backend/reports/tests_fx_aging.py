"""أعمار الذمم بعملة أجنبية بالقيمة الدفترية (لا بالنقد/الأصلي) +
حساب مخصص متداول في النسبة الجارية."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import effective_journal_lines, get_account, post_journal
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from currency.tests import make_company
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reports.services import ap_aging, ar_aging, financial_ratios
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from treasury.models import TreasuryAccount


def past_today(days=30):
    """تاريخ مرجعي في الماضي بدل اليوم.

    حارس التاريخ المستقبلي يرفض أي مستند بتاريخ بعد اليوم، وهذه الوحدة تبني
    سيناريوها من اليوم + أيام (تسوية بعد يوم، إعادة تقييم بعد يومين)، فتقع
    في المستقبل. الإزاحة ثابتة فتحفظ المسافات بين التواريخ كما هي."""
    return datetime.date.today() - datetime.timedelta(days=days)



def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class FxAgingTests(TestCase):
    """فاتورة أجنبية أُعيد تقييمها ثم سُدد جزء منها: الأعمار = القيمة
    الدفترية للمتبقي = رصيد 1100/2000 (لا الأصلي − النقد)."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = past_today()
        self.next_day = self.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.next_day, rate=Decimal("42")
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-FX-AGE",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="FX-AGE-1",
            purchase_price=Decimal("200"),
            sale_price=Decimal("300"),
            cost_method="FIFO",
        )

    def _sales_invoice_200_usd(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-FX-AGE",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _purchase_invoice_200_usd(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-AGE",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def test_ar_aging_revalued_partial_receipt_matches_gl_1100(self):
        # 200$ @40 = 8000؛ إعادة تقييم @42 → 8400؛ تحصيل 100$ نقدًا
        # 4200 (دفترية مسددة 4200) → المتبقي الدفتري 4200 = رصيد 1100.
        # بالأصلي − النقد كانت الأعمار ستظهر 8000 − 4200 = 3800.
        invoice = self._sales_invoice_200_usd()
        self.assertEqual(gl(self.company, "1100"), Decimal("8000"))
        revalue_open_invoices(self.company, self.usd, self.next_day, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("8400"))
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4200"),
            receipt_date=self.next_day,
            allocations=[{"invoice": invoice.pk, "amount": "4200", "amount_fc": "100"}],
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("4200"))
        result = ar_aging(self.company, self.next_day)
        self.assertEqual(Decimal(result["total"]), Decimal("4200.00"))
        self.assertEqual(Decimal(result["buckets"]["1_30"]), Decimal("4200.00"))
        self.assertEqual(len(result["customers"]), 1)
        self.assertEqual(Decimal(result["customers"][0]["total"]), Decimal("4200.00"))

    def test_ap_aging_revalued_partial_payment_matches_gl_2000(self):
        # مرآة المورّد: 200$ @40 = 8000؛ إعادة تقييم @42 → 8400؛ دفعة
        # 100$ نقدًا 4200 → المتبقي الدفتري 4200 = رصيد 2000 (دائن).
        invoice = self._purchase_invoice_200_usd()
        self.assertEqual(gl(self.company, "2000"), Decimal("-8000"))
        revalue_open_invoices(self.company, self.usd, self.next_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-8400"))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.next_day,
            amount=Decimal("4200"),
            allocations=[{"invoice": invoice.pk, "amount": "4200", "amount_fc": "100"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("-4200"))
        result = ap_aging(self.company, self.next_day)
        self.assertEqual(Decimal(result["total"]), Decimal("4200.00"))
        self.assertEqual(Decimal(result["buckets"]["1_30"]), Decimal("4200.00"))
        self.assertEqual(len(result["suppliers"]), 1)
        self.assertEqual(Decimal(result["suppliers"][0]["total"]), Decimal("4200.00"))


class CustomCurrentAssetRatioTests(TestCase):
    """حساب أصل متداول مخصص (تابع لحساب متداول) يدخل بسط النسبة الجارية."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = past_today()
        self.first = self.today.replace(day=1)

    def _post(self, day, lines):
        post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار نسبة",
            lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_custom_child_of_current_asset_enters_current_ratio(self):
        # حساب مخصص 1101 تحت 1100 (ذمم مدينة) برصيد 5000 + نقدية
        # 10000 + مخزون 4000، وخصوم متداولة 4000 → أصول متداولة
        # 19000 ÷ 4000 = 4.7500. قبل الإصلاح كان البسط 14000 (3.5000).
        parent_1100 = ChartOfAccount.objects.get(company=self.company, code="1100")
        ChartOfAccount.objects.create(
            company=self.company, code="1101", name_ar="ذمم مخصصة", kind=ChartOfAccount.Kind.ASSET, parent=parent_1100
        )
        self._post(self.today, [("1101", "5000", 0), ("3000", 0, "5000")])
        self._post(self.today, [("1000", "10000", 0), ("3000", 0, "10000")])
        self._post(self.today, [("1200", "4000", 0), ("2000", 0, "4000")])
        result = financial_ratios(self.company, self.first, self.today, self.today.year - 1)
        ratios = {r["key"]: r for r in result["ratios"]}
        self.assertEqual(ratios["current_ratio"]["value"], "4.7500")

    def test_custom_child_of_fixed_asset_stays_out_of_current_ratio(self):
        # حساب مخصص 1401 تحت 1400 (أصل ثابت) برصيد 8000 ممول من
        # النقدية: لا يدخل الأصول المتداولة، ويدخل إجمالي الأصول.
        parent_1400 = ChartOfAccount.objects.get(company=self.company, code="1400")
        ChartOfAccount.objects.create(
            company=self.company, code="1401", name_ar="معدات مخصصة", kind=ChartOfAccount.Kind.ASSET, parent=parent_1400
        )
        self._post(self.today, [("1000", "10000", 0), ("3000", 0, "10000")])
        self._post(self.today, [("1401", "8000", 0), ("1000", 0, "8000")])
        self._post(self.today, [("1200", "4000", 0), ("2000", 0, "4000")])
        result = financial_ratios(self.company, self.first, self.today, self.today.year - 1)
        ratios = {r["key"]: r for r in result["ratios"]}
        # متداولة = نقدية 2000 + مخزون 4000 = 6000 ÷ 4000 = 1.5000.
        self.assertEqual(ratios["current_ratio"]["value"], "1.5000")
