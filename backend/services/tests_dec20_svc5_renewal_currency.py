"""SVC-5 — التجديد يفقد عملة العقد.

قبل الإصلاح: `renew_contract` ينسخ الفرع والعميل والسعر والساعات والضريبة
ووصف العقد، وينسى **العملة** — فعقد متعاقد عليه بالدولار يُجدَّد بعملة فارغة،
وتعود فاتورة الدورة التالية إلى عملة الشركة الافتراضية بسعر يوم الفوترة.
هذا هو نفس العيب الذي أغلقه MH-096 على العقد الأصلي، ويعود من باب التجديد.

بعد الإصلاح: العقد المجدد يرث عملة العقد الأصلي، ودورة الفوترة التالية
تُفوتر بالعملة نفسها وبسعر الصرف الفعّال في تاريخها.
"""

import datetime
from decimal import Decimal

from core.models import Currency
from currency.models import ExchangeRate
from retail.models import SalesInvoice

from .tests import ServicesBase


class RenewalKeepsCurrencyTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار أمريكي", symbol="$")
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=self.today.replace(day=1),
            rate=Decimal("48.500000"),
        )
        self.month_start = self.today.replace(day=1)

    def _expiring_usd_contract(self):
        """عقد دولاري انتهى بنهاية الشهر الماضي: التجديد يبدأ أول هذا الشهر."""
        return self.make_contract(
            title="اشتراك دولاري",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.month_start - datetime.timedelta(days=40)),
            end_date=str(self.month_start - datetime.timedelta(days=1)),
            currency=self.usd.pk,
        )

    def _renew(self, contract_id, **payload):
        resp = self.client.post(f"/api/services/contracts/{contract_id}/renew/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_renewal_keeps_the_contract_currency(self):
        contract = self._expiring_usd_contract()
        self.activate_contract(contract["id"])
        renewed = self._renew(contract["id"], start_date=str(self.month_start), price="1200")
        self.assertEqual(renewed["currency"], self.usd.pk)

    def test_renewed_contract_invoice_keeps_the_currency(self):
        contract = self._expiring_usd_contract()
        self.activate_contract(contract["id"])
        renewed = self._renew(contract["id"], start_date=str(self.month_start), price="1200")
        self.activate_contract(renewed["id"])
        resp = self.client.post(
            f"/api/services/contracts/{renewed['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["sales_invoice"])
        self.assertEqual(invoice.currency_id, self.usd.pk)
        self.assertEqual(invoice.subtotal_fc, Decimal("1200.00"))
