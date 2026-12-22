"""توازن العملة الأجنبية المشتقة من الأساسي — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #١١: سطور القيد التي تُرسَل بالأساسي وحده (سطور
تكلفة المبيعات والمخزون في فاتورة أجنبية) يُشتق أجنبيها لكل سطر على حدة
(`debit / rate`). مع عدة سطور يتراكم تقريب القرش، فينحرف مجموع الأجنبي عن
الطرف المقابل بأكثر من هامش 0.02، فيُرفض قيد متوازن بالأساسي برسالة
«القيد غير متوازن بالعملة الأجنبية».

الإصلاح: الفرق يُضاف إلى أكبر سطر على الجانب الناقص (نظير امتصاص الأساسي
المشتق من الأجنبي)، ما دام في حدود قرش لكل سطر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import post_journal
from accounting.tests import make_company
from core.models import Currency


class FxDerivedRoundingTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        # عملة أجنبية فعلية: القيد بعملة الشركة نفسها يُعد أساسيًا ولا يشتق
        # أجنبيًا (is_base)، فلا يظهر فيه التقريب.
        self.foreign = Currency.objects.exclude(pk=self.company.currency_id).first()
        if self.foreign is None:
            self.foreign = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")

    def test_multi_line_entry_with_derived_fx_is_accepted(self):
        # 9 سطور مدين 10.01 وسطر دائن 90.09: متوازن بالأساسي تمامًا، وبسعر 3
        # يشتق أجنبيًا 30.06 مقابل 30.03 — فرق 0.03 يتجاوز هامش 0.02 فيُرفض
        # القيد على الكود القديم رغم توازنه بالأساسي.
        lines = [{"account": "1200", "debit": Decimal("10.01"), "credit": Decimal("0")} for _ in range(9)]
        lines.append({"account": "2000", "debit": Decimal("0"), "credit": Decimal("90.09")})

        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 15),
            description="فاتورة أجنبية بسطور أساسية",
            lines=lines,
            currency=self.foreign,
            exchange_rate=Decimal("3"),
            created_by=self.user,
        )

        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        debit_fc = sum((line.debit_fc for line in entry.lines.all()), Decimal("0"))
        credit_fc = sum((line.credit_fc for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit_fc, credit_fc)
