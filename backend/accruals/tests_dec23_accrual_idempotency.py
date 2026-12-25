"""مفتاح عدم التكرار في مسار الاستحقاق (بند ٢٧ — الفراغ الباقي بعد المقدم).

العيب: تسجيل الاستحقاق ودفعه بلا مفتاح — ضغطتان على الزر أو إعادة إرسال
بعد انقطاع تُنشئان استحقاقين وقيدين (مصروفًا والتزامًا مضاعفين)، ودفعتين
تخرجان من الخزينة. المقدم والإيصال والسلفة كان لهم المفتاح، والاستحقاق
لا. الآن: حقل مفتاح + بصمة حمولة + قيد فريد (company, key) + replay في
الـviewset، ونفس المفتاح ببيانات مختلفة يُرفض 409 لا يُعاد بصمت.
"""

from unittest import mock

from django.db import IntegrityError

from accounting.models import JournalEntry

from accruals.models import Accrual, AccrualPayment

from .tests import AccrualsTestBase


class AccrualIdempotencyTests(AccrualsTestBase):
    URL = "/api/accruals/accruals/"

    def _payload(self, **overrides):
        payload = {
            "expense_account": self.exp6000.pk,
            "amount": "1200",
            "description": "إيجار يناير",
            "due_date": "2025-01-31",
            "record_date": "2025-01-10",
            "idempotency_key": "acc-27",
        }
        payload.update(overrides)
        return payload

    # ------------------------------------------------------------ التسجيل
    def test_double_submit_returns_the_same_accrual(self):
        first = self.client.post(self.URL, self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(self.URL, self._payload(), format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json()["id"], first.json()["id"])
        self.assertEqual(Accrual.objects.filter(idempotency_key="acc-27").count(), 1)
        # قيد واحد لا قيدان: الضغطة الثانية لم تُضاعف المصروف والالتزام.
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="accrual").count(),
            1,
        )

    def test_same_key_with_different_amount_conflicts(self):
        self.client.post(self.URL, self._payload(), format="json")
        response = self.client.post(self.URL, self._payload(amount="1500"), format="json")
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(Accrual.objects.filter(idempotency_key="acc-27").count(), 1)

    def test_without_key_each_submit_creates_its_own_accrual(self):
        payload = self._payload()
        payload.pop("idempotency_key")
        first = self.client.post(self.URL, payload, format="json")
        second = self.client.post(self.URL, payload, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(Accrual.objects.count(), 2)

    def test_retry_with_blank_record_date_is_not_falsely_rejected(self):
        first = self.client.post(self.URL, self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        # الشاشة ترسل "" للحقل غير المعبأ في إعادة الإرسال.
        retry = self.client.post(self.URL, self._payload(record_date=""), format="json")
        self.assertEqual(retry.status_code, 200, retry.content)
        self.assertEqual(retry.json()["id"], first.json()["id"])
        self.assertEqual(Accrual.objects.filter(idempotency_key="acc-27").count(), 1)

    def test_race_replays_when_payload_matches(self):
        """سباق: الفحص الأول لم يرَ السجل والقيد الفريد منع الثاني."""
        created = self.client.post(self.URL, self._payload(), format="json")
        self.assertEqual(created.status_code, 201, created.content)
        stub = _Stub(Accrual)
        with (
            mock.patch("accruals.views.Accrual", stub),
            mock.patch("accruals.views.record_accrual", side_effect=IntegrityError("race")),
        ):
            response = self.client.post(self.URL, self._payload(), format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], created.json()["id"])

    def test_race_conflicts_when_payload_differs(self):
        created = self.client.post(self.URL, self._payload(), format="json")
        self.assertEqual(created.status_code, 201, created.content)
        stub = _Stub(Accrual)
        with (
            mock.patch("accruals.views.Accrual", stub),
            mock.patch("accruals.views.record_accrual", side_effect=IntegrityError("race")),
        ):
            response = self.client.post(self.URL, self._payload(amount="1500"), format="json")
        self.assertEqual(response.status_code, 409, response.content)

    # -------------------------------------------------------------- الدفع
    def test_pay_double_submit_returns_the_same_payment(self):
        accrual = self.client.post(self.URL, self._payload(), format="json").json()
        url = f"{self.URL}{accrual['id']}/pay/"
        payload = {
            "treasury_account": self.cash.pk,
            "amount": "300",
            "payment_date": "2025-01-20",
            "idempotency_key": "pay-27",
        }
        first = self.client.post(url, payload, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(url, payload, format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json()["id"], first.json()["id"])
        self.assertEqual(AccrualPayment.objects.filter(idempotency_key="pay-27").count(), 1)
        # خزينة واحدة خرجت مرة واحدة، والاستحقاق خُفّض مرة واحدة.
        row = Accrual.objects.get(pk=accrual["id"])
        self.assertEqual(row.paid_amount, 300)

    def test_pay_same_key_with_different_amount_conflicts(self):
        accrual = self.client.post(self.URL, self._payload(), format="json").json()
        url = f"{self.URL}{accrual['id']}/pay/"
        payload = {
            "treasury_account": self.cash.pk,
            "amount": "300",
            "payment_date": "2025-01-20",
            "idempotency_key": "pay-27",
        }
        self.client.post(url, payload, format="json")
        response = self.client.post(url, {**payload, "amount": "400"}, format="json")
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(AccrualPayment.objects.filter(idempotency_key="pay-27").count(), 1)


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
