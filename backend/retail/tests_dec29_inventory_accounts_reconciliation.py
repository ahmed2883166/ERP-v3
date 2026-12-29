"""مطابقة قيمة المخزون الدفترية مع **كل** حسابات المخزون، لا 1200 وحدها.

العيب (مراجعة أحمد): `inventory_book_value_reconciliation` كانت تجمع
`Stock.book_value` وتقارنه برصيد الحساب 1200 فقط، بينما الصنف أو فئته قد
يُرحَّل على حساب مخزون مخصص (1250) عبر `ProductAccountResolver` — فيظهر
فرق وهمي بمقدار كل ما رُحّل على الحساب المخصص.

القاعدة الآن: حسابات المخزون = شجرة 1200 بأي عمق + كل حساب مخزون مربوط
بفئة صنف أو بصنف، والمقارنة تُعرض لكل حساب مع الإجمالي.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from retail.accounts import inventory_account_codes
from retail.costing import receive_stock
from retail.models import Category, Product
from retail.tests import make_company
from reports.services import inventory_book_value_reconciliation


class InventoryAccountsReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # حساب مخزون مخصص داخل شجرة 1200، وفئة تربطه بصنفها.
        cls.medical_inventory = ChartOfAccount.objects.create(
            company=cls.company, code="1250", name_ar="مخزون المواد الطبية", kind=ChartOfAccount.Kind.ASSET
        )
        cls.category = Category.objects.create(
            company=cls.company, name="مواد طبية", inventory_account=cls.medical_inventory
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="شاش طبي",
            sku="REC-1250",
            category=cls.category,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )

    def test_custom_inventory_account_is_part_of_the_reconciliation(self):
        """٥٠٠ على ١٢٥٠ و١٢٠٠ صفر ⇒ فرق صفر، لا ٥٠٠ وهمية."""
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="inv-1250",
        )
        report = inventory_book_value_reconciliation(self.company)

        self.assertEqual(Decimal(report["inventory_book_value"]), Decimal("500.00"))
        self.assertEqual(Decimal(report["gl_1200_balance"]), Decimal("500.00"), "رصيد ١٢٥٠ المخصص يجب أن يدخل المقارنة")
        self.assertEqual(Decimal(report["difference"]), Decimal("0.00"))
        self.assertEqual(report["rows_needing_review"], 0)

        by_code = {row["account_code"]: row for row in report["accounts"]}
        self.assertIn("1250", by_code)
        self.assertEqual(Decimal(by_code["1250"]["inventory_book_value"]), Decimal("500.00"))
        self.assertEqual(Decimal(by_code["1250"]["gl_balance"]), Decimal("500.00"))
        self.assertEqual(Decimal(by_code["1250"]["difference"]), Decimal("0.00"))
        self.assertFalse(by_code["1250"]["needs_review"])
        self.assertEqual(Decimal(by_code["1200"]["gl_balance"]), Decimal("0.00"))

    def test_inventory_codes_cover_the_tree_and_the_linked_accounts(self):
        codes = inventory_account_codes(self.company)
        self.assertIn("1200", codes)
        self.assertIn("1250", codes)

    def test_a_real_difference_is_still_surfaced_per_account(self):
        """حركة رُحّلت على ١٢٥٠ بلا تحديث قيمة الصف تظهر كسطر مراجعة لحسابها."""
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="inv-1250-b",
        )
        # نُلغي قيمة الصف فقط (قيد الأستاذ يبقى) ⇒ الفرق يجب أن يظهر على ١٢٥٠.
        from retail.models import Stock

        Stock.objects.filter(company=self.company, product=self.product).update(book_value=Decimal("300"))
        report = inventory_book_value_reconciliation(self.company)
        self.assertEqual(Decimal(report["difference"]), Decimal("200.00"))
        by_code = {row["account_code"]: row for row in report["accounts"]}
        self.assertEqual(Decimal(by_code["1250"]["difference"]), Decimal("200.00"))
        self.assertTrue(by_code["1250"]["needs_review"])
