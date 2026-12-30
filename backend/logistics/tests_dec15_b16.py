"""دفعة 16 — اتفاقيات احتجاز أصحاب العربيات بفترة سريان.

اتفاقان نشطان لفترتين متداخلتين لنفس صاحب العربية ممنوعان: البوليصة
الواحدة تقع في اتفاقين فلا يُعرف أي نسبة احتجاز تُخصم. والاتفاق التاريخي
يبقى: احتجاز البوليصة يُقرأ من الاتفاق الساري في تاريخ البوليصة نفسه.
"""

import datetime
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from logistics.models import OwnerAgreement
from logistics.serializers import OwnerAgreementSerializer
from logistics.services import assert_no_overlapping_owner_agreement, effective_owner_agreement
from modules.services import activate_activity
from modules.tests import make_company
from partners.models import Supplier
from permissions.services import seed_default_roles


class OwnerAgreementPeriodTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        # نشاط النقل يُفعّل موديول اللوجستيات، وبذره للصلاحيات يمنح دور
        # المدير صلاحية الشاشة (وإلا رُفض الطلب 403 قبل أي تحقق).
        activate_activity(cls.company, "logistics")
        seed_default_roles(cls.company)
        cls.owner = Supplier.objects.create(company=cls.company, name="صاحب عربية اختبار")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.owner.refresh_from_db()

    def _create(self, start, end, rate="5"):
        return self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": rate,
                "valid_from": str(start) if start else None,
                "valid_to": str(end) if end else None,
            },
            format="json",
        )

    def test_overlapping_active_agreement_rejected(self):
        first = self._create(datetime.date(2026, 1, 1), datetime.date(2026, 6, 30))
        self.assertEqual(first.status_code, 201, first.content)
        overlapping = self._create(datetime.date(2026, 6, 1), datetime.date(2026, 12, 31))
        self.assertEqual(overlapping.status_code, 400, overlapping.content)
        self.assertEqual(OwnerAgreement.objects.filter(owner=self.owner).count(), 1)

    def test_sequential_agreements_allowed_and_effective_by_date(self):
        first = self._create(datetime.date(2026, 1, 1), datetime.date(2026, 6, 30), rate="5")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._create(datetime.date(2026, 7, 1), datetime.date(2026, 12, 31), rate="7")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(OwnerAgreement.objects.filter(owner=self.owner).count(), 2)
        march = effective_owner_agreement(self.company, self.owner, datetime.date(2026, 3, 15))
        august = effective_owner_agreement(self.company, self.owner, datetime.date(2026, 8, 15))
        self.assertEqual(march.withholding_rate, 5)
        self.assertEqual(august.withholding_rate, 7)

    def test_end_before_start_rejected(self):
        resp = self._create(datetime.date(2026, 5, 1), datetime.date(2026, 4, 1))
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_service_guard_refuses_overlap_directly(self):
        OwnerAgreement.objects.create(
            company=self.company,
            owner=self.owner,
            valid_from=datetime.date(2026, 1, 1),
            valid_to=datetime.date(2026, 6, 30),
            is_active=True,
        )
        with self.assertRaisesMessage(ValueError, "متداخلة"):
            assert_no_overlapping_owner_agreement(
                self.company,
                self.owner,
                valid_from=datetime.date(2026, 6, 15),
                valid_to=None,
            )


class OwnerAgreementConcurrencyTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    def setUp(self):
        self.company, self.user = make_company()
        activate_activity(self.company, "logistics")
        seed_default_roles(self.company)
        self.owner = Supplier.objects.create(company=self.company, name="Concurrency test")

    def _race(self, method, submit):
        both_validated = Barrier(2)
        save = getattr(OwnerAgreementSerializer, method)

        def wait_then_save(serializer, *args, **kwargs):
            both_validated.wait(timeout=15)
            return save(serializer, *args, **kwargs)

        def request(index):
            close_old_connections()
            try:
                client = APIClient()
                user = type(self.user).objects.get(pk=self.user.pk)
                client.force_authenticate(user=user)
                return submit(client, index)
            finally:
                connections.close_all()

        with patch.object(OwnerAgreementSerializer, method, wait_then_save), ThreadPoolExecutor(2) as pool:
            first, second = (pool.submit(request, index) for index in range(2))
            return [first.result(timeout=25), second.result(timeout=25)]

    def test_concurrent_creates_leave_one_overlapping_agreement(self):
        def submit(client, index):
            return client.post(
                "/api/logistics/owner-agreements/",
                {"owner": self.owner.pk, "valid_from": f"2026-06-0{index + 1}"},
                format="json",
            )

        responses = self._race("create", submit)
        self.assertEqual(sorted(response.status_code for response in responses), [201, 400])
        rejected = next(response for response in responses if response.status_code == 400)
        self.assertIn("متداخلة", str(rejected.data["owner"]))
        self.assertEqual(OwnerAgreement.objects.filter(owner=self.owner, is_active=True).count(), 1)

    def test_concurrent_activations_leave_one_overlapping_agreement(self):
        agreements = [
            OwnerAgreement.objects.create(company=self.company, owner=self.owner, is_active=False) for _ in range(2)
        ]

        def submit(client, index):
            return client.patch(
                f"/api/logistics/owner-agreements/{agreements[index].pk}/", {"is_active": True}, format="json"
            )

        responses = self._race("update", submit)
        self.assertEqual(sorted(response.status_code for response in responses), [200, 400])
        rejected = next(response for response in responses if response.status_code == 400)
        self.assertIn("متداخلة", str(rejected.data["owner"]))
        self.assertEqual(OwnerAgreement.objects.filter(owner=self.owner, is_active=True).count(), 1)
