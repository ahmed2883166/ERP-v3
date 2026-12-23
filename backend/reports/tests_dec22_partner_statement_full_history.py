"""كشف حساب الطرف: كل الحركات افتراضيًا + الرصيد الافتتاحي سطرًا.

العيب الذي كشفه الاستخدام الفعلي: الشاشة كانت تفتح بفترة «أول الشهر →
اليوم»، فكل حركة أقدم من أول الشهر تختفي ويظهر الكشف فاضيًا ورصيده غير
صفر. الإصلاح: بلا تاريخ بداية يبدأ الكشف من أول حركة للطرف، والرصيد
الافتتاحي (أو مجموع ما قبل الفترة عند تضييقها) سطر أول ظاهر، والحساب
المسدَّد يعرض حركاته كاملة. العميل والمورّد بنفس السلوك، والرصيد الختامي
يطابق حساب الذمة في الدليل وتقرير الأعمار.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reports.services import _ledger_balance_as_of, ap_aging, ar_aging, partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PartnerStatementFullHistoryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # تاريخان ماضيان: حارس «لا مستند مالي بتاريخ مستقبلي» يرفض الغد.
        self.day = datetime.date.today() - datetime.timedelta(days=45)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة كشف",
            sku="STMT-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    # ---- أدوات البناء -------------------------------------------------
    def _customer_invoice(self, customer, number, amount, day=None):
        day = day or self.day
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _supplier_invoice(self, supplier, number, amount, day=None):
        day = day or self.day
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=number,
            invoice_date=day,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    # ---- العميل -------------------------------------------------------
    def test_customer_statement_without_period_shows_all_movements(self):
        """افتتاحي ٥٠٠ + فاتورة ١٠٠ + إيصال ١٠٠ = ٣ سطور برصيد جارٍ صحيح."""
        customer = create_customer_with_opening(
            company=self.company, name="عميل كشف كامل", opening_balance=Decimal("500")
        )
        self._customer_invoice(customer, "STMT-C-1", "100")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("100"),
            receipt_date=self.day + datetime.timedelta(days=1),
            created_by=self.user,
        )

        payload = partner_statement(self.company, "customer", customer, None, datetime.date.today())

        self.assertEqual(len(payload["lines"]), 3, payload["lines"])
        opening, invoice, receipt = payload["lines"]
        self.assertEqual(opening["doc_type"], "رصيد افتتاحي")
        self.assertEqual(opening["balance"], "500.00")
        self.assertEqual(invoice["doc_type"], "فاتورة مبيعات")
        self.assertEqual(invoice["debit"], "100.00")
        self.assertEqual(invoice["balance"], "600.00")
        self.assertEqual(receipt["doc_type"], "إيصال تحصيل")
        self.assertEqual(receipt["credit"], "100.00")
        self.assertEqual(receipt["balance"], "500.00")
        # الترتيب الزمني تصاعدي
        dates = [line["date"] for line in payload["lines"]]
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(payload["closing_balance"], "500.00")
        self.assertEqual(payload["date_from"], str(self.day), "الفترة تبدأ من أول حركة لا من أول الشهر")

    def test_customer_settled_account_still_lists_its_movements(self):
        """حساب انتهى رصيده صفر: الفاتورة والإيصال يظهران والرصيد ينتهي 0.00."""
        customer = create_customer_with_opening(company=self.company, name="عميل مسدَّد", opening_balance=0)
        self._customer_invoice(customer, "STMT-C-2", "100")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("100"),
            receipt_date=self.day + datetime.timedelta(days=1),
            created_by=self.user,
        )

        payload = partner_statement(self.company, "customer", customer, None, datetime.date.today())

        self.assertEqual(len(payload["lines"]), 2, payload["lines"])
        self.assertEqual(payload["lines"][0]["debit"], "100.00")
        self.assertEqual(payload["lines"][1]["credit"], "100.00")
        self.assertEqual(payload["closing_balance"], "0.00")

    def test_customer_period_before_documents_keeps_balance_as_line(self):
        """تضييق الفترة: الحركات السابقة لا تختفي، تتجمّع في «رصيد ما قبل الفترة»."""
        customer = create_customer_with_opening(company=self.company, name="عميل فترة", opening_balance=Decimal("500"))
        self._customer_invoice(customer, "STMT-C-3", "100")

        today = datetime.date.today()
        payload = partner_statement(self.company, "customer", customer, today.replace(day=1), today)

        self.assertEqual(len(payload["lines"]), 1, payload["lines"])
        line = payload["lines"][0]
        self.assertEqual(line["doc_type"], "رصيد ما قبل الفترة")
        self.assertEqual(line["balance"], "600.00")
        self.assertEqual(payload["closing_balance"], "600.00")
        self.assertEqual(payload["date_from"], str(today.replace(day=1)))

    def test_customer_closing_matches_gl_and_aging(self):
        """الرصيد الختامي = رصيد 1100 = إجمالي العميل في تقرير الأعمار."""
        customer = create_customer_with_opening(
            company=self.company, name="عميل مطابقة", opening_balance=Decimal("500")
        )
        self._customer_invoice(customer, "STMT-C-4", "100")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("60"),
            receipt_date=self.day + datetime.timedelta(days=1),
            created_by=self.user,
        )
        today = datetime.date.today()
        payload = partner_statement(self.company, "customer", customer, None, today)

        gl = _ledger_balance_as_of(self.company, "1100", today)
        self.assertEqual(Decimal(payload["closing_balance"]), gl)
        aging = ar_aging(self.company, today)
        row = next(r for r in aging["customers"] if r["customer_id"] == customer.pk)
        self.assertEqual(Decimal(payload["closing_balance"]), Decimal(row["total"]))

    def test_customer_with_only_opening_balance_still_shows_a_line(self):
        """طرف عليه رصيد افتتاحي فقط: السطر موجود، والكشف مش فاضي."""
        customer = create_customer_with_opening(
            company=self.company, name="عميل افتتاحي فقط", opening_balance=Decimal("750")
        )
        today = datetime.date.today()
        payload = partner_statement(self.company, "customer", customer, None, today)

        self.assertEqual(len(payload["lines"]), 1, payload["lines"])
        self.assertEqual(payload["lines"][0]["doc_type"], "رصيد افتتاحي")
        self.assertEqual(payload["lines"][0]["balance"], "750.00")
        self.assertEqual(payload["closing_balance"], "750.00")

    # ---- المورّد ------------------------------------------------------
    def test_supplier_statement_without_period_shows_all_movements(self):
        """نفس السلوك للمورّد: افتتاحي ٣٠٠ + فاتورة شراء ٢٠٠ + دفعة ٢٠٠."""
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد كشف كامل", opening_balance=Decimal("300")
        )
        invoice = self._supplier_invoice(supplier, "STMT-S-1", "200")
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=self.day + datetime.timedelta(days=1),
            amount=Decimal("200"),
            allocations=[{"invoice": invoice.pk, "amount": "200"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        today = datetime.date.today()
        payload = partner_statement(self.company, "supplier", supplier, None, today)

        self.assertEqual(len(payload["lines"]), 3, payload["lines"])
        opening, purchase, payment = payload["lines"]
        self.assertEqual(opening["doc_type"], "رصيد افتتاحي")
        self.assertEqual(opening["credit"], "300.00")
        self.assertEqual(purchase["doc_type"], "فاتورة شراء")
        self.assertEqual(purchase["credit"], "200.00")
        self.assertEqual(purchase["balance"], "500.00")
        self.assertEqual(payment["doc_type"], "دفعة لمورّد")
        self.assertEqual(payment["debit"], "200.00")
        self.assertEqual(payload["closing_balance"], "300.00")

        gl = -_ledger_balance_as_of(self.company, "2000", today)
        self.assertEqual(Decimal(payload["closing_balance"]), gl)
        aging = ap_aging(self.company, today)
        row = next(r for r in aging["suppliers"] if r["supplier_id"] == supplier.pk)
        self.assertEqual(Decimal(payload["closing_balance"]), Decimal(row["total"]))

    # ---- الـAPI -------------------------------------------------------
    def test_api_defaults_to_all_movements(self):
        """الطلب بلا date_from (كما تطلبه الشاشة الآن) يرجّع كل الحركات."""
        customer = create_customer_with_opening(company=self.company, name="عميل API", opening_balance=Decimal("500"))
        self._customer_invoice(customer, "STMT-API-1", "100")
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.get(
            "/api/reports/partner-statement/",
            {
                "company": self.company.id,
                "partner_type": "customer",
                "partner": customer.pk,
                "date_to": str(datetime.date.today()),
            },
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        data = response.json()
        self.assertEqual(len(data["lines"]), 2, data["lines"])
        self.assertEqual(data["lines"][0]["doc_type"], "رصيد افتتاحي")
        self.assertEqual(data["closing_balance"], "600.00")
