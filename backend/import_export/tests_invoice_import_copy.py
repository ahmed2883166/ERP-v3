"""استيراد فواتير Excel وزر Copy — اختبارات مستهدفة.

الاستيراد: كل صف بند، ومرجع الفاتورة الواحد فاتورة مسودة واحدة
بإجماليات محسوبة، والصف الفاسد في تقرير الأخطاء برقمه.
النسخ: مسودة جديدة برقم جديد وتاريخ الجهاز وكل البنود والبيانات،
بلا قيد ولا دفعات.
"""

import io
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from import_export.services import preview_import, read_workbook, run_import, template_workbook
from import_export.tests import make_company
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice
from retail.models import Product, SalesInvoice

SALES_HEADERS = [
    "مرجع الفاتورة",
    "اسم العميل",
    "تاريخ الفاتورة",
    "المخزن (كود أو اسم)",
    "طريقة الدفع",
    "كود الصنف",
    "الكمية",
    "سعر الوحدة",
    "خصم البند",
    "نسبة الضريبة %",
    "ملاحظات",
]
SALES_MAPPING = {
    key: i
    for i, key in enumerate(
        [
            "invoice_ref",
            "customer_name",
            "invoice_date",
            "warehouse",
            "payment_method",
            "product_sku",
            "quantity",
            "unit_price",
            "discount_amount",
            "tax_rate",
            "notes",
        ]
    )
}
PURCHASE_HEADERS = [
    "مرجع الفاتورة",
    "اسم المورد",
    "تاريخ الفاتورة",
    "المخزن (كود أو اسم)",
    "كود الصنف",
    "الكمية",
    "تكلفة الوحدة",
    "نسبة الضريبة %",
    "ملاحظات",
]
PURCHASE_MAPPING = {
    key: i
    for i, key in enumerate(
        [
            "invoice_ref",
            "supplier_name",
            "invoice_date",
            "warehouse",
            "product_sku",
            "quantity",
            "unit_cost",
            "tax_rate",
            "notes",
        ]
    )
}


