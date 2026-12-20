"""MH-009 — تجديد بسعر جديد وإنهاء منتصف فترة بتسوية.

قبل الإصلاح: لا تجديد (تعديل السعر ممنوع بعد أول دورة) ولا إنهاء منتصف
فترة (لا حالة ولا تسوية)، فالعقد المُلغى يبقى نشطًا حتى نهايته والعميل
يدفع شهرًا لم يستخدمه.
بعد الإصلاح: التجديد عقد جديد بسعر جديد مربوط بالقديم، والإنهاء يسوّي
الأيام غير المستخدمة بإشعار دائن على فاتورة الدورة.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from retail.models import SalesInvoice, SalesReturn
from retail.services import invoice_remaining_for_allocation
from services.models import ServiceContract

from .tests import ServicesBase


class RenewContractTests(ServicesBase):
    def _active_contract(self, price="3100", end_date=None):
        payload = {
            "title": "اشتراك شهري",
            "billing_mode": "MONTHLY",
            "price": price,
            "start_date": str(self.today.replace(day=1)),
        }
        if end_date is not None:
            payload["end_date"] = str(end_date)
        contract = self.make_contract(**payload)
        self.activate_contract(contract["id"])
        return ServiceContract.objects.get(pk=contract["id"])

    def test_renew_creates_new_contract_at_new_price(self):
        old = self._active_contract(price="3100", end_date=self.today + datetime.timedelta(days=10))
        new_end = self.today + datetime.timedelta(days=400)
        resp = self.client.post(
            f"/api/services/contracts/{old.pk}/renew/",
            {"price": "4000", "end_date": str(new_end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        renewed = ServiceContract.objects.get(pk=resp.data["id"])
        self.assertEqual(renewed.renewed_from_id, old.pk)
        self.assertEqual(renewed.price, Decimal("4000.00"))
        self.assertEqual(renewed.status, ServiceContract.Status.DRAFT)
        # يبدأ بعد نهاية القديم بيوم، والقديم ينتهي قبل بدايته.
        old.refresh_from_db()
        self.assertEqual(renewed.start_date, old.end_date + datetime.timedelta(days=1))
        self.assertEqual(old.status, ServiceContract.Status.COMPLETED)

    def test_double_renewal_is_refused(self):
        old = self._active_contract(end_date=self.today + datetime.timedelta(days=10))
        first = self.client.post(f"/api/services/contracts/{old.pk}/renew/", {"price": "4000"}, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(f"/api/services/contracts/{old.pk}/renew/", {"price": "5000"}, format="json")
        self.assertEqual(second.status_code, 400, second.content)


@override_settings(TEST_TODAY=datetime.date(2026, 12, 19))
class TerminateContractTests(ServicesBase):
    """ساعة مثبتة على 2026-12-19: التست بيقيس «ديسمبر ٣١ يومًا، مستخدم ١٩،
    غير مستخدم ١٢ ⇒ 3100 × 12/31 = 1200». بلا تثبيت، الرقم بيتغيّر كل يوم
    بيمر — نجح يوم ١٩ وفشل يوم ٢٠ (1100). التوقع نفسه ما اتغيّرش."""

    def setUp(self):
        super().setUp()
        # الخدمة تحسب من تاريخ الإنهاء، والتست يمرّره من `self.today`، و`self.today`
        # في القاعدة تاريخ حقيقي. تثبيته هنا يوحّد الاثنين على يوم واحد.
        self.today = datetime.date(2026, 12, 19)

    def _monthly_contract_with_posted_cycle(self):
        contract = self.make_contract(
            title="اشتراك شهري",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["sales_invoice"]
        self.post_sales_invoice(invoice_id)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        return ServiceContract.objects.get(pk=contract["id"]), invoice

    def test_termination_credits_unused_days(self):
        contract, invoice = self._monthly_contract_with_posted_cycle()
        self.assertEqual(invoice.total, Decimal("3100.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("3100.00"))

        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/terminate/",
            {"termination_date": str(self.today), "reason": "إنهاء الخدمة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        contract.refresh_from_db()
        self.assertEqual(contract.status, ServiceContract.Status.TERMINATED)
        self.assertEqual(contract.termination_date, self.today)
        self.assertEqual(contract.end_date, self.today)

        credit = SalesReturn.objects.get(pk=resp.data["credit_note"])
        self.assertEqual(credit.status, SalesReturn.Status.POSTED)
        self.assertEqual(credit.sales_invoice_id, invoice.pk)
        # ديسمبر ٣١ يومًا: مستخدم ١٩، غير مستخدم ١٢ ⇒ 3100 × 12/31 = 1200.
        self.assertEqual(Decimal(resp.data["settlement"]), Decimal("1200.00"))
        self.assertEqual(credit.subtotal, Decimal("1200.00"))
        self.assertEqual(Decimal(resp.data["settlement"]), credit.subtotal)
        # الذمة تنخفض بقيمة الإشعار الدائن.
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("1900.00"))

    def test_termination_requires_posted_cycle_invoice(self):
        contract = self.make_contract(
            title="اشتراك شهري",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        # دورة بلا فاتورة مرحّلة: لا أصل للإشعار الدائن.
        self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/terminate/",
            {"termination_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_one_off_contract_cannot_be_terminated_with_settlement(self):
        contract = self.make_contract(title="مرة واحدة", billing_mode="ONE_OFF", price="1000")
        self.activate_contract(contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/terminate/",
            {"termination_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
