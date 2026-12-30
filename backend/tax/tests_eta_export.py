"""تصدير شيت إقرار القيمة المضافة بصيغة مصلحة الضرائب (نموذج ١٠).

الفحص هنا على الملف الناتج نفسه: الأعمدة الـ24 بترتيب المصلحة، وقيم
كل خانة لفاتورة معروفة، ومجموع الضريبة في الشيت مساوٍ لضريبة الإقرار
الداخلي بالقرش، والمرتجع يظهر إشعار خصم بنوع بيان تسويات.
"""

import calendar
import datetime
import io
from decimal import Decimal

from django.test import TestCase
from openpyxl import load_workbook

from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.tests import make_company
from tax.eta_export import build_purchase_file, build_sales_file, reconcile
from tax.services import create_vat_return


class EtaVatExportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        today = datetime.date.today()
        self.start = today.replace(day=1)
        self.end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        self.customer = Customer.objects.create(
            company=self.company,
            name="شركة النور",
            tax_number="123456789",
            address="طنطا",
            phone="01000000000",
            national_id="29001011234567",
        )
        self.supplier = Supplier.objects.create(
            company=self.company,
            name="مورد الأمل",
            tax_number="987654321",
            address="القاهرة",
            phone="01111111111",
        )
        self.product = Product.objects.create(
            company=self.company,
            name="جهاز",
            sku="SKU-1",
            unit="قطعة",
            sale_price=Decimal("100"),
            purchase_price=Decimal("60"),
            tax_rate=Decimal("14"),
        )
        self.service = Product.objects.create(
            company=self.company,
            name="تركيب",
            sku="SRV-1",
            unit="خدمة",
            is_service=True,
            tax_rate=Decimal("14"),
        )
        self._sales_invoice()
        self._purchase_invoice()
        self._sales_return()
        self.vat = create_vat_return(self.company, self.start, self.end, user=self.user)

    # ------------------------------------------------------------ تهيئة
    def _sales_invoice(self):
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-1",
            invoice_date=self.start,
            status=SalesInvoice.Status.POSTED,
            subtotal=Decimal("250"),
            discount_total=Decimal("0"),
            tax_total=Decimal("35"),
            total=Decimal("285"),
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
            line_total=Decimal("200"),
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal("50"),
            tax_rate=Decimal("14"),
            line_total=Decimal("50"),
        )

    def _purchase_invoice(self):
        self.purchase = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-1",
            supplier_invoice_number="A-77",
            invoice_date=self.start,
            status=PurchaseInvoice.Status.POSTED,
            subtotal=Decimal("120"),
            discount_amount=Decimal("0"),
            tax_total=Decimal("16.80"),
            total=Decimal("136.80"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=self.purchase,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("60"),
            tax_rate=Decimal("14"),
            line_total=Decimal("120"),
        )

    def _sales_return(self):
        self.return_doc = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SR-1",
            return_date=self.start,
            status=SalesReturn.Status.POSTED,
            subtotal=Decimal("100"),
            discount_total=Decimal("0"),
            tax_total=Decimal("14"),
            total=Decimal("114"),
        )
        SalesReturnLine.objects.create(
            sales_return=self.return_doc,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
            line_total=Decimal("100"),
        )

    def _sheet(self, content):
        workbook = load_workbook(io.BytesIO(content))
        return workbook.worksheets[0]

    def _find_row(self, sheet, count, *, doc_type, number, product):
        """صف البند المطلوب: نوع المستند + رقم الفاتورة + اسم المنتج.

        البحث بالمنتج وحده لا يكفي: مرتجع البيع يحمل نفس المنتج، فكان
        يطابق صف الإشعار بدل صف الفاتورة.
        """
        for row in range(3, 3 + count):
            if (
                sheet.cell(row, 1).value == doc_type
                and sheet.cell(row, 4).value == number
                and sheet.cell(row, 12).value == product
            ):
                return row
        raise AssertionError(f"لا يوجد صف {doc_type}/{number}/{product}")

    # ------------------------------------------------------------ الشيت
    def test_sales_sheet_keeps_the_official_columns(self):
        content, _collected = build_sales_file(self.company, self.start, self.end)
        sheet = self._sheet(content)
        self.assertEqual(sheet.cell(1, 1).value, "نوع المستند *")
        self.assertEqual(sheet.cell(1, 24).value, "الإجمالي *")
        # صف الأسماء التقنية كما في ملف المصلحة، والبيانات تبدأ من صف 3.
        self.assertEqual(sheet.cell(2, 1).value, "DOC_TYP_S")
        self.assertEqual(sheet.cell(2, 24).value, "TOTAL")
        self.assertEqual(sheet.cell(3, 1).value, 1)

    def test_sales_line_values_match_the_invoice(self):
        content, collected = build_sales_file(self.company, self.start, self.end)
        sheet = self._sheet(content)
        goods = self._find_row(sheet, collected["count"], doc_type=1, number="SI-1", product="جهاز")
        self.assertEqual(sheet.cell(goods, 1).value, 1)  # فاتورة
        self.assertEqual(sheet.cell(goods, 2).value, 1)  # سلع عامة
        self.assertEqual(sheet.cell(goods, 3).value, 0)  # لا سلع جدول
        self.assertEqual(sheet.cell(goods, 4).value, "SI-1")
        self.assertEqual(sheet.cell(goods, 5).value, "شركة النور")
        self.assertEqual(sheet.cell(goods, 6).value, "123456789")
        self.assertEqual(sheet.cell(goods, 11).value, self.start.strftime("%d.%m.%Y"))
        self.assertEqual(sheet.cell(goods, 13).value, "SKU-1")
        self.assertEqual(sheet.cell(goods, 14).value, 3)  # سلعة
        self.assertEqual(sheet.cell(goods, 15).value, 3)
        self.assertEqual(Decimal(str(sheet.cell(goods, 17).value)), Decimal("100"))
        self.assertEqual(Decimal(str(sheet.cell(goods, 18).value)), Decimal("14"))
        self.assertEqual(Decimal(str(sheet.cell(goods, 19).value)), Decimal("2"))
        self.assertEqual(Decimal(str(sheet.cell(goods, 20).value)), Decimal("200"))
        self.assertEqual(Decimal(str(sheet.cell(goods, 22).value)), Decimal("200"))
        self.assertEqual(Decimal(str(sheet.cell(goods, 23).value)), Decimal("28"))
        self.assertEqual(Decimal(str(sheet.cell(goods, 24).value)), Decimal("228"))
        # بند الخدمة: نوع البيان 4 خدمة.
        service = self._find_row(sheet, collected["count"], doc_type=1, number="SI-1", product="تركيب")
        self.assertEqual(sheet.cell(service, 14).value, 4)

    def test_sales_sheet_tax_ties_to_the_return(self):
        _content, collected = build_sales_file(self.company, self.start, self.end)
        # 35 ضريبة الفاتورة − 14 ضريبة المرتجع = 21، وهي ضريبة مخرجات الإقرار.
        self.assertEqual(collected["totals"]["tax"], Decimal(self.vat.output_tax).quantize(Decimal("0.01")))
        self.assertEqual(collected["totals"]["tax"], Decimal("21.00"))

    def test_sales_return_is_a_credit_note_adjustment(self):
        content, collected = build_sales_file(self.company, self.start, self.end)
        sheet = self._sheet(content)
        credit_rows = [
            row
            for row in range(3, 3 + collected["count"])
            if sheet.cell(row, 1).value == 3 and sheet.cell(row, 4).value == "SR-1"
        ]
        self.assertEqual(len(credit_rows), 1)
        row = credit_rows[0]
        self.assertEqual(sheet.cell(row, 14).value, 5)  # تسويات
        self.assertEqual(Decimal(str(sheet.cell(row, 23).value)), Decimal("14"))

    def test_purchase_sheet_values_and_totals(self):
        content, collected = build_purchase_file(self.company, self.start, self.end)
        sheet = self._sheet(content)
        self.assertEqual(sheet.cell(1, 1).value, "نوع المستند *")
        self.assertEqual(sheet.cell(2, 1).value, "DOC_TYP_P")
        row = 3
        self.assertEqual(sheet.cell(row, 1).value, 1)
        self.assertEqual(sheet.cell(row, 2).value, 1)  # المشتريات: سلع عامة فقط
        self.assertEqual(sheet.cell(row, 3).value, 0)
        # رقم فاتورة المورّد لا رقم البرنامج.
        self.assertEqual(sheet.cell(row, 4).value, "A-77")
        self.assertEqual(sheet.cell(row, 5).value, "مورد الأمل")
        self.assertEqual(sheet.cell(row, 14).value, 1)  # محلي
        self.assertEqual(Decimal(str(sheet.cell(row, 23).value)), Decimal("16.80"))
        self.assertEqual(collected["totals"]["tax"], Decimal(self.vat.input_tax).quantize(Decimal("0.01")))

    def test_reconciliation_matches_the_return(self):
        report = reconcile(self.company, self.vat)
        self.assertTrue(report["matched"], report)
        self.assertEqual(Decimal(report["sales"]["difference"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["purchases"]["difference"]), Decimal("0.00"))
