"""بند ١٨ (تقرير ٦ سنوات): «غير مصنف» في قائمة التدفقات غير المباشرة.

سببان مؤكدان:
١) حركة **الأرصدة الافتتاحية** داخل الفترة (2320 احتجاز تأمين، 1230 غير
   مفوتر) كانت تُحسب تغيرًا في رأس المال العامل، فتظهر تدفقًا تشغيليًا
   وهميًا والرصيد الافتتاحي ليس تدفقًا أصلًا (الطبية 2020: 13,080).
٢) مجموعة «فروق إعادة تقييم العملة» كانت تضم الفرق **المحقق** (من سداد
   فعلي بعملة أجنبية) مع غير المحقق، فيُخصم المحقق من الربح مرتين: مرة
   كتسوية غير نقدية ومرة عبر تغير رأس المال العامل الذي التقط النقد فعلًا.

الاختبار يفشل قبل الإصلاح (غير مصنف ≠ صفر) وينجح بعده.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, seed_default_chart
from core.models import Period
from reports.services import cash_flow_indirect
from retail.tests import make_company

ZERO = Decimal("0")


def D(value):
    return Decimal(value)


class IndirectOpeningAndFxTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date

    def _journal(self, entry_date, lines, source_id, source_type="manual"):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=entry_date,
            description=source_id,
            lines=lines,
            source_type=source_type,
            source_id=source_id,
        )

    def _transport_like_year(self):
        """سنة نقلية: افتتاحي غير نقدي + تحصيل بفرق محقق + إعادة تقييم غير محققة."""
        # افتتاحي: بنك 100,000 + احتجاز تأمين 20,000 + غير مفوتر 10,000 مقابل رأس المال.
        self._journal(
            self.date_from,
            [
                {"account": "1010", "debit": D("100000"), "credit": ZERO},
                {"account": "2320", "debit": D("20000"), "credit": ZERO},
                {"account": "1230", "debit": D("10000"), "credit": ZERO},
                {"account": "3200", "debit": ZERO, "credit": D("130000")},
            ],
            "OPEN",
            source_type="opening_entry",
        )
        # فاتورة 30,000 ثم تحصيل 31,000: فرق عملة محقق 1,000 دخل النقد فعلًا.
        self._journal(
            self.date_from,
            [
                {"account": "1100", "debit": D("30000"), "credit": ZERO},
                {"account": "4000", "debit": ZERO, "credit": D("30000")},
            ],
            "INV1",
            source_type="sales_invoice",
        )
        self._journal(
            self.date_from,
            [
                {"account": "1010", "debit": D("31000"), "credit": ZERO},
                {"account": "1100", "debit": ZERO, "credit": D("30000")},
                {"account": "4710", "debit": ZERO, "credit": D("1000")},
            ],
            "RCPT1",
            source_type="customer_receipt",
        )
        # فاتورة مفتوحة 20,000 ثم إعادة تقييم +1,000 (غير محققة، بلا نقد).
        self._journal(
            self.date_from,
            [
                {"account": "1100", "debit": D("20000"), "credit": ZERO},
                {"account": "4000", "debit": ZERO, "credit": D("20000")},
            ],
            "INV2",
            source_type="sales_invoice",
        )
        self._journal(
            self.date_from,
            [
                {"account": "1100", "debit": D("1000"), "credit": ZERO},
                {"account": "4710", "debit": ZERO, "credit": D("1000")},
            ],
            "FX",
            source_type="fx_revaluation",
        )

    def _flow(self):
        return cash_flow_indirect(self.company, self.date_from, self.date_to)

    def test_transport_like_year_reconciles(self):
        self._transport_like_year()
        report = self._flow()
        self.assertEqual(report["unclassified"], "0.00", report)
        self.assertTrue(report["reconciles"])
        self.assertEqual(report["net_cash_flow"], report["direct_net_cash_flow"])

    def test_opening_balances_are_not_an_operating_flow(self):
        """الافتتاحي على 2320/1230 لا يدخل تغير رأس المال العامل."""
        self._transport_like_year()
        report = self._flow()
        accruals = next(row for row in report["working_capital"] if row["key"] == "accruals")
        receivables = next(row for row in report["working_capital"] if row["key"] == "receivables")
        self.assertEqual(accruals["change"], "0.00", "احتجاز التأمين افتتاحي لا حركة")
        self.assertEqual(
            receivables["change"],
            "-20000.00",
            "ذمم الفترة: 20,000 فاتورة مفتوحة، و1,000 إعادة تقييم مستبعدة (تغيير قياس لا حركة)",
        )

    def test_fx_adjustment_counts_only_unrealized(self):
        """الفرق المحقق ليس تسوية غير نقدية؛ التسوية = غير المحقق فقط."""
        self._transport_like_year()
        report = self._flow()
        fx = next(row for row in report["adjustments"] if row["key"] == "fx_differences")
        self.assertEqual(fx["amount"], "-1000.00", "الربح غير المحقق وحده يُخصم من الربح")
