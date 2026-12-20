"""fixes23 G3 — قفل الصف قبل فحص الحالة (بنود 3، 9، 10).

كل اختبار يمرر كائنًا قديم الحالة (كما يراه طلب متزامن ثانٍ قبل
القفل): بلا قفل وإعادة قراءة يمر الإجراء الثاني، ومعهما يُرفض.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import get_account, post_journal
from cheques.models import Cheque
from cheques.services import bounce_cheque, cancel_cheque, create_cheque
from core.models import Branch
from hr.services import available_liability_balance, settle_payroll_liability
from partners.models import Customer
from retail.costing import receive_stock
from retail.models import Product, Stock, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer
from retail.tests import make_company
from treasury.models import TreasuryAccount


class Fixes23g3LockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = Customer.objects.create(company=cls.company, name="عميل", opening_balance=Decimal("0"))

    def _cheque(self, number):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            created_by=self.user,
        )

    def test_stale_cheque_cannot_bounce_twice(self):
        cheque = self._cheque("CH-G3-1")
        stale = Cheque.objects.get(pk=cheque.pk)  # PENDING كما قبل الارتداد الأول
        bounce_cheque(cheque, user=self.user)
        with self.assertRaises(ValueError):
            bounce_cheque(stale, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

    def test_stale_cheque_cannot_cancel_twice(self):
        """النسخة القديمة لا تُلغي شيكًا أُلغي بالفعل (حارس التسلسل).

        الشيك المرتد صار قابلًا للإلغاء (M-013): ورقة ارتدت ولن تُستخدم
        تُغلق بدل أن تبقى مرتدة بلا نهاية — فالحارس هنا على الإلغاء المزدوج.
        """
        cheque = self._cheque("CH-G3-2")
        stale = Cheque.objects.get(pk=cheque.pk)
        cancel_cheque(cheque, user=self.user)
        with self.assertRaises(ValueError):
            cancel_cheque(stale, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)

    def test_payroll_settlement_cannot_exceed_liability(self):
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="التزام مرتبات",
            lines=[
                {"account": get_account(self.company, "6200"), "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2200"), "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            created_by=self.user,
        )
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("20000"),
            current_balance=Decimal("20000"),
        )
        settle_payroll_liability(
            company=self.company,
            treasury_account=cash,
            amount=Decimal("7000"),
            settlement_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(available_liability_balance(self.company), Decimal("3000.00"))
        with self.assertRaises(ValidationError):
            settle_payroll_liability(
                company=self.company,
                treasury_account=cash,
                amount=Decimal("7000"),
                settlement_date=self.today,
                created_by=self.user,
            )
        self.assertEqual(available_liability_balance(self.company), Decimal("3000.00"))

    def test_stale_stock_transfer_cannot_post_twice(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="G3-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("40"),
            source_type="test",
            source_id="g3-open",
        )
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=branch2,
            number="TRF-G3-1",
            transfer_date=self.today,
        )
        StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal("10"))
        stale = StockTransfer.objects.get(pk=transfer.pk)  # DRAFT كما قبل الترحيل الأول
        post_stock_transfer(transfer, created_by=self.user)
        with self.assertRaises(ValueError):
            post_stock_transfer(stale, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=branch2, product=product).quantity, Decimal("10"))
