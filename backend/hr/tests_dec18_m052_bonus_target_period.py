"""M-052: مكافأة بلا فترة مستهدفة كانت تُسحب في أي دورة تُعاد حساباتها.

قبل: اختيار المكافأة كان «معتمدة وغير مُدرجة» فقط، فمكافأة معتمدة في
أبريل تُسحب في أول دورة تُحتسب — ولو كانت دورة مارس التي أُعيد احتسابها
بعد الاعتماد. الآن لدورة المكافأة فترة مستهدفة، ولا تُصرف إلا في دورة
تتقاطع معها.

اختيار التصميم: **فترة مستهدفة صريحة** بدل استبعاد غير المعيّن من إعادة
الاحتساب، لأن الاستبعاد يترك المكافأة بلا صرف أبدًا لو نُسيت الفترة،
ولأن المستخدم يرى الشهر الذي تُصرف فيه بدل أن يخمّنه النظام.
"""

import datetime
from decimal import Decimal

from hr.models import BonusLine, BonusRun, PayrollComponent, PayrollCycle
from hr.services import BonusRun as _BonusRun  # noqa: F401  (توثيق أن الخدمة تقرأ نفس الموديل)
from hr.tests import HrTestBase

APRIL_2027 = (datetime.date(2027, 4, 1), datetime.date(2027, 4, 30))
MARCH_2027 = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))
MAY_2027 = (datetime.date(2027, 5, 1), datetime.date(2027, 5, 31))


class BonusTargetPeriodTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-M052", basic="10000", hire="2026-01-01")
        self.component = PayrollComponent.objects.filter(company=self.company, code="BONUS").first()
        if self.component is None:
            self.component = PayrollComponent.objects.create(
                company=self.company,
                code="BONUS",
                name_ar="مكافأة",
                kind=PayrollComponent.Kind.EARNING,
                method=PayrollComponent.Method.FIXED,
                affects_taxable_base=True,
            )

    def _approved_bonus(self, start, end, amount="5000"):
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة الفترة",
            component=self.component,
            status=BonusRun.Status.APPROVED,
            value=Decimal(amount),
            target_period_start=start,
            target_period_end=end,
        )
        BonusLine.objects.create(run=run, employee=self.employee, amount=Decimal(amount))
        return run

    def _bonus_line_amounts(self, cycle_id):
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        result = cycle.results.get(employee=self.employee)
        return [line.amount for line in result.lines.filter(code_snapshot=self.component.code)]

    def test_a_bonus_is_paid_in_its_target_period(self):
        self._approved_bonus(*APRIL_2027)
        cycle_id = self._cycle(period=APRIL_2027, payment="2027-05-05")
        self._run_cycle_to(cycle_id, "calculated")
        self.assertEqual(self._bonus_line_amounts(cycle_id), [Decimal("5000.0000")])

    def test_a_bonus_is_not_pulled_into_another_month(self):
        self._approved_bonus(*APRIL_2027)
        cycle_id = self._cycle(period=MAY_2027, payment="2027-06-05")
        self._run_cycle_to(cycle_id, "calculated")
        self.assertEqual(self._bonus_line_amounts(cycle_id), [])

    def test_recalculating_an_earlier_cycle_does_not_swallow_the_bonus(self):
        """العيب الأصلي: دورة مارس أُعيد احتسابها بعد اعتماد مكافأة أبريل."""
        self._approved_bonus(*APRIL_2027)
        march = self._cycle(period=MARCH_2027, payment="2027-04-05")
        self._run_cycle_to(march, "calculated")
        self.assertEqual(self._bonus_line_amounts(march), [])
        # والسطر لسه متاح لدورته الحقيقية.
        april = self._cycle(period=APRIL_2027, payment="2027-05-05")
        self._run_cycle_to(april, "calculated")
        self.assertEqual(self._bonus_line_amounts(april), [Decimal("5000.0000")])

    def test_a_run_needs_both_ends_of_its_target_period(self):
        from django.core.exceptions import ValidationError

        run = BonusRun(
            company=self.company,
            title="بلا نهاية",
            component=self.component,
            status=BonusRun.Status.APPROVED,
            value=Decimal("100"),
            target_period_start=datetime.date(2027, 4, 1),
        )
        with self.assertRaises(ValidationError):
            run.clean()

    def test_the_backfill_gives_every_existing_run_its_month(self):
        import importlib

        from django.apps import apps as django_apps

        migration = importlib.import_module("hr.migrations.0030_bonus_run_target_period")
        run = BonusRun.objects.create(
            company=self.company,
            title="قديمة",
            component=self.component,
            status=BonusRun.Status.APPROVED,
            value=Decimal("100"),
        )
        BonusRun.objects.filter(pk=run.pk).update(target_period_start=None, target_period_end=None)
        migration.backfill_target_period(django_apps, None)
        run.refresh_from_db()
        self.assertEqual(run.target_period_start, run.created_at.date().replace(day=1))
        self.assertIsNotNone(run.target_period_end)
        self.assertGreaterEqual(run.target_period_end, run.target_period_start)

    def test_a_period_spanning_two_cycles_is_paid_in_the_one_that_contains_its_start(self):
        """فترة 15 مارس–15 أبريل: تُصرف في دورة مارس فقط، لا في أبريل ولا مرتين."""
        self._approved_bonus(datetime.date(2027, 3, 15), datetime.date(2027, 4, 15))
        april = self._cycle(period=APRIL_2027, payment="2027-05-05")
        self._run_cycle_to(april, "calculated")
        self.assertEqual(self._bonus_line_amounts(april), [])
        march = self._cycle(period=MARCH_2027, payment="2027-04-05")
        self._run_cycle_to(march, "calculated")
        self.assertEqual(self._bonus_line_amounts(march), [Decimal("5000.0000")])

    def test_the_database_refuses_an_incomplete_target_period(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BonusRun.objects.create(
                    company=self.company,
                    title="طرف واحد",
                    component=self.component,
                    status=BonusRun.Status.APPROVED,
                    value=Decimal("100"),
                    target_period_start=datetime.date(2027, 4, 1),
                )

    def test_the_database_refuses_an_end_before_the_start(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BonusRun.objects.create(
                    company=self.company,
                    title="مقلوبة",
                    component=self.component,
                    status=BonusRun.Status.APPROVED,
                    value=Decimal("100"),
                    target_period_start=datetime.date(2027, 4, 30),
                    target_period_end=datetime.date(2027, 4, 1),
                )

    def test_a_backfilled_run_that_was_already_paid_is_not_pulled_again(self):
        run = self._approved_bonus(*APRIL_2027)
        april = self._cycle(period=APRIL_2027, payment="2027-05-05")
        self._run_cycle_to(april, "calculated")
        self.assertEqual(self._bonus_line_amounts(april), [Decimal("5000.0000")])
        # بعد الباكفيل (فترة كاملة) وإعادة الاحتساب: ما تتسحبش تاني.
        run.refresh_from_db()
        self.assertIsNotNone(run.target_period_start)
        self._run_cycle_to(april, "calculated")
        self.assertEqual(self._bonus_line_amounts(april), [Decimal("5000.0000")])
