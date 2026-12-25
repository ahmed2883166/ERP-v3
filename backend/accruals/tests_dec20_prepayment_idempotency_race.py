"""مفتاح عدم تكرار المصروف المقدم (بند ٢٧).

- سباق: طلبان بنفس المفتاح، كلٌّ مرّ من الفحص قبل أن يلتزم الآخر. القيد
  الفريد يمنع الثاني، وكان يُعاد السجل القائم **بلا فحص حمولة** فيمرّ طلب
  ببيانات مختلفة كأنه إعادة إرسال. الآن يُرفض ويسمّي الحقول المختلفة.
- تفريغ ``record_date`` في إعادة الإرسال (الشاشة ترسله "") كان يُرفض كاذبًا
  بأن البيانات مختلفة، مع أن الخدمة تشتق اليوم.
"""

from unittest import mock

from rest_framework.test import APIClient

from accruals.models import Prepayment

from .tests import AccrualsTestBase


class PrepaymentIdempotencyRaceTests(AccrualsTestBase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _payload(self, **overrides):
        payload = {
            "expense_account": self.exp6000.pk,
            "total_amount": "1200",
            "months": 12,
            "start_month": "2026-01-01",
            "description": "تأمين",
            "treasury_account": self.cash.pk,
            "record_date": "2026-01-01",
            "idempotency_key": "key-27",
        }
        payload.update(overrides)
        return payload

    def test_retry_without_record_date_is_not_falsely_rejected(self):
        first = self.client.post("/api/accruals/prepayments/", self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)

        # الشاشة ترسل الحقل فارغًا عند عدم تعبئته ("" لا يُحذف من الحمولة).
        payload = self._payload(record_date="")
        second = self.client.post("/api/accruals/prepayments/", payload, format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json()["id"], first.json()["id"])
        self.assertEqual(Prepayment.objects.filter(idempotency_key="key-27").count(), 1)

    def test_same_key_different_amount_is_rejected(self):
        self.client.post("/api/accruals/prepayments/", self._payload(), format="json")
        response = self.client.post("/api/accruals/prepayments/", self._payload(total_amount="1500"), format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_race_branch_checks_payload(self):
        """السباق: الفحص الأول لم يجد السجل، والقيد الفريد منع الثاني."""
        created = self.client.post("/api/accruals/prepayments/", self._payload(), format="json")
        self.assertEqual(created.status_code, 201, created.content)

        class _Stub:
            """يحاكي سباقًا: أول استعلام لا يرى السجل، والثاني يراه."""

            def __init__(self, real):
                self._real = real
                self.calls = 0

            @property
            def objects(self):
                return self

            def filter(self, *args, **kwargs):
                self.calls += 1
                queryset = self._real.objects.filter(*args, **kwargs)
                return queryset.none() if self.calls == 1 else queryset

        stub = _Stub(Prepayment)
        with (
            mock.patch("accruals.views.Prepayment", stub),
            mock.patch(
                "accruals.views.record_prepayment", side_effect=__import__("django.db").db.IntegrityError("race")
            ),
        ):
            response = self.client.post("/api/accruals/prepayments/", self._payload(total_amount="1500"), format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("المبلغ", response.content.decode())
