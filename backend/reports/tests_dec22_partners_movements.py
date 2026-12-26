"""شاشة «حركات العملاء والموردين»: جدول واحد لكل الأطراف.

كل صف يُبنى من كشف الطرف نفسه، فالأرقام لا تختلف بين الشاشتين؛ والفلاتر
(النوع، الطرف، نوع الحركة، التاريخ) تقصّ الصفوف لا الحساب.
"""

import datetime
import time
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reports.services import partner_statement, partners_movements
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PartnersMovementsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.day = datetime.date.today() - datetime.timedelta(days=40)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة حركات",
            sku="MOV-1",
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
            current_balance=Decimal("500000"),
        )
        self.customer_a = create_customer_with_opening(
            company=self.company, name="عميل ألف", opening_balance=Decimal("500")
        )
        self.customer_b = create_customer_with_opening(
            company=self.company, name="عميل باء", opening_balance=Decimal("0")
        )
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورّد جيم", opening_balance=Decimal("300")
        )
        self._customer_invoice(self.customer_a, "MOV-C-1", "100", self.day)
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer_a,
            treasury_account=self.cash,
            amount=Decimal("100"),
            receipt_date=self.day + datetime.timedelta(days=2),
            created_by=self.user,
        )
        self._customer_invoice(self.customer_b, "MOV-C-2", "250", self.day + datetime.timedelta(days=1))
        invoice = self._supplier_invoice(self.supplier, "MOV-S-1", "200", self.day + datetime.timedelta(days=1))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.day + datetime.timedelta(days=3),
            amount=Decimal("200"),
            allocations=[{"invoice": invoice.pk, "amount": "200"}],
            user=self.user,
            confirm_negative_treasury=True,
        )

    def _customer_invoice(self, customer, number, amount, day):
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

    def _supplier_invoice(self, supplier, number, amount, day):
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

    def test_all_partners_in_one_table_sorted_by_date(self):
        payload = partners_movements(self.company, None, datetime.date.today())

        self.assertEqual(payload["partners_count"], 3)
        dates = [row["date"] for row in payload["rows"]]
        self.assertEqual(dates, sorted(dates), "الجدول مرتّب بالتاريخ")
        partners = {row["partner_name"] for row in payload["rows"]}
        self.assertEqual(partners, {"عميل ألف", "عميل باء", "مورّد جيم"})
        # كل حركة موجودة: 3 افتتاحيات/فواتير للعملاء + دفعة مورّد
        numbers = [row["number"] for row in payload["rows"] if row["number"]]
        self.assertIn("MOV-C-1", numbers)
        self.assertIn("MOV-C-2", numbers)
        self.assertIn("MOV-S-1", numbers)

    def test_running_balance_matches_single_partner_statement(self):
        payload = partners_movements(self.company, None, datetime.date.today())
        for partner_type, partner in (
            ("customer", self.customer_a),
            ("customer", self.customer_b),
            ("supplier", self.supplier),
        ):
            statement = partner_statement(self.company, partner_type, partner, None, datetime.date.today())
            rows = [
                row
                for row in payload["rows"]
                if row["partner_id"] == partner.pk and row["partner_type"] == partner_type
            ]
            self.assertTrue(rows)
            self.assertEqual(rows[-1]["balance"], statement["closing_balance"])
            self.assertEqual([row["balance"] for row in rows], [line["balance"] for line in statement["lines"]])

    def test_totals_ignore_opening_lines(self):
        payload = partners_movements(self.company, None, datetime.date.today())
        movements = [row for row in payload["rows"] if not row["is_opening"]]
        debit = sum(Decimal(row["debit"]) for row in movements)
        credit = sum(Decimal(row["credit"]) for row in movements)
        self.assertEqual(Decimal(payload["totals"]["debit"]), debit)
        self.assertEqual(Decimal(payload["totals"]["credit"]), credit)
        self.assertGreater(len(movements), 0)

    def test_filters_partner_type_partner_and_doc_type(self):
        customers = partners_movements(self.company, None, datetime.date.today(), partner_type="customer")
        self.assertEqual({row["partner_type"] for row in customers["rows"]}, {"customer"})

        suppliers = partners_movements(self.company, None, datetime.date.today(), partner_type="supplier")
        self.assertEqual({row["partner_type"] for row in suppliers["rows"]}, {"supplier"})

        single = partners_movements(
            self.company, None, datetime.date.today(), partner_type="customer", partner=self.customer_b
        )
        self.assertEqual({row["partner_id"] for row in single["rows"]}, {self.customer_b.pk})

        receipts = partners_movements(
            self.company, None, datetime.date.today(), doc_types=["إيصال تحصيل", "دفعة لمورّد"]
        )
        self.assertEqual({row["doc_type"] for row in receipts["rows"]}, {"إيصال تحصيل", "دفعة لمورّد"})

    def test_supplier_invoice_is_credit_and_payment_is_debit(self):
        """اتجاه المدين/الدائن للمورّد: الفاتورة دائنة والدفعة مدينة.

        فاتورة شراء ٧٬٠٠٠ لمورّد رصيده الافتتاحي ١٢٬٠٠٠ ⇒ دائن ٧٬٠٠٠
        والرصيد ١٩٬٠٠٠؛ دفعة ٥٬٠٠٠ ⇒ مدين ٥٬٠٠٠ والرصيد ١٤٬٠٠٠.
        """
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد الاتجاه", opening_balance=Decimal("12000")
        )
        day = self.day + datetime.timedelta(days=10)
        invoice = self._supplier_invoice(supplier, "DIR-S-1", "7000", day)
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=day + datetime.timedelta(days=2),
            amount=Decimal("5000"),
            allocations=[{"invoice": invoice.pk, "amount": "5000"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        payload = partners_movements(
            self.company, None, datetime.date.today(), partner_type="supplier", partner=supplier
        )
        rows = [row for row in payload["rows"] if row["number"] == "DIR-S-1"]
        self.assertEqual(len(rows), 1, payload["rows"])
        purchase = rows[0]
        self.assertEqual(purchase["debit"], "0.00", purchase)
        self.assertEqual(purchase["credit"], "7000.00", purchase)
        self.assertEqual(purchase["balance"], "19000.00", purchase)

        payments = [row for row in payload["rows"] if row["doc_type"] == "دفعة لمورّد"]
        self.assertEqual(len(payments), 1, payload["rows"])
        payment = payments[0]
        self.assertEqual(payment["debit"], "5000.00", payment)
        self.assertEqual(payment["credit"], "0.00", payment)
        self.assertEqual(payment["balance"], "14000.00", payment)

        opening = payload["rows"][0]
        self.assertTrue(opening["is_opening"], opening)
        self.assertEqual(opening["credit"], "12000.00", opening)

    def test_customer_invoice_is_debit_and_receipt_is_credit(self):
        """المرآة للعميل: الفاتورة مدينة والإيصال دائن، والرصيد يقل بالتحصيل."""
        customer = create_customer_with_opening(
            company=self.company, name="عميل الاتجاه", opening_balance=Decimal("12000")
        )
        day = self.day + datetime.timedelta(days=12)
        self._customer_invoice(customer, "DIR-C-1", "7000", day)
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("5000"),
            receipt_date=day + datetime.timedelta(days=1),
            created_by=self.user,
        )
        payload = partners_movements(
            self.company, None, datetime.date.today(), partner_type="customer", partner=customer
        )
        invoice = next(row for row in payload["rows"] if row["number"] == "DIR-C-1")
        self.assertEqual(invoice["debit"], "7000.00", invoice)
        self.assertEqual(invoice["credit"], "0.00", invoice)
        self.assertEqual(invoice["balance"], "19000.00", invoice)
        receipt = next(row for row in payload["rows"] if row["doc_type"] == "إيصال تحصيل")
        self.assertEqual(receipt["debit"], "0.00", receipt)
        self.assertEqual(receipt["credit"], "5000.00", receipt)
        self.assertEqual(receipt["balance"], "14000.00", receipt)

    def test_api_returns_rows_and_totals(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.get(
            "/api/reports/partners-movements/",
            {"company": self.company.id, "date_to": str(datetime.date.today())},
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        data = response.json()
        self.assertGreaterEqual(data["row_count"], 4)
        self.assertEqual(data["partners_count"], 3)
        self.assertIn("debit", data["totals"])
        self.assertTrue(all("balance" in row for row in data["rows"]))

    def test_forty_partners_stay_fast_and_do_not_repeat_company_queries(self):
        """٤٠ طرفًا: الطلب يبقى واحدًا لكل طرف لا انفجار استعلامات، والزمن معقول."""
        for index in range(37):
            customer = create_customer_with_opening(
                company=self.company, name=f"عميل إضافي {index}", opening_balance=Decimal("100")
            )
            self._customer_invoice(customer, f"MOV-X-{index}", "50", self.day + datetime.timedelta(days=4))
        with CaptureQueriesContext(connection) as captured:
            started = time.monotonic()
            payload = partners_movements(self.company, None, datetime.date.today())
            elapsed = time.monotonic() - started
        self.assertEqual(payload["partners_count"], 40)
        # الشيكات المؤجلة (استعلام ثقيل على مستوى الشركة) تُحسب مرة واحدة:
        # بلا التخزين المشترك كان لكل طرف استعلام كامل من نفس النوع.
        post_dated_queries = [q for q in captured.captured_queries if "cheques_cheque" in q["sql"]]
        self.assertLessEqual(len(post_dated_queries), 2, len(post_dated_queries))
        self.assertLess(elapsed, 20, f"{elapsed:.1f}s for 40 partners")
        print(f"\n[perf] 40 partners: {len(captured.captured_queries)} queries, {elapsed:.2f}s")

    def _cash_customer_invoice(self, customer, number, amount, day):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=day,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            status=SalesInvoice.Status.APPROVED,
            treasury_account=self.cash,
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

    def test_cash_sale_customer_appears_with_paired_rows_and_zero_net(self):
        """عميل كل مبيعاته نقدية: يظهر بسطرين متقابلين صافيهما صفر.

        الفاتورة النقدية لا تمسّ 1100 فلا يعرضها الكشف، وكان العميل يختفي
        من الشاشة تمامًا ويبدو أن العملاء لا يعملون. السطران يعرضان الحركة
        بلا أثر على رصيد الذمة: مدين = دائن، والرصيد قبل الحركة وبعدها واحد.
        """
        customer = create_customer_with_opening(company=self.company, name="عميل نقدي", opening_balance=Decimal("0"))
        self._cash_customer_invoice(customer, "CASH-1", "150", self.day + datetime.timedelta(days=20))

        payload = partners_movements(self.company, None, datetime.date.today())
        # المعرّف وحده لا يكفي: العميل والمورّد جدولان مستقلان، فمعرّف
        # العميل قد يساوي معرّف مورّد آخر ويختلط سطوره بسطوره.
        rows = [
            row
            for row in payload["rows"]
            if row["partner_id"] == customer.pk and row["partner_type"] == "customer"
        ]

        self.assertEqual([row["doc_type"] for row in rows], ["فاتورة مبيعات نقدية", "سداد فوري للفاتورة النقدية"])
        self.assertEqual(rows[0]["debit"], "150.00")
        self.assertEqual(rows[0]["credit"], "0.00")
        self.assertEqual(rows[1]["debit"], "0.00")
        self.assertEqual(rows[1]["credit"], "150.00")
        self.assertEqual(rows[0]["balance"], rows[1]["balance"])
        self.assertTrue(all(row["is_cash_sale"] for row in rows))
        # صافي أثر السطرين على الذمة صفر — الرصيد لا يتغيّر.
        self.assertEqual(sum(Decimal(row["debit"]) - Decimal(row["credit"]) for row in rows), Decimal("0"))
        # العميل صار ظاهرًا في جدول واحد مع بقية الأطراف.
        self.assertIn("عميل نقدي", {row["partner_name"] for row in payload["rows"]})
        self.assertEqual(payload["partners_count"], 4)

    def test_cash_sale_rows_stay_out_of_period_totals(self):
        """إجماليا المدين/الدائن يبقيان حركة الحساب: النقدي لا يدخل الإجمالي."""
        customer = create_customer_with_opening(
            company=self.company, name="عميل نقدي إجمالي", opening_balance=Decimal("0")
        )
        self._cash_customer_invoice(customer, "CASH-2", "400", self.day + datetime.timedelta(days=20))

        payload = partners_movements(self.company, None, datetime.date.today())
        ledger_rows = [row for row in payload["rows"] if not row["is_opening"] and not row["is_cash_sale"]]
        self.assertEqual(Decimal(payload["totals"]["debit"]), sum(Decimal(row["debit"]) for row in ledger_rows))
        self.assertEqual(Decimal(payload["totals"]["credit"]), sum(Decimal(row["credit"]) for row in ledger_rows))
        # الفاتورة النقدية ظاهرة كسطرين، لكنها ليست في الإجمالي.
        cash_rows = [row for row in payload["rows"] if row["is_cash_sale"]]
        self.assertEqual(len(cash_rows), 2)

    def test_cash_sale_rows_follow_partner_type_and_doc_type_filters(self):
        """الفلاتر تقصّ السطرين كذلك: مورد لا يحمل سطورًا نقدية، ونوع الحركة يفلترهما."""
        customer = create_customer_with_opening(company=self.company, name="عميل فلتر", opening_balance=Decimal("0"))
        self._cash_customer_invoice(customer, "CASH-3", "90", self.day + datetime.timedelta(days=20))

        suppliers = partners_movements(self.company, None, datetime.date.today(), partner_type="supplier")
        self.assertFalse([row for row in suppliers["rows"] if row["is_cash_sale"]])

        only_settlement = partners_movements(
            self.company, None, datetime.date.today(), doc_types=["سداد فوري للفاتورة النقدية"]
        )
        self.assertEqual({row["doc_type"] for row in only_settlement["rows"]}, {"سداد فوري للفاتورة النقدية"})
