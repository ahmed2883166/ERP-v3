"""خريطة سداد الفواتير: تخصيص المقدم واعي بتاريخ العكس وإعادة التفعيل (١ يناير).

قرار أحمد: التخصيص يُخصم **قبل** تاريخ عكس قيده، ولا يُخصم من تاريخ العكس
ورايحًا، ويعود يُخصم من تاريخ إعادة تفعيل العكس. الفحص القديم كان يمسح
التخصيص من كل التواريخ بمجرد وجود عكس — فتقرير تاريخي يسبق العكس يخالف
الأستاذ في نفس اللحظة.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, reverse_journal
from django.test import TestCase
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import CustomerAdvanceAllocation, Product, SalesInvoice
from retail.services import (
    create_customer_advance,
    post_sales_invoice,
    reverse_customer_advance_allocation,
    sales_invoice_payment_map,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


class AdvanceAllocationFlipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل مقدم عكس", opening_balance=Decimal("0")
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف عكس",
            sku="ADV-FLIP-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق عكس",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _allocated_invoice(self, *, allocation_day):
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("10000"),
            advance_date=self.today,
            created_by=self.user,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("20"), unit_price=Decimal("500"), tax_rate=Decimal("0")
        )
        invoice = post_sales_invoice(invoice, created_by=self.user)
        # تاريخ التخصيص مستند مستقل عن تاريخ قيده — يسمح بمقارنة تقرير
        # تاريخي يسبق العكس.
        CustomerAdvanceAllocation.objects.filter(invoice=invoice).update(allocation_date=allocation_day)
        return invoice

    def _state(self, invoice, as_of=None):
        return sales_invoice_payment_map(self.company, [invoice], as_of_date=as_of)[invoice.pk]

    def test_three_states_around_a_reversal(self):
        """الحالات التلاتة: قبل تاريخ العكس / من تاريخه / بعد إعادة التفعيل."""
        invoice = self._allocated_invoice(allocation_day=self.today)

        # ١) الحالة القائمة قبل أي عكس: التخصيص يُخصم.
        self.assertEqual(self._state(invoice)["payment_status"], "paid")

        allocation = invoice.advance_allocations.get()
        original_entry = allocation.journal_entry
        reverse_customer_advance_allocation(allocation, created_by=self.user)
        allocation.refresh_from_db()
        from accounting.models import JournalEntry

        reversal_entry = JournalEntry.objects.get(reversal_of=original_entry)
        reactivation = reverse_journal(reversal_entry, entry_date=self.today)
        # الفترة المفتوحة في الاختبار يوم واحد، فتُزحزح تواريخ قيدَي العكس
        # وحدها: عكس غدًا وإعادة تفعيل بعده — الحالة التي تفرّقها القاعدة.
        tomorrow = self.today + datetime.timedelta(days=1)
        day_after = tomorrow + datetime.timedelta(days=1)
        reversal_entry.entry_date = tomorrow
        reversal_entry.save(update_fields=["entry_date"])
        reactivation.entry_date = day_after
        reactivation.save(update_fields=["entry_date"])

        # ١) تقرير بتاريخ قبل تاريخ العكس ⇒ التخصيص ظاهر.
        self.assertEqual(
            self._state(invoice, as_of=self.today)["payment_status"],
            "paid",
            "قبل تاريخ العكس التخصيص يُخصم",
        )
        # ٢) تقرير بتاريخ العكس أو بعده ⇒ لا يُخصم.
        self.assertEqual(
            self._state(invoice, as_of=tomorrow)["payment_status"],
            "unpaid",
            "من تاريخ العكس ورايحًا التخصيص لا يُخصم",
        )
        self.assertEqual(
            self._state(invoice)["payment_status"],
            "paid",
            "الحالة الراهنة (قبل تاريخ العكس) لا تزال تخصم",
        )

        # ٣) إعادة تفعيل العكس ⇒ يعود التخصيص من تاريخ إعادة التفعيل.
        self.assertEqual(
            self._state(invoice, as_of=tomorrow)["payment_status"],
            "unpaid",
            "قبل إعادة التفعيل لا يعود التخصيص",
        )
        self.assertEqual(
            self._state(invoice, as_of=day_after)["payment_status"],
            "paid",
            "عكس العكس يعيد التخصيص للعمل من تاريخ إعادة التفعيل",
        )

    def test_report_before_the_allocation_date_ignores_it(self):
        invoice = self._allocated_invoice(allocation_day=self.today)

        before = self._state(invoice, as_of=self.today - datetime.timedelta(days=1))

        self.assertEqual(before["payment_status"], "unpaid", "قبل تاريخ التخصيص لا سداد")
        self.assertEqual(before["paid_amount"], Decimal("0"))
