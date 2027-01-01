"""المخزون الافتراضي (1200): من ربط إعدادات المحاسبة لا من كود محفور.

شجرة الشركة هنا بأكواد مختلفة (1200 ← 9430). حل حساب الصنف يبقى أولًا
(منتج > فئة)، والربط هو السقوط الأخير لبند بلا حساب — بلا إنشاء 1200.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, inventory_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from retail.accounts import resolve_product_accounts
from retail.models import Product


class InventoryAccountLinkTests(TestCase):
    def _company(self, rename=True, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        if rename:
            ChartOfAccount.objects.filter(company=company, code="1200").update(code="9430")
        row = accounting_settings(company)
        if link:
            row.inventory_account = ChartOfAccount.objects.get(company=company, code="9430")
            row.save(update_fields=["inventory_account"])
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(inventory_account(company).code, "9430")

    def test_missing_link_and_missing_code_refuses_without_creating(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            inventory_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1200").exists())

    def test_product_without_account_falls_back_to_linked_inventory(self):
        company = self._company()
        product = Product.objects.create(
            company=company, name="صنف بلا حساب", sku="INV1", purchase_price=1, sale_price=2, cost_method="FIFO"
        )
        accounts = resolve_product_accounts(company, product=product)
        self.assertEqual(accounts["inventory_account"].code, "9430")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1200").exists())

    def test_product_explicit_account_still_wins(self):
        company = self._company()
        explicit = ChartOfAccount.objects.create(
            company=company, code="9431", name_ar="مخزون مواد طبية", kind=ChartOfAccount.Kind.ASSET
        )
        product = Product.objects.create(
            company=company,
            name="صنف بحساب",
            sku="INV2",
            purchase_price=1,
            sale_price=2,
            cost_method="FIFO",
            inventory_account=explicit,
        )
        accounts = resolve_product_accounts(company, product=product)
        self.assertEqual(accounts["inventory_account"].code, "9431")

    def test_unlinked_product_resolution_refuses_instead_of_creating(self):
        company = self._company(link=False)
        product = Product.objects.create(
            company=company, name="صنف بلا ربط", sku="INV3", purchase_price=1, sale_price=2, cost_method="FIFO"
        )
        with self.assertRaises(ValueError):
            resolve_product_accounts(company, product=product)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1200").exists())
