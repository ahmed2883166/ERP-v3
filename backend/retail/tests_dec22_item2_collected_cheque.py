"""بند ٢ (حرج) — شيك رصيد عميل آخر **محصَّل** لا يُسقط مستحق/قوائم عميل آخر.

بند ٢ من تقرير سيناريو التجارة الخارجية (2026-12-22) على رأس a186f2c3 —
وهو أقدم من دمج #713 (73588823). هذا الملف يثبت أن الجذر (حوض التسويات
في _apply_post_dated_settlements) مُصلَح على main الحالي، ويثبّت المحفّز
الجديد من التقرير: شيك رصيد عميل محصَّل (وليس مجرد مستلَم) لعميل آخر.

السيناريو من التقرير النهائي (7 أنشطة، رأس a186f2c3):
عميل (ب) له شيك وارد مؤجل/مقدمة 15,000 (أو شيك رصيد 3,000) وهو بلا فواتير
بيع، ثم حساب مستحق/إيصال تحصيل لعميل آخر (أ) ⇒ KeyError و500 في
`/api/partners/customers/` و`/api/alerts/list/` وقائمة العملاء ولوحة التحكم.

قبل الإصلاح: `_apply_post_dated_settlements` كانت تكتب في حوض العميل بلا
مفتاح (`pool[customer_id] +=`) والحوض في مسار العميل الواحد قاموس عادي
فيه مفتاح عميل المسار وحده — فتسوية شيك عميل آخر تُسقط KeyError.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from cheques.models import Cheque
from cheques.services import create_cheque
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from cheques.services import clear_cheque
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount


class PostDatedSettlementOtherCustomerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        from accounting.services import get_account

        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ١",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بند ١",
            sku="P-ITEM1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="item1",
        )

    def _customer(self, name, opening=0):
        return create_customer_with_opening(company=self.company, name=name, opening_balance=opening)

    def _invoice(self, customer, number, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=amount / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _post_dated_received(self, customer, number, amount):
        """شيك وارد مؤجل على رصيد العميل — بلا فواتير بيع له."""
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_collected_balance_cheque_of_another_customer(self):
        other = self._customer("عميل ب — شيك رصيد محصّل")
        cheque = self._post_dated_received(other, "CH-ITEM2-BAL", "3000")
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

        customer = self._customer("عميل أ — فاتورة")
        self._invoice(customer, "SI-ITEM2-A", Decimal("10000"))
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("10000.00"))

    def test_collected_balance_cheque_then_customers_api(self):
        other = self._customer("عميل ب — شيك محصّل ٢")
        cheque = self._post_dated_received(other, "CH-ITEM2-BAL2", "3000")
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        customer = self._customer("عميل أ — شاشات ٢")
        self._invoice(customer, "SI-ITEM2-B", Decimal("10000"))
        client = APIClient()
        client.force_authenticate(user=self.user)
        r = client.get("/api/partners/customers/")
        self.assertEqual(r.status_code, 200, r.content[:800])
