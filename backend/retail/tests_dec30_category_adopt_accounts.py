"""سيناريو إنشاء تصنيف من حساب دليل غير مربوط، ثم الترحيل على حسابه.

الحكاية كاملة على شركة تُنشأ داخل التست: الشجرة الافتراضية فيها ١٢٠٠/٥٠٠٠/٤٠٠٠
وهي حسابات الجذر التي تعمل عليها كل فئة غير مربوطة. المستخدم يضيف حسابات
فرعية في الشجرة الثلاث (١٢٥٠ مخزون، ٥٠١٠ تكلفة، ٤٠٢٠ إيراد)، الشاشة تعرضها
في بانر «حسابات غير مربوطة»، ويضغط «أضِفه كفئة». بعدها يُنشأ صنف في الفئة
الجديدة وتُرحّل عليه فاتورة بيع: الإيراد على ٤٠٢٠، التكلفة على ٥٠١٠،
والمخزون من ١٢٥٠ — لا من الجذور.

المهم في السيناريو أن الربط من الشاشة وحده لا يكفي: القيد هو الإثبات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import get_account
from core.testing import unique_company_name
from core.services import create_company_with_setup
from accounting.services import seed_default_chart
from partners.models import Customer
from retail.costing import receive_stock
from retail.models import Category, Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import post_sales_invoice
from retail.tests import make_company


class CategoryAdoptThenPostTests(TestCase):
    def setUp(self):
        # شركة كاملة من مُهيّئ اختبارات التجزئة: الدليل، الوحدات (تجارة وتجزئة
        # مفعّلة)، الأدوار، ومدير بصلاحيات كاملة.
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.inventory = self._sub("1200", "1250", "مخزون مواد طبية", ChartOfAccount.Kind.ASSET)
        self.cogs = self._sub("5000", "5010", "تكلفة المواد الطبية", ChartOfAccount.Kind.EXPENSE)
        self.revenue = self._sub("4000", "4020", "إيراد المواد الطبية", ChartOfAccount.Kind.REVENUE)
        self.customer = Customer.objects.create(company=self.company, name="عميل التست")

    def _sub(self, parent_code, code, name_ar, kind):
        parent = ChartOfAccount.objects.get(company=self.company, code=parent_code)
        return ChartOfAccount.objects.create(company=self.company, code=code, name_ar=name_ar, kind=kind, parent=parent)

    def _unlinked_codes(self):
        resp = self.client.get(f"/api/retail/categories/unlinked/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        return {(row["code"], row["field"]) for row in resp.data}

    def _adopt(self, account, field):
        resp = self.client.post(
            f"/api/retail/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": account.pk, "field": field},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _balance(self, code):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code=code)
        debits = sum((row.debit for row in rows), Decimal("0"))
        credits = sum((row.credit for row in rows), Decimal("0"))
        return (debits - credits).quantize(Decimal("0.01"))

    def test_adopt_three_accounts_then_sales_invoice_posts_on_them(self):
        # ١) قبل الربط: الحسابات الثلاثة الفرعية معروضة كغير مربوطة، والجذور ليست كذلك.
        before = self._unlinked_codes()
        for code, field in (
            ("1250", "inventory_account"),
            ("5010", "cogs_account"),
            ("4020", "revenue_account"),
        ):
            self.assertIn((code, field), before)
        self.assertNotIn(("1200", "inventory_account"), before)

        # ٢) «أضِفه كفئة» لكل حساب: تُنشأ فئة مربوطة بالحساب.
        for account, field in (
            (self.inventory, "inventory_account"),
            (self.cogs, "cogs_account"),
            (self.revenue, "revenue_account"),
        ):
            payload = self._adopt(account, field)
            self.assertEqual(len(payload), 1, payload)
            self.assertEqual(payload[0][field], account.pk)
            self.assertNotIn((account.code, field), self._unlinked_codes())

        # فئة واحدة تحمل الثلاثة؟ لا — كل «أضِفه كفئة» ينشئ فئة باسم الحساب،
        # فالحسابات الثلاثة على ثلاث فئات. نُكمل بفئة واحدة مربوطة بالثلاثة
        # كما يفعل المستخدم من شاشة الفئة، ليكون الترحيل على حساب واحد لكل دور.
        category = Category.objects.create(
            company=self.company,
            name="مواد طبية",
            inventory_account=self.inventory,
            cogs_account=self.cogs,
            revenue_account=self.revenue,
        )
        product = Product.objects.create(
            company=self.company,
            name="شاش طبي",
            sku="MED-1",
            category=category,
            sale_price=Decimal("100"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="ADOPT-1",
        )

        # ٣) فاتورة بيع ٤ وحدات × ١٠٠: الإيراد ٤٠٠ والتكلفة ٢٠٠.
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("4"), unit_price=Decimal("100")
        )
        post_sales_invoice(invoice, created_by=self.user)

        entry = JournalEntry.objects.get(company=self.company, source_type="sales_invoice", source_id=str(invoice.pk))
        lines = list(JournalLine.objects.filter(entry=entry).select_related("account"))
        debits = sum((line.debit for line in lines), Decimal("0"))
        credits = sum((line.credit for line in lines), Decimal("0"))
        self.assertEqual(debits, credits, "قيد الفاتورة غير متوازن")
        sides = {(line.account.code, "debit" if line.debit else "credit"): line.debit or line.credit for line in lines}

        # ٤) الترحيل على الحسابات الجديدة، والجذور صفر.
        self.assertEqual(sides[("4020", "credit")], Decimal("400.00"))
        self.assertEqual(sides[("5010", "debit")], Decimal("200.00"))
        self.assertEqual(sides[("1250", "credit")], Decimal("200.00"))
        for root in ("4000", "5000", "1200"):
            self.assertEqual(self._balance(root), Decimal("0.00"), f"الترحيل وقع على الجذر {root}")

        # ٥) المخزون تبع الترحيل: ٦ وحدات بقيمة ٣٠٠.
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("6.000"))
        self.assertEqual(stock.book_value, Decimal("300.00"))

    def test_adopt_all_links_every_unlinked_account(self):
        self.assertTrue(self._unlinked_codes())
        resp = self.client.post(
            f"/api/retail/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "all": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._unlinked_codes(), set())

    def test_adopt_refuses_an_account_from_another_company(self):
        other = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(other)
        foreign = ChartOfAccount.objects.get(company=other, code="1200")
        resp = self.client.post(
            f"/api/retail/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": foreign.pk, "field": "inventory_account"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Category.objects.filter(company=self.company, inventory_account=foreign).exists())

    def test_adopt_refuses_a_field_that_is_not_a_product_account(self):
        resp = self.client.post(
            f"/api/retail/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": self.inventory.pk, "field": "depreciation_account"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_default_chart_roots_stay_untouched_by_adoption(self):
        """الربط لا يُنشئ حسابات في شجرة العميل ولا يحرّك الجذور."""
        before = ChartOfAccount.objects.filter(company=self.company).count()
        self._adopt(self.inventory, "inventory_account")
        self._adopt(self.cogs, "cogs_account")
        self._adopt(self.revenue, "revenue_account")
        self.assertEqual(ChartOfAccount.objects.filter(company=self.company).count(), before)
        for code in ("1200", "5000", "4000"):
            self.assertEqual(get_account(self.company, code).code, code)
