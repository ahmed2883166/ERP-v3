"""مراجعة 16/12 — البند 12: تحصيل شيك وارد قبل استحقاقه يمر بتأكيد.

الشيك ورقة دفع تحت الطلب فالتحصيل المبكر جائز (قرار 14/12 باقٍ)، لكنه
لا يمر بصمت: تحذير 409 ثم تأكيد صريح مع سبب اختياري في سجل التدقيق.
الشيك الصادر قبل استحقاقه يبقى ممنوعًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from audit.models import AuditLog
from cheques import tests_fixes_dec11
from cheques.models import Cheque
from cheques.services import create_cheque
from treasury.models import TreasuryAccount

BASE = "/api/cheques/cheques/"


class IncomingChequeEarlyClearTests(TestCase):
    def setUp(self):
        tests_fixes_dec11.ChequeFixTests.setUp(self)

    _bank = tests_fixes_dec11.ChequeFixTests._bank

    def _received(self, number):
        # إصدار 1 يناير، استحقاق 1 يونيو 2026 (سيناريو التقرير).
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=datetime.date(2026, 1, 1),
            due_date=datetime.date(2026, 6, 1),
            customer=self.customer,
            treasury_account=self.bank1,
            branch=self.branch1,
            created_by=self.admin,
        )

    def test_api_early_collection_warns_then_passes_after_confirmation(self):
        cheque = self._received("EARLY-1")
        before = TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance
        url = f"{BASE}{cheque.pk}/clear/"
        res = self.client.post(url, {"clear_date": "2026-01-15"}, format="json")
        self.assertEqual(res.status_code, 409, res.content)
        self.assertEqual(res.json()["code"], "early_cheque_collection_confirmation_required")
        self.assertIn("01/06/2026", res.json()["detail"])
        self.assertIn("تأكيد", res.json()["detail"])
        cheque.refresh_from_db()
        self.assertNotEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance, before)

        res = self.client.post(
            url,
            {"clear_date": "2026-01-15", "confirm_early_collection": True, "early_collection_reason": "حاجة السيولة"},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance, before + Decimal("1000"))
        log = AuditLog.objects.filter(resource_type="cheque", object_id=cheque.pk, action="post").latest("pk")
        self.assertTrue(log.details["early_collection"])
        self.assertEqual(log.details["reason"], "حاجة السيولة")

    def test_on_or_after_due_date_needs_no_confirmation(self):
        cheque = self._received("EARLY-2")
        res = self.client.post(f"{BASE}{cheque.pk}/clear/", {"clear_date": "2026-06-01"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)

    def test_issued_cheque_before_due_date_still_refused(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="OUT-1",
            bank_name="بنك مصر",
            amount=Decimal("500"),
            issue_date=datetime.date(2026, 1, 1),
            due_date=datetime.date(2026, 6, 1),
            supplier=self.supplier,
            treasury_account=self.bank1,
            branch=self.branch1,
            created_by=self.admin,
        )
        res = self.client.post(
            f"{BASE}{cheque.pk}/clear/",
            {"clear_date": "2026-01-15", "confirm_early_collection": True},
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)

    def test_text_false_never_confirms_early_collection(self):
        """النص "false" ليس تأكيدًا — bool("false") كانت تفتح التحصيل المبكر."""
        for index, raw in enumerate(("false", " FALSE ", "0", "no")):
            # رقم الشيك فريد لكل دورة: "false" و" FALSE " بيدّوا نفس الاسم بعد
            # الـstrip، ورقم الشيك المكرر لنفس البنك مرفوض في الخدمة.
            cheque = self._received(f"EARLY-TXT-{index}")
            res = self.client.post(
                f"{BASE}{cheque.pk}/clear/",
                {"clear_date": "2026-01-15", "confirm_early_collection": raw},
                format="json",
            )
            self.assertEqual(res.status_code, 409, (raw, res.content))
            cheque.refresh_from_db()
            self.assertNotEqual(cheque.status, Cheque.Status.CLEARED, raw)

    def test_text_true_confirms_early_collection(self):
        cheque = self._received("EARLY-TXT-TRUE")
        res = self.client.post(
            f"{BASE}{cheque.pk}/clear/",
            {"clear_date": "2026-01-15", "confirm_early_collection": "true"},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
