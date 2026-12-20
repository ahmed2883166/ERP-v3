"""SVC-13 (منخفض): تجميد تعديل العقد بعد أول دورة فوترة.

قبل الإصلاح: العملة وتاريخ البدء يبقيان قابلين للتعديل بعد توليد دورة،
فتُبنى الدورات التالية على أساس آخر، والعقد «المنتهي بتسوية» لم يكن
محميًا كالمكتمل والملغي.
"""

import datetime
from decimal import Decimal

from core.models import Currency
from services.models import ServiceContract

from .tests import ServicesBase


class ContractFreezeAfterFirstCycleTests(ServicesBase):
    def _monthly_contract_with_cycle(self):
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
        return ServiceContract.objects.get(pk=contract["id"])

    def test_start_date_is_frozen_after_first_cycle(self):
        contract = self._monthly_contract_with_cycle()
        new_start = self.today.replace(day=1) - datetime.timedelta(days=40)
        resp = self.client.patch(
            f"/api/services/contracts/{contract.pk}/", {"start_date": str(new_start)}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تاريخ البدء", str(resp.data))
        contract.refresh_from_db()
        self.assertNotEqual(contract.start_date, new_start)

    def test_currency_is_frozen_after_first_cycle(self):
        contract = self._monthly_contract_with_cycle()
        other = Currency.objects.exclude(pk=contract.currency_id).first()
        if other is None:
            self.skipTest("لا توجد عملة ثانية في القاعدة")
        resp = self.client.patch(f"/api/services/contracts/{contract.pk}/", {"currency": other.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("العملة", str(resp.data))

    def test_sending_the_same_start_date_is_still_allowed(self):
        """إرسال نفس القيمة (حفظ شاشة كامل) لا يُرفض — الحارس على التغيير."""
        contract = self._monthly_contract_with_cycle()
        resp = self.client.patch(
            f"/api/services/contracts/{contract.pk}/",
            {"start_date": str(contract.start_date), "notes": "ملاحظة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_terminated_contract_values_are_protected(self):
        contract = self._monthly_contract_with_cycle()
        contract.status = ServiceContract.Status.TERMINATED
        contract.save(update_fields=["status"])
        resp = self.client.patch(f"/api/services/contracts/{contract.pk}/", {"price": "9000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        contract.refresh_from_db()
        self.assertEqual(contract.price, Decimal("3100.00"))
