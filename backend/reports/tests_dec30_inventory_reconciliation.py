"""٣٠ ديسمبر — مطابقة قيمة المخزون تقرأ كل حسابات شجرة المخزون لا ١٢٠٠ وحده.

العيب (تقرير مراجعة ٢٩/١٢ — بند «حرج» في جدول التقارير):
`reports.services.inventory_book_value_reconciliation` كانت تفلتر
`account__code="1200"`، فأي حساب مخزون مخصص — حساب فرعي تحت ١٢٠٠ أو
حساب رُبط بفئة منتج/صنف — يظهر كفرق وهمي بين قيمة صفوف المخزون والدفتر،
مع أن الحركة والقيمة على الحساب نفسه. التقرير الذي وُجد ليكشف فرقًا
حقيقيًا كان يصرخ على حساب سليم.

الإصلاح: قراءة شجرة ١٢٠٠ كاملة (بأبوة الحسابات لا ببادئة الكود) + أي
حساب مخزون مربوط بفئة أو صنف.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from reports.services import inventory_book_value_reconciliation
from retail.models import Category, Product
from retail.tests import make_company
from warehouses.models import Warehouse
from django.test import TestCase


class InventoryReconciliationCustomAccountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="IBV-C", name="مخزن المطابقة", is_default=True
        )

    def _receive(self, product, quantity="10", unit_cost="50"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, invoice_date=self.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, self.user)
        return invoice

    def _product(self, sku, **extra):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
            **extra,
        )

    def test_product_linked_inventory_account_outside_the_tree_does_not_show_as_a_difference(self):
        """حساب مخزون مخصص للصنف: التقرير يطابق بصفر فرق."""
        custom = get_account(self.company, "1210")  # حساب مخزون قياسي تحت ١٢٠٠
        product = self._product("IBV-C1", inventory_account=custom)
        self._receive(product)

        payload = inventory_book_value_reconciliation(self.company)

        self.assertEqual(payload["difference"], "0.00")
        self.assertEqual(payload["rows_needing_review"], 0)
        self.assertEqual(payload["inventory_book_value"], "500.00")
        self.assertEqual(payload["gl_1200_balance"], "500.00")

    def test_category_linked_account_is_included(self):
        """الحساب المربوط على فئة المنتج يدخل المطابقة كذلك."""
        category = Category.objects.create(company=self.company, name="مواد طبية", inventory_account=None)
        from accounting.models import ChartOfAccount

        custom = ChartOfAccount.objects.create(
            company=self.company, code="1255", name_ar="مخزون مواد طبية", kind=ChartOfAccount.Kind.ASSET
        )
        category.inventory_account = custom
        category.save(update_fields=["inventory_account"])
        product = self._product("IBV-C2", category=category)
        self._receive(product)

        payload = inventory_book_value_reconciliation(self.company)

        self.assertEqual(payload["difference"], "0.00")
        self.assertEqual(payload["gl_1200_balance"], "500.00")

    def test_a_real_gap_is_still_reported(self):
        """الفرق الحقيقي يفضل يظهر: قيد يدوي على ١٢٠٠ بلا حركة مخزون."""
        from accounting.services import post_journal

        product = self._product("IBV-C3")
        self._receive(product)
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد يدوي على المخزون",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("300"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("300")},
            ],
            source_type="manual",
        )

        payload = inventory_book_value_reconciliation(self.company)

        self.assertEqual(payload["difference"], "-300.00")
        self.assertEqual(payload["rows_needing_review"], 1)
