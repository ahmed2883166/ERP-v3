"""أعمار أقساط العربيات بتاريخ — سداد يناير لا يخفض تقرير ٣١ ديسمبر.

كان التقرير يقرأ `paid_principal` الجاري وحالة الجدول الحالية، فسداد
٥ يناير يُنقص رصيد ٣١ ديسمبر، وجدول يُغلق بسداد يناير يختفي من تقرير
ديسمبر جملةً. الآن المسدد يُقرأ من سدادات تاريخها <= تاريخ التقرير،
والجدول المغلق يبقى في التقرير القديم برصيده كما كان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from cartrade.models import VehicleInstallmentPlan
from cartrade.services import create_installment_plan, installment_aging, pay_installment, sell_vehicle
from cartrade.tests_cartrade import CartradeTests

DEC_31 = datetime.date(2026, 12, 31)
JAN_31 = datetime.date(2027, 1, 31)


class InstallmentAgingAsOfTests(TestCase):
    setUp = CartradeTests.setUp
    vehicle = CartradeTests.vehicle

    def _plan(self, chassis, price="12000"):
        """بيع آجل بفاتورة ١٢٬٠٠٠ + ضريبة ١٤٪، جدول قسط واحد بلا فائدة."""
        v = self.vehicle(chassis)
        v = sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal(price),
            sale_date=datetime.date(2026, 12, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        invoice = v.sale_invoice_line.invoice
        invoice.refresh_from_db()
        return create_installment_plan(
            invoice,
            installments_count=1,
            first_due_date=datetime.date(2026, 12, 20),
            user=self.user,
        )

    def test_payment_in_january_does_not_reduce_the_december_report(self):
        plan = self._plan("ASOF-1")
        installment = plan.installments.get()
        due = installment.amount
        self.assertEqual(due, Decimal("13680.00"), "١٢٬٠٠٠ + ضريبة ١٤٪")

        with override_settings(TEST_TODAY=datetime.date(2027, 1, 5)):
            pay_installment(
                installment,
                treasury_account=self.cash,
                payment_date=datetime.date(2027, 1, 5),
                amount=Decimal("2000"),
                user=self.user,
            )

        december = installment_aging(self.company, DEC_31)
        self.assertEqual(december["total"], "13680.00", "سداد ٥ يناير لا يخص ٣١ ديسمبر")
        self.assertEqual(december["rows"][0]["remaining"], "13680.00")

        january = installment_aging(self.company, JAN_31)
        self.assertEqual(january["total"], "11680.00", "بعد السداد: ١٣٬٦٨٠ − ٢٬٠٠٠")

    def test_plan_closed_in_january_still_appears_in_the_december_report(self):
        plan = self._plan("ASOF-2")
        installment = plan.installments.get()

        with override_settings(TEST_TODAY=datetime.date(2027, 1, 5)):
            pay_installment(
                installment,
                treasury_account=self.cash,
                payment_date=datetime.date(2027, 1, 5),
                user=self.user,
            )
        plan.refresh_from_db()
        self.assertEqual(plan.status, VehicleInstallmentPlan.Status.CLOSED)

        december = installment_aging(self.company, DEC_31)
        self.assertEqual(december["total"], "13680.00", "الجدول أُغلق في يناير، وكان قائمًا في ديسمبر")
        self.assertEqual(len(december["rows"]), 1)

        january = installment_aging(self.company, JAN_31)
        self.assertEqual(january["rows"], [], "بعد السداد لا رصيد")

    def test_plan_cancelled_in_january_still_appears_in_the_december_report(self):
        plan = self._plan("ASOF-3")
        VehicleInstallmentPlan.objects.filter(pk=plan.pk).update(
            status=VehicleInstallmentPlan.Status.CANCELLED, cancelled_at=datetime.date(2027, 1, 5)
        )

        december = installment_aging(self.company, DEC_31)
        self.assertEqual(december["total"], "13680.00", "أُلغي في يناير، وكان قائمًا في ٣١ ديسمبر")

        january = installment_aging(self.company, JAN_31)
        self.assertEqual(january["rows"], [], "بعد الإلغاء لا رصيد")

    def test_cancelled_plan_without_a_date_is_out_even_before_it(self):
        plan = self._plan("ASOF-4")
        VehicleInstallmentPlan.objects.filter(pk=plan.pk).update(
            status=VehicleInstallmentPlan.Status.CANCELLED, cancelled_at=None
        )

        december = installment_aging(self.company, DEC_31)
        self.assertEqual(december["rows"], [], "ملغى بلا تاريخ إلغاء: لا دليل على أنه كان قائمًا")
