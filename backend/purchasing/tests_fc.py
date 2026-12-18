"""مرتجع شراء وأصل بفاتورة عملة أجنبية: قيمة دفترية وفروق محققة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, post_journal
from assets.models import Asset
from assets.services import resolve_asset_accounts, seed_asset_categories
from core.services import get_or_create_currency
from currency.models import FxInvoiceRevaluation
from partners.services import create_supplier_with_opening
from retail.models import Product

from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return
from currency.tests import make_company


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((l.debit - l.credit for l in lines), Decimal("0"))


class ForeignCurrencyPurchaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.usd = get_or_create_currency("USD")
        cls.today = datetime.date.today()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            sku="FC-1",
            name="صنف",
            cost_method="FIFO",
            purchase_price=Decimal("400"),
            sale_price=Decimal("500"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()
        self.usd.refresh_from_db()

    def _fc_invoice(self):
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FC-1",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total=Decimal("100"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=inv,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(inv, user=self.user)
        inv.refresh_from_db()
        return inv

    def _return(self, inv, qty="2"):
        ret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=inv,
            number="PR-FC-1",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=ret,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(ret, user=self.user)
        return ret

    def test_fc_return_at_original_rate_no_fx_difference(self):
        inv = self._fc_invoice()
        self.assertEqual(inv.total, Decimal("4000.00"))
        self.assertEqual(inv.total_fc, Decimal("100"))
        self._return(inv)
        # AP مدين 800 (2×10×40) والمخزون دائن 800 — بلا ربح وهمي.
        self.assertEqual(gl(self.company, "2000"), Decimal("-3200"))
        self.assertEqual(gl(self.company, "1200"), Decimal("3200"))
        self.assertEqual(gl(self.company, "4200"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0"))

    def test_fc_return_after_revaluation_at_carrying_value(self):
        inv = self._fc_invoice()
        # إعادة تقييم: الالتزام 4000 → 4400 (فرق 400 خسارة غير محققة).
        # الحساب 5720 لا 5710: الفرق غير محقق حتى السداد أو المرتجع.
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="إعادة تقييم",
            lines=[
                {"account": get_account(self.company, "5720"), "debit": Decimal("400"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("400")},
            ],
            created_by=self.user,
        )
        FxInvoiceRevaluation.objects.create(
            company=self.company,
            currency=self.usd,
            invoice_kind="PURCHASE",
            purchase_invoice=inv,
            as_of_date=self.today,
            rate=Decimal("44"),
            remaining_fc=Decimal("100"),
            carrying_base_before=Decimal("4000"),
            target_base=Decimal("4400"),
            difference=Decimal("400"),
            cumulative_difference=Decimal("400"),
            journal_entry=entry,
        )
        self._return(inv)
        # مرتجع $20 من التزام دفتري 4400/$100 → AP مدين 880، مخزون
        # دائن 800 (تكلفة الاستلام)، والفرق 80 نصيب المرتجع من فروق إعادة
        # التقييم: يخرج من 5720 (غير محقق) لا ربحًا محققًا في 4710.
        self.assertEqual(gl(self.company, "2000"), Decimal("-3520"))
        self.assertEqual(gl(self.company, "1200"), Decimal("3200"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0"))
        self.assertEqual(gl(self.company, "5720"), Decimal("320"))

    def test_fc_asset_acquisition_invoice(self):
        seed_asset_categories(self.company)
        cat = self.company.asset_categories.first()
        accounts = resolve_asset_accounts(self.company, category=cat)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            code="FA-FC",
            name_ar="معدة",
            category=cat,
            acquisition_date=self.today,
            depreciation_start_date=self.today,
            useful_life_months=60,
            original_cost=Decimal("0"),
            base_cost=Decimal("0"),
            **accounts,
        )
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FA-FC",
            invoice_date=self.today,
            asset=asset,
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total=Decimal("1000"),
        )
        post_purchase_invoice(inv, user=self.user)
        asset.refresh_from_db()
        inv.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("40000"))
        self.assertEqual(inv.total, Decimal("40000.00"))
        self.assertEqual(inv.total_fc, Decimal("1000"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-40000"))
