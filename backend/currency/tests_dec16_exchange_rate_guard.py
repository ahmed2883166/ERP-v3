"""بند ١٦ (تقرير ١٦ ديسمبر): تعديل/حذف سعر صرف تاريخي بلا حارس.

السعر تاريخي: كل ما حُسب به صار لقطة معتمدة (إعادة تقييم مرحّلة)،
وتحويل الافتتاحي في المطابقة البنكية يُقرأ من جدول الأسعار وقت العرض.
تعديل سعر ٣١ يناير بعد إعادة تقييم يناير يجعل معاينة فبراير ترحّل فرقًا
تصحيحيًا غير مقصود، ويغيّر تحويل افتتاحي حساب أجنبي بأثر رجعي. الحارس:
سعر اعتمدت عليه إعادة تقييم مرحّلة أو مطابقة مكتملة لا يُعدّل ولا يُحذف؛
البديل سعر جديد بتاريخ لاحق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_fiscal_year, get_or_create_currency
from partners.services import create_customer_with_opening
from reconciliation.services import complete_reconciliation, create_reconciliation
from retail.models import SalesInvoice
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount

from .models import ExchangeRate, FxInvoiceRevaluation
from .services import assert_exchange_rate_editable
from .tests import make_company
from accounting.services import get_account

JAN_1 = datetime.date(2026, 1, 1)
JAN_31 = datetime.date(2026, 1, 31)
FEB_10 = datetime.date(2026, 2, 10)


class ExchangeRateHistoricalGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.rate = ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=JAN_31, rate=Decimal("50")
        )

    def _revaluation(self):
        customer = create_customer_with_opening(company=self.company, name="عميل أجنبي", opening_balance=0)
        from retail.models import Product

        product = Product.objects.create(
            company=self.company,
            name="صنف أجنبي",
            sku="FX-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("50"),
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=JAN_1,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(product=product, quantity=Decimal("1"), unit_price=Decimal("100"), tax_rate=Decimal("0"))
        invoice = post_sales_invoice(invoice, created_by=self.user)
        return FxInvoiceRevaluation.objects.create(
            company=self.company,
            currency=self.usd,
            invoice_kind=FxInvoiceRevaluation.InvoiceKind.SALES,
            sales_invoice=invoice,
            as_of_date=FEB_10,
            rate=Decimal("55"),
            remaining_fc=Decimal("100"),
            carrying_base_before=Decimal("5000"),
            target_base=Decimal("5500"),
            difference=Decimal("500"),
            cumulative_difference=Decimal("500"),
            status=FxInvoiceRevaluation.Status.POSTED,
        )

    def test_rate_used_by_posted_revaluation_is_locked(self):
        self._revaluation()
        with self.assertRaisesMessage(ValueError, "إعادة تقييم"):
            assert_exchange_rate_editable(self.rate)
        with self.assertRaisesMessage(ValueError, "لا يُحذف"):
            assert_exchange_rate_editable(self.rate, deleting=True)

    def test_rate_used_by_completed_reconciliation_is_locked(self):
        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولاري",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        recon = create_reconciliation(
            company=self.company,
            treasury_account=bank,
            year=2026,
            month=2,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        complete_reconciliation(recon, user=self.user)
        with self.assertRaisesMessage(ValueError, "مطابقة بنكية مكتملة"):
            assert_exchange_rate_editable(self.rate)

    def test_unused_rate_can_be_edited_and_deleted(self):
        assert_exchange_rate_editable(self.rate)
        response = self.client.patch(f"/api/currency/rates/{self.rate.pk}/", {"rate": "51"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        response = self.client.delete(f"/api/currency/rates/{self.rate.pk}/")
        self.assertEqual(response.status_code, 204, response.data)

    def test_api_refuses_edit_and_delete_of_locked_rate(self):
        self._revaluation()
        response = self.client.patch(f"/api/currency/rates/{self.rate.pk}/", {"rate": "51"}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.rate.refresh_from_db()
        self.assertEqual(self.rate.rate, Decimal("50"))
        response = self.client.delete(f"/api/currency/rates/{self.rate.pk}/")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertTrue(ExchangeRate.objects.filter(pk=self.rate.pk).exists())
