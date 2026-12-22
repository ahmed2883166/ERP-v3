"""توزيع خصم المستند في تفصيل أكواد الضريبة — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #١٠: `compute_doc_totals` يوزّع خصم المستند بأكبر
البواقي (`_allocate_discount`) ليطابق مجموع الحصص الخصمَ بالضبط، بينما
`_invoice_code_buckets` كان يقرّب حصة كل سطر منفردًا (ROUND_HALF_UP).
فاتورة ٣ بنود 33.33 بخصم مستند 1.00: حصة كل سطر 0.33 فمجموع الحصص 0.99،
فيخرج أساس الأكواد 99.00 بدل 98.99 — فرق قرش في أساس الضريبة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from tax.services import seed_tax_codes, vat_by_code

INVOICE_DATE = datetime.date(2026, 12, 5)


class InvoiceDiscountCodeBucketsTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        # ثلاثة أصناف: الفاتورة لا تسمح بسطرين لنفس الصنف، والسيناريو
        # يحتاج ثلاثة سطور متساوية (33.33) وخصمًا لا ينقسم عليها بلا باقٍ.
        self.products = []
        for index in range(3):
            product = Product.objects.create(
                company=self.company,
                name=f"صنف {index + 1}",
                sku=f"DISC-{index + 1}",
                purchase_price=Decimal("10"),
                sale_price=Decimal("33.33"),
                cost_method="AVG",
            )
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal("10"),
                created_by=self.user,
            )
            self.products.append(product)
        self.code = seed_tax_codes(self.company).get(code="VAT-14")

    def test_document_discount_shares_match_document_totals(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(INVOICE_DATE),
                "payment_method": "CREDIT",
                "discount_total": "1",
                "lines": [
                    {"product": product.pk, "quantity": "1", "unit_price": "33.33", "tax_code": self.code.pk}
                    for product in self.products
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        invoice = SalesInvoice.objects.get(pk=invoice_id)
        expected_base = invoice.subtotal - invoice.discount_total
        breakdown = vat_by_code(self.company, INVOICE_DATE, INVOICE_DATE)
        rows = breakdown["output"]["rows"]
        self.assertEqual(len(rows), 1)
        # أساس الكود = صافي الفاتورة بعد الخصم بالضبط (98.99 لا 99.00).
        self.assertEqual(Decimal(rows[0]["base"]), expected_base)
        self.assertEqual(Decimal(rows[0]["base"]), Decimal("98.99"))
