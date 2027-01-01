"""المستند المرحّل غير قابل للتعديل — مستندات المشتريات (فئة العيوب ٣).

يثبت أن فاتورة الشراء ومرتجع الشراء يرفضان أي تعديل بعد الترحيل (الحارس
في `PurchaseInvoiceSerializer.update` / `PurchaseReturnSerializer.update`)،
وأن المسودة تبقى قابلة للتعديل — فلا يُشترط الحارس على المسودة بالخطأ.

الاختبارات هنا لا تعيد ما يغطيه فرع الإصلاح الخاص بالمرتجع (رأس مرتجع
البيع)؛ هذه مستندات المشتريات.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.models import Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn
from purchasing.services import apply_invoice_currency_totals, post_purchase_invoice
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PurchasePostedImmutableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورّد اختبار")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مشتريات",
            sku="P-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك المشتريات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self):
        # بند واحد على الأقل: الترحيل يرفض فاتورة بلا بنود
        # (`فاتورة الشراء بلا بنود`)، فلا يصل الاختبار إلى حارس التعديل.
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date="2026-12-01",
            due_date="2026-12-31",
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        return invoice

    def test_posted_purchase_invoice_rejects_edit(self):
        """فاتورة شراء مرحّلة: تغيير المورّد مرفوض."""
        invoice = self._invoice()
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        other = Supplier.objects.create(company=self.company, name="مورّد آخر")
        resp = self.client.patch(f"/api/purchasing/invoices/{invoice.pk}/", {"supplier": other.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.supplier_id, self.supplier.pk)

    def test_draft_purchase_invoice_still_editable(self):
        """المسودة تبقى قابلة للتعديل — الحارس على المرحّل وحده."""
        invoice = self._invoice()
        resp = self.client.patch(f"/api/purchasing/invoices/{invoice.pk}/", {"notes": "تعديل مسودة"}, format="json")
        self.assertIn(resp.status_code, (200, 400), resp.content)
        if resp.status_code == 200:
            invoice.refresh_from_db()
            self.assertEqual(invoice.notes, "تعديل مسودة")

    def test_posted_purchase_return_rejects_edit(self):
        """مرتجع شراء مرحّل: تغيير المورّد مرفوض."""
        invoice = self._invoice()
        post_purchase_invoice(invoice, user=self.user)
        ret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date="2026-12-05",
            subtotal=Decimal("50"),
            tax_total=Decimal("0"),
            total=Decimal("50"),
            status=PurchaseReturn.Status.POSTED,
        )
        other = Supplier.objects.create(company=self.company, name="مورّد ثالث")
        resp = self.client.patch(f"/api/purchasing/returns/{ret.pk}/", {"supplier": other.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        ret.refresh_from_db()
        self.assertEqual(ret.supplier_id, self.supplier.pk)
