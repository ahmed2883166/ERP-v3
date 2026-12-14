"""بندا 3 و4 من تقرير 11 ديسمبر.

بند 4: فاتورة آجلة كان تاريخ استحقاقها = تاريخ الفاتورة، لأن شرط السداد
الافتراضي «نقدي» (0 يومًا). الآن: مهلة الشركة الافتراضية بالأيام (30 ما لم
تُغيَّر) تحكم من لا شرط له، ومهلة الشريك (Customer/Supplier.payment_terms_days)
تسبقها، والتاريخ المكتوب صراحةً يبقى كما هو.

بند 3: فاتورة عليها مرتجع بعد التحصيل كانت تظهر «مسدد» بلا أثر للمرتجع،
والقائمة تعرض «—» بدل المرتجع. الآن حالتها «مسدد — عليه مرتجع» والتفاصيل
تعرض المرتجع والمستحق الصافي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountingSettings
from accounting.services import get_account
from partners.models import Customer
from partners.services import create_customer_with_opening, create_supplier_with_opening, due_date_for
from retail.models import Product, SalesInvoice
from retail.services import create_customer_receipt, post_sales_invoice, sales_invoice_payment_map
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class DueDatePolicyTests(TestCase):
    """بند 4: تاريخ الاستحقاق = تاريخ الفاتورة + المهلة السارية."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.day = datetime.date(2026, 3, 10)

    def test_company_default_is_thirty_days(self):
        customer = create_customer_with_opening(company=self.company, name="بلا شرط", opening_balance=0)
        row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        self.assertEqual(row.default_payment_terms_days, 30)
        self.assertEqual(due_date_for(customer, self.day), self.day + datetime.timedelta(days=30))

    def test_company_setting_change_moves_the_due_date(self):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.default_payment_terms_days = 45
        settings_row.save(update_fields=["default_payment_terms_days"])
        customer = create_customer_with_opening(company=self.company, name="بلا شرط", opening_balance=0)
        self.assertEqual(due_date_for(customer, self.day), self.day + datetime.timedelta(days=45))

    def test_customer_days_override_the_company_default(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل 60", opening_balance=0, payment_terms_days=60
        )
        self.assertEqual(due_date_for(customer, self.day), self.day + datetime.timedelta(days=60))

    def test_customer_days_override_the_named_payment_term(self):
        from partners.models import PaymentTerm

        term = PaymentTerm.objects.create(company=self.company, name="آجل 7", days=7, is_default=False)
        customer = create_customer_with_opening(
            company=self.company, name="عميل", opening_balance=0, payment_term=term, payment_terms_days=20
        )
        self.assertEqual(due_date_for(customer, self.day), self.day + datetime.timedelta(days=20))

    def test_named_term_without_days_still_wins(self):
        from partners.models import PaymentTerm

        term = PaymentTerm.objects.create(company=self.company, name="نقدي", days=0, is_default=False)
        customer = create_customer_with_opening(
            company=self.company, name="عميل نقدي", opening_balance=0, payment_term=term
        )
        self.assertEqual(due_date_for(customer, self.day), self.day)

    def test_supplier_side_follows_the_same_policy(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.assertEqual(due_date_for(supplier, self.day), self.day + datetime.timedelta(days=30))
        supplier.payment_terms_days = 15
        supplier.save(update_fields=["payment_terms_days"])
        self.assertEqual(due_date_for(supplier, self.day), self.day + datetime.timedelta(days=15))

    def test_explicit_due_date_on_a_sales_invoice_is_respected(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="D1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        chosen = self.day + datetime.timedelta(days=5)
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": customer.pk,
                "invoice_date": str(self.day),
                "due_date": str(chosen),
                "payment_method": "CREDIT",
                "lines": [{"product": product.pk, "quantity": 1, "discount_amount": 0}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(str(SalesInvoice.objects.get(pk=resp.data["id"]).due_date), str(chosen))

    def test_empty_due_date_on_a_sales_invoice_falls_back_to_the_policy(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل", opening_balance=0, payment_terms_days=40
        )
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="D2",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": customer.pk,
                "invoice_date": str(self.day),
                "due_date": None,
                "payment_method": "CREDIT",
                "lines": [{"product": product.pk, "quantity": 1, "discount_amount": 0}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.due_date, self.day + datetime.timedelta(days=40))

    def test_empty_due_date_on_a_purchase_invoice_falls_back_to_the_policy(self):
        from purchasing.models import PurchaseInvoice

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="D3",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": supplier.pk,
                "invoice_date": str(self.day),
                "due_date": None,
                "lines": [{"product": product.pk, "quantity": 1, "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.due_date, self.day + datetime.timedelta(days=30))

    def test_partner_serializer_carries_the_days_field(self):
        resp = self.client.post(
            "/api/partners/customers/",
            {"name": "عميل 90", "opening_balance": 0, "payment_terms_days": 90},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["payment_terms_days"], 90)
        self.assertEqual(Customer.objects.get(pk=resp.data["id"]).payment_terms_days, 90)


class PaidWithReturnTests(TestCase):
    """بند 3: مرتجع بعد التحصيل — الحالة والمرتجع ظاهران."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("1000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="R1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="r1",
        )

    def _posted_invoice(self):
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date.today()),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": 2, "discount_amount": 0}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        self.client.force_authenticate(user=self.user)
        submit_and_approve_invoice(self.client, invoice_id, make_approver(self.company, self.branch))
        self.client.force_authenticate(user=self.user)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_return_after_payment_shows_paid_with_return_and_the_amount(self):
        from retail.models import SalesReturn

        invoice = self._posted_invoice()
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=invoice.total,
            allocations=[{"invoice": invoice.pk, "amount": invoice.total}],
            created_by=self.user,
        )
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice.pk,
                "return_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": 1, "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        from retail.services import post_sales_return

        post_sales_return(sales_return, created_by=self.user)

        invoice.refresh_from_db()
        row = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "paid_with_return", row)
        self.assertEqual(row["returned_amount"], Decimal("100.00"), row)

        # واجهة التفاصيل: نفس القيم تصل من المسلسل.
        detail = self.client.get(f"/api/retail/invoices/{invoice.pk}/?company={self.company.pk}")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.data["payment_status"], "paid_with_return")
        self.assertEqual(Decimal(detail.data["returned_amount"]), Decimal("100.00"))
        self.assertEqual(Decimal(detail.data["remaining_amount"]), Decimal("0.00"))