def xlsx(headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile("invoices.xlsx", buf.getvalue())


class InvoiceImportCopyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company(modules=("retail",))
        self.customer = Customer.objects.create(company=self.company, name="عميل الاستيراد")
        self.supplier = Supplier.objects.create(company=self.company, name="مورد الاستيراد")
        self.p1 = Product.objects.create(
            company=self.company, name="صنف أ", sku="SKU-1", sale_price=100, purchase_price=80, tax_rate=14
        )
        self.p2 = Product.objects.create(
            company=self.company, name="صنف ب", sku="SKU-2", sale_price=50, purchase_price=40, tax_rate=14
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_sales_import_groups_lines_into_one_draft(self):
        rows = [
            ["فاتورة-1", "عميل الاستيراد", "2026-01-05", "", "آجل", "SKU-1", 2, 100, 0, 14, ""],
            ["فاتورة-1", "عميل الاستيراد", "2026-01-05", "", "آجل", "SKU-2", 1, 50, 0, 14, ""],
            ["فاتورة-2", "عميل غير موجود", "2026-01-05", "", "آجل", "SKU-1", 1, 100, 0, 14, ""],
        ]
        _, parsed_rows = read_workbook(xlsx(SALES_HEADERS, rows))
        preview = preview_import("sales_invoices", self.company, SALES_MAPPING, parsed_rows, branch=self.branch)
        self.assertEqual(preview["valid_rows"], 2)
        self.assertEqual(preview["valid_invoices"], 1)
        self.assertEqual(preview["invalid_rows"], 1)
        self.assertEqual(SalesInvoice.objects.count(), 0)

        result = run_import(
            "sales_invoices",
            self.company,
            SALES_MAPPING,
            parsed_rows,
            branch=self.branch,
            actor=self.user,
            file_name="invoices.xlsx",
        )
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["created_rows"], 2)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["errors"][0]["row"], 4)
        invoice = SalesInvoice.objects.get()
        self.assertEqual(invoice.status, SalesInvoice.Status.DRAFT)
        self.assertEqual(invoice.number, "")
        self.assertEqual(invoice.lines.count(), 2)
        # 250 قبل الضريبة + 14% = 285
        self.assertEqual(invoice.subtotal, Decimal("250.00"))
        self.assertEqual(invoice.tax_total, Decimal("35.00"))
        self.assertEqual(invoice.total, Decimal("285.00"))
        self.assertIsNone(invoice.journal_entry_id)

    def test_purchase_import_groups_lines_into_one_draft(self):
        rows = [
            ["شراء-1", "مورد الاستيراد", "2026-01-06", "", "SKU-1", 3, 80, 14, ""],
            ["شراء-1", "مورد الاستيراد", "2026-01-06", "", "SKU-2", 2, 40, 14, ""],
            ["شراء-1", "مورد الاستيراد", "2026-01-06", "", "SKU-1", 1, 80, 14, ""],
        ]
        _, parsed_rows = read_workbook(xlsx(PURCHASE_HEADERS, rows))
        result = run_import(
            "purchase_invoices",
            self.company,
            PURCHASE_MAPPING,
            parsed_rows,
            branch=self.branch,
            actor=self.user,
            file_name="invoices.xlsx",
        )
        # الصف الثالث صنف مكرر في نفس الفاتورة — يُرفض وحده.
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["skipped"], 1)
        invoice = PurchaseInvoice.objects.get()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)
        self.assertEqual(invoice.lines.count(), 2)
        # 320 قبل الضريبة + 14% = 364.80
        self.assertEqual(invoice.subtotal, Decimal("320.00"))
        self.assertEqual(invoice.total, Decimal("364.80"))

    def test_invoice_templates_have_example_rows(self):
        for entity in ("sales_invoices", "purchase_invoices"):
            buf = template_workbook(entity)
            wb = load_workbook(io.BytesIO(buf.getvalue()), read_only=True, data_only=True)
            rows = [list(r) for r in wb.active.iter_rows(values_only=True)]
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1][0], rows[2][0])

    def test_copy_sales_invoice_new_number_device_date_draft(self):
        source = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=date(2025, 12, 1),
            number="INV-00007",
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            notes="ملاحظة أصلية",
        )
        source.lines.create(product=self.p1, quantity=Decimal(2), unit_price=Decimal(100), tax_rate=Decimal(14))
        source.lines.create(
            product=self.p2,
            quantity=Decimal(1),
            unit_price=Decimal(50),
            tax_rate=Decimal(14),
            discount_amount=Decimal(5),
        )
        response = self.client.post(
            f"/api/retail/invoices/{source.pk}/copy/",
            {"invoice_date": "2026-12-21"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        clone = SalesInvoice.objects.exclude(pk=source.pk).get()
        self.assertEqual(clone.status, SalesInvoice.Status.DRAFT)
        self.assertEqual(clone.invoice_date, date(2026, 12, 21))
        self.assertTrue(clone.number.startswith("INV-"))
        self.assertNotEqual(clone.number, source.number)
        self.assertEqual(clone.customer_id, self.customer.pk)
        self.assertEqual(clone.notes, "ملاحظة أصلية")
        self.assertEqual(clone.lines.count(), 2)
        # 245 بعد خصم البند + 14% = 279.30
        self.assertEqual(clone.total, Decimal("279.30"))
        self.assertIsNone(clone.journal_entry_id)
        self.assertEqual(clone.payments.count(), 0)

    def test_copy_purchase_invoice_new_number_device_date_draft(self):
        source = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=date(2025, 12, 1),
            number="PI-00003",
            notes="شراء أصلي",
        )
        source.lines.create(product=self.p1, quantity=Decimal(3), unit_cost=Decimal(80), tax_rate=Decimal(14))
        response = self.client.post(
            f"/api/purchasing/invoices/{source.pk}/copy/",
            {"invoice_date": "2026-12-21"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        clone = PurchaseInvoice.objects.exclude(pk=source.pk).get()
        self.assertEqual(clone.status, PurchaseInvoice.Status.DRAFT)
        self.assertEqual(clone.invoice_date, date(2026, 12, 21))
        self.assertTrue(clone.number.startswith("PI-"))
        self.assertNotEqual(clone.number, source.number)
        self.assertEqual(clone.supplier_id, self.supplier.pk)
        self.assertEqual(clone.lines.count(), 1)
        self.assertEqual(clone.total, Decimal("273.60"))
        self.assertIsNone(clone.journal_entry_id)
        self.assertIsNone(clone.purchase_order_id)
        self.assertIsNone(clone.goods_receipt_id)
