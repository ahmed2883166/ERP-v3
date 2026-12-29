"""دورة حياة الاعتماد المستندي: متى يبقى OPEN ومتى يُقفل.

السؤال المحاسبي (٢٧ ديسمبر): اعتماد بياخد حالة SETTLED عند سداد ذمة الشحنة
كاملة — هل يفضل OPEN بعد تصفية جزئية (صح: التسهيل ما زال مستخدمًا)، وهل
يُقفل لو الذمة اتقفلت من مسار تاني، وهل يُقبل سداد بعد انتهاء أجله؟
"""

import datetime
from decimal import Decimal

from foreigntrade.models import LetterOfCredit
from foreigntrade.services import open_letter_of_credit, settle_foreign_supplier, settle_letter_of_credit
from foreigntrade.tests_dec22_ft35_36_40 import TODAY, LetterOfCreditTests


class LetterOfCreditLifecycleTests(LetterOfCreditTests):
    def _open(self, expiry=None):
        if expiry is not None:
            self.lc.open_date = expiry - datetime.timedelta(days=10)
            self.lc.expiry_date = expiry
            self.lc.save(update_fields=["open_date", "expiry_date"])
        open_letter_of_credit(
            self.lc.pk,
            company=self.company,
            treasury_account=self.bank,
            margin_amount=Decimal("10000"),
            actor=self.admin,
        )
        self.lc.refresh_from_db()
        return self.lc

    def test_partial_settlement_keeps_the_credit_open(self):
        self._open()
        settle_letter_of_credit(
            self.lc.pk,
            company=self.company,
            amount_fc=Decimal("500"),
            rate=Decimal("50"),
            settlement_date=TODAY,
            actor=self.admin,
        )

        self.lc.refresh_from_db()
        # التسهيل ما زال مستخدمًا بجزء من قيمته: يبقى مفتوحًا.
        self.assertEqual(self.lc.status, LetterOfCredit.Status.OPEN)

    def test_debt_cleared_outside_the_credit_closes_it(self):
        self._open()
        # سداد المورّد مباشرة (لا عبر الاعتماد) يقفل ذمة الشحنة بالكامل.
        settle_foreign_supplier(
            self.import_shipment.pk,
            company=self.company,
            amount_fc=Decimal("1000"),
            rate=Decimal("50"),
            payment_date=TODAY,
            treasury_account=self.bank,
            actor=self.admin,
        )

        self.lc.refresh_from_db()
        self.assertEqual(self.lc.status, LetterOfCredit.Status.SETTLED)
        self.assertIsNotNone(self.lc.settled_at)

    def test_settlement_after_the_credit_expiry_is_refused(self):
        self._open(expiry=TODAY - datetime.timedelta(days=1))

        with self.assertRaisesMessage(ValueError, "انتهاء"):
            settle_letter_of_credit(
                self.lc.pk,
                company=self.company,
                amount_fc=Decimal("1000"),
                rate=Decimal("50"),
                settlement_date=TODAY,
                actor=self.admin,
            )
