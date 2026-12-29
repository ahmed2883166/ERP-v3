"""المتوقع النقدي في إقفال الوردية يتأثر بتحويلات الخزينة (إيداع/سحب).

العيب (مراجعة أحمد): إيداع ٤٠٠ من الدرج إلى البنك داخل الوردية لم يكن
يخصم من المتوقع — تحويلات الخزينة تُرحَّل بقيدها ولا تُنشئ حركة خزينة،
فلا يراها حساب `drawer_moves`. الدرج فيه ١٠٠ والمتوقع ٥٠٠ فيظهر عجز وهمي
‎−٤٠٠ ويُحاسَب الكاشير على نقد أودعه البنك.

الحارس: افتتاحي ٥٠٠ + مبيعات ٧٠٠ − إيداع ٤٠٠ ⇒ متوقع ٨٠٠، ومعدود ٨٠٠ ⇒
فرق صفر. والتحويل العكسي (بنك ← درج) يزيد المتوقع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice
from retail.services import close_pos_session, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transfer


class PosExpectedCashWithTreasuryTransfersTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل وردية", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف وردية",
            sku="POS-DEP-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="pos-dep",
        )
        cls.today = datetime.date.today()

    def _session(self, opening="500"):
        return PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal(opening),
        )

    def _cash_sale(self, session, amount="700"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"SI-POSDEP-{SalesInvoice.objects.count() + 1}",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("7"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_bank_deposit_reduces_the_expected_cash(self):
        session = self._session("500")
        self._cash_sale(session, "700")
        post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("400"),
            transfer_date=self.today,
            description="إيداع بنكي",
            created_by=self.user,
        )

        close_pos_session(session, counted_cash=Decimal("800"), closed_by=self.user)
        session.refresh_from_db()

        self.assertEqual(Decimal(session.expected_cash), Decimal("800.00"), "الإيداع لم يخصم من المتوقع")
        self.assertEqual(Decimal(session.cash_difference), Decimal("0.00"))

    def test_bank_to_drawer_transfer_increases_the_expected_cash(self):
        session = self._session("500")
        self._cash_sale(session, "700")
        post_treasury_transfer(
            company=self.company,
            from_account=self.bank,
            to_account=self.cash,
            amount=Decimal("200"),
            transfer_date=self.today,
            description="سحب من البنك للدرج",
            created_by=self.user,
        )

        close_pos_session(session, counted_cash=Decimal("1400"), closed_by=self.user)
        session.refresh_from_db()

        self.assertEqual(Decimal(session.expected_cash), Decimal("1400.00"))
        self.assertEqual(Decimal(session.cash_difference), Decimal("0.00"))
