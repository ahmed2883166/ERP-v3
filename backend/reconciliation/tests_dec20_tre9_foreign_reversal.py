"""TRE-9: عكس مستند أجنبي لا يمحو أثره من مطابقة سنة سابقة.

`_fx_docs` كان يقرأ المستندات المرحّلة غير المعكوسة فقط. فمستند يناير
المعكوس في ديسمبر يختفي من مطابقة يناير عند إعادة حسابها، فيتغيّر رصيد
سنة سابقة بأثر رجعي بمجرد عكس مستند لاحق.

الإصلاح: تقييم الفعالية بتاريخ الفترة نفسها بدالة الخزينة الموجودة
(`_fx_document_active_as_of`) — المستند المعكوس بعد تاريخ الفترة كان
فعّالًا فيها، والمعكوس قبلها أو فيها ليس فعّالًا.
"""

import datetime
from decimal import Decimal

from treasury.services import reverse_treasury_fx

from .services import book_balance
from .tests_fixes_dec14_foreign_currency import ForeignCurrencyReconciliationTests


class ForeignReversalHistoricalTests(ForeignCurrencyReconciliationTests):
    def test_reversal_after_period_keeps_prior_period_balance(self):
        account = self._account(currency=self.usd)
        doc = self._usd_receipt(account, amount_fc="1000", rate="50")
        january = datetime.date(2026, 1, 31)
        self.assertEqual(book_balance(self.company, account, january), Decimal("1000.00"))

        reverse_treasury_fx(doc, created_by=self.user)

        # مطابقة يناير كما كانت: العكس وقع في ديسمبر فلا يغيّر ماضي يناير.
        self.assertEqual(book_balance(self.company, account, january), Decimal("1000.00"))
        # وحتى اليوم: المستند وعكسه يتقاصّان.
        self.assertEqual(book_balance(self.company, account, datetime.date.today()), Decimal("0.00"))
