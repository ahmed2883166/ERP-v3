"""بند ٦ — الشيك البديل يحمل عملته وقيمته الأجنبية، والسطر المقصوص يحمل نصيبه منها.

من التقرير: «تحويل الشيك البديل بيفقد amount_fc في الأسطر المقصوصة
جزئيًا (شيكات أجنبية)».

المؤكَّد على الكود قبل الإصلاح:
- `replace_cheque` كان ينادي `create_cheque` بلا currency/exchange_rate/
  amount_fc، فالشيك البديل يُنشأ محليًا ولو كان أصله أجنبيًا؛
- `_replacement_plan` كانت تنسخ `amount_fc` مع السطر الكامل وحده
  (`take == row.amount`)، فالسطر المقصوص جزئيًا يسقط نصيبه الأجنبي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year, get_or_create_currency
from modules.tests import make_company
from partners.models import Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.costing import receive_stock
from retail.models import Product
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, create_cheque, replace_cheque


class ReplacementForeignAmountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.usd = get_or_create_currency("USD")
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٦",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورّد بند ٦", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بند ٦",
            sku="P-B6",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="b6",
        )

    def _purchase_invoice(self, number, quantity):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=40),
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _foreign_cheque(self, allocations):
        """شيك صادر أجنبي: 31,000 محلي = 1,000 دولار بسعر 31."""
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-B6",
            bank_name="بنك مصر",
            amount=Decimal("31000"),
            issue_date=self.today - datetime.timedelta(days=10),
            due_date=self.today - datetime.timedelta(days=5),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            currency=self.usd,
            exchange_rate=Decimal("31"),
            amount_fc=Decimal("1000"),
            allocations=allocations,
        )
        return cheque

    def test_partial_row_keeps_its_share_of_the_foreign_amount(self):
        first = self._purchase_invoice("PI-B6-1", "200")
        second = self._purchase_invoice("PI-B6-2", "110")
        cheque = self._foreign_cheque(
            [
                {"invoice": first.pk, "amount": "20000", "amount_fc": "645.16"},
                {"invoice": second.pk, "amount": "11000", "amount_fc": "354.84"},
            ]
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-R",
            amount=Decimal("15500"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        # عملة الأصل وسعره يورَثان، والقيمة الأجنبية تُشتق بالمبلغ الجديد.
        self.assertEqual(replacement.currency_id, self.usd.pk)
        self.assertEqual(replacement.exchange_rate, Decimal("31.000000"))
        self.assertEqual(replacement.amount_fc, Decimal("500.00"))
        rows = list(replacement.allocations.all().order_by("id"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].invoice_id, first.pk)
        self.assertEqual(rows[0].amount, Decimal("15500.00"))
        # 645.16 × 15,500 ÷ 20,000 — نصيب السطر المقصوص.
        self.assertEqual(rows[0].amount_fc, Decimal("500.00"))

    def test_unchanged_amount_keeps_the_original_foreign_amount(self):
        first = self._purchase_invoice("PI-B6-3", "200")
        second = self._purchase_invoice("PI-B6-5", "110")
        cheque = self._foreign_cheque(
            [
                {"invoice": first.pk, "amount": "20000", "amount_fc": "645.16"},
                {"invoice": second.pk, "amount": "11000", "amount_fc": "354.84"},
            ]
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-R2",
            amount=Decimal("31000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        self.assertEqual(replacement.amount_fc, Decimal("1000.00"))
        self.assertEqual(replacement.exchange_rate, Decimal("31.000000"))
        rows = list(replacement.allocations.all().order_by("id"))
        self.assertEqual([row.amount_fc for row in rows], [Decimal("645.16"), Decimal("354.84")])

    def test_foreign_allocation_sums_to_the_replacement_cheque_amount(self):
        """حالة المراجعة: أسطر بنِسَب مختلفة عن سعر الشيك.

        31,000 = 1,000$ (سعر 31)، الأسطر 10,000/400$ + 21,000/600$، مقصوص
        لـ25,000 ⇒ الشيك الجديد 806.45$، ومجموع الأسطر لازم يساويه بالقرش.
        """
        first = self._purchase_invoice("PI-B6-6", "100")
        second = self._purchase_invoice("PI-B6-7", "210")
        cheque = self._foreign_cheque(
            [
                {"invoice": first.pk, "amount": "10000", "amount_fc": "322.58"},
                {"invoice": second.pk, "amount": "21000", "amount_fc": "677.42"},
            ]
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-R4",
            amount=Decimal("25000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        self.assertEqual(replacement.amount_fc, Decimal("806.45"))
        rows = list(replacement.allocations.all().order_by("id"))
        self.assertEqual([row.amount for row in rows], [Decimal("10000.00"), Decimal("15000.00")])
        total_fc = sum(row.amount_fc for row in rows)
        self.assertEqual(total_fc, replacement.amount_fc)
        # النسبة 400 : 428.57 محفوظة بعد القص ⇒ 389.32 : 417.13.
        self.assertEqual([row.amount_fc for row in rows], [Decimal("322.58"), Decimal("483.87")])

    def test_unchanged_amount_leaves_the_distribution_untouched(self):
        """استبدال بنفس المبلغ: التوزيع ما يتغيّرش ولا قرش (v4).

        أسطر بنِسَب مختلفة عن سعر الشيك (10,000/400 و21,000/600 بسعر 31)
        بيانات مشروعة؛ إعادة كتابتها بلا قص كانت تنقل سدادًا بين فاتورتين
        والشيك هو هو.
        """
        first = self._purchase_invoice("PI-B6-8", "100")
        second = self._purchase_invoice("PI-B6-9", "210")
        cheque = self._foreign_cheque(
            [
                {"invoice": first.pk, "amount": "10000", "amount_fc": "400"},
                {"invoice": second.pk, "amount": "21000", "amount_fc": "600"},
            ]
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-R5",
            amount=Decimal("31000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        self.assertEqual(replacement.amount_fc, Decimal("1000.00"))
        rows = list(replacement.allocations.all().order_by("id"))
        self.assertEqual([row.amount_fc for row in rows], [Decimal("400.00"), Decimal("600.00")])
        self.assertEqual(getattr(replacement, "warnings", []), [])

    def test_cut_with_odd_row_ratios_keeps_each_row_share_and_sums_to_the_cheque(self):
        """قص مع نِسَب مختلفة: المجموع = قيمة الشيك، وكل سطر محتفظ بنسبته."""
        first = self._purchase_invoice("PI-B6-10", "100")
        second = self._purchase_invoice("PI-B6-11", "210")
        cheque = self._foreign_cheque(
            [
                {"invoice": first.pk, "amount": "10000", "amount_fc": "400"},
                {"invoice": second.pk, "amount": "21000", "amount_fc": "600"},
            ]
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-R6",
            amount=Decimal("25000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        rows = list(replacement.allocations.all().order_by("id"))
        self.assertEqual(replacement.amount_fc, Decimal("806.45"))
        self.assertEqual(sum(row.amount_fc for row in rows), replacement.amount_fc)
        # النسبة 400 : 428.57 محفوظة بعد القص ⇒ 389.32 : 417.13.
        self.assertEqual([row.amount_fc for row in rows], [Decimal("389.32"), Decimal("417.13")])
        # النسبة بعيدة عن سعر الشيك ⇒ تحذير للعرض، لا رفض.
        self.assertTrue(getattr(replacement, "warnings", []))

    def test_rows_without_foreign_amount_are_left_alone(self):
        first = self._purchase_invoice("PI-B6-12", "100")
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-B6-LOCAL",
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today - datetime.timedelta(days=10),
            due_date=self.today - datetime.timedelta(days=5),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": first.pk, "amount": "10000"}],
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-LOCAL-R",
            amount=Decimal("6000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        self.assertIsNone(replacement.currency_id)
        row = replacement.allocations.get()
        self.assertEqual(row.amount, Decimal("6000.00"))
        self.assertIsNone(row.amount_fc)

    def test_amount_off_the_inherited_rate_derives_the_rate_instead_of_dropping_currency(self):
        first = self._purchase_invoice("PI-B6-4", "200")
        cheque = self._foreign_cheque([{"invoice": first.pk, "amount": "20000", "amount_fc": "645.16"}])
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        # 20,000 ÷ 31 = 645.1613 — لا يستقيم على قرشين بالسعر المورَّث.
        # المطلوب: يبقى الشيك أجنبيًا، ويُشتق السعر من القيمة الأجنبية.
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B6-R3",
            amount=Decimal("20000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        replacement.refresh_from_db()
        self.assertEqual(replacement.currency_id, self.usd.pk)
        self.assertEqual(replacement.amount_fc, Decimal("645.16"))
        self.assertEqual(replacement.amount, Decimal("20000.00"))
        self.assertAlmostEqual(float(replacement.exchange_rate), 31.0, places=3)
