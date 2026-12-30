"""النقدية المتوقعة في إغلاق الوردية تعرف الإيداع/السحب البنكي داخل الوردية.

التحويل بين الدرج والبنك لا يكتب حركة خزينة على طرفيه، فكان يغيب عن
المتوقع كله: إيداع ٣٠٠ من الدرج يترك الدرج ٢٠٠ والمتوقع ٥٠٠، فيظهر عجز
وهمي ٣٠٠ في محضر الإغلاق. الإيداع (الدرج مُرسل) يقلّل المتوقع، والسحب من
البنك إلى الدرج يزيده، وعكس التحويل داخل الوردية يلغي أثره.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, Stock
from retail.services import close_pos_session
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction, post_treasury_transfer

POS_SESSIONS_URL = "/api/retail/pos-sessions/"


class PosExpectedCashDepositsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل وردية", opening_balance=0)
        cls.drawer = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الكاشير",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("0"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف وردية",
            sku="POSS1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("20"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # رصيد البنك يبدأ من إيداع حقيقي، وإلا خرج التحويل برصيد سالب.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self._today(),
            counterpart_account=get_account(self.company, "3000"),
            created_by=self.user,
        )
        resp = self.client.post(
            POS_SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.drawer.pk, "opening_balance": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.session = self.client.get(f"{POS_SESSIONS_URL}{resp.data['id']}/").data
        self.session_id = resp.data["id"]

    def _today(self):
        from django.utils import timezone

        return timezone.localdate()

    def _open_session(self):
        from retail.models import PosSession

        return PosSession.objects.get(pk=self.session_id)

    def _close(self, counted):
        return close_pos_session(self._open_session(), counted_cash=Decimal(counted), closed_by=self.user)

    def test_bank_to_drawer_transfer_increases_the_expected_cash(self):
        """سحب ٢٠٠ من البنك إلى الدرج: المتوقع ٥٠٠ + ٢٠٠ = ٧٠٠."""
        post_treasury_transfer(
            company=self.company,
            from_account=self.bank,
            to_account=self.drawer,
            amount=Decimal("200"),
            transfer_date=self._today(),
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        closed = self._close("700")
        self.assertEqual(closed.expected_cash, Decimal("700.00"))
        self.assertEqual(closed.cash_difference, Decimal("0.00"))
        self.assertEqual(Decimal(str(closed.z_report["drawer_transfers_in"])), Decimal("200.00"))

    def test_drawer_to_bank_deposit_reduces_the_expected_cash(self):
        """إيداع ٣٠٠ من الدرج في البنك: المتوقع ٥٠٠ − ٣٠٠ = ٢٠٠."""
        post_treasury_transfer(
            company=self.company,
            from_account=self.drawer,
            to_account=self.bank,
            amount=Decimal("300"),
            transfer_date=self._today(),
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        closed = self._close("200")
        self.assertEqual(closed.expected_cash, Decimal("200.00"))
        self.assertEqual(closed.cash_difference, Decimal("0.00"))
        self.assertEqual(Decimal(str(closed.z_report["drawer_transfers_out"])), Decimal("300.00"))

    def test_transfer_reversed_in_the_same_shift_leaves_the_expected_cash_unchanged(self):
        """تحويل عُكس داخل الوردية: أثره صفر على المتوقع."""
        from treasury.services import reverse_treasury_transfer

        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.drawer,
            to_account=self.bank,
            amount=Decimal("300"),
            transfer_date=self._today(),
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        reverse_treasury_transfer(transfer, created_by=self.user, confirm_negative_treasury=True)
        closed = self._close("500")
        self.assertEqual(closed.expected_cash, Decimal("500.00"))
        self.assertEqual(closed.cash_difference, Decimal("0.00"))

    def test_cash_sale_and_deposit_together(self):
        """بيع نقدي ٢٠٠ ثم إيداع ٥٠٠: المتوقع ٥٠٠ + ٢٠٠ − ٥٠٠ = ٢٠٠."""
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "items": [{"product": self.product.pk, "quantity": "2"}],
                "payment_method": "CASH",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        post_treasury_transfer(
            company=self.company,
            from_account=self.drawer,
            to_account=self.bank,
            amount=Decimal("500"),
            transfer_date=self._today(),
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        closed = self._close("200")
        self.assertEqual(closed.expected_cash, Decimal("200.00"))
        self.assertEqual(closed.cash_difference, Decimal("0.00"))
