"""كشف البند المنفصل: استحقاق عند الاعتماد، وسداد عند الصرف.

أحمد (٢٧ ديسمبر ٢٠٢٦): «المكافآت بره قيد المرتب يبقى قيد لوحده: استحقاق
تم دفع». الكشف المنفصل كان يُصرف مباشرة، والمصروف يتسجل عند الدفع وحده —
بلا استحقاق ولا التزام وسيط. هنا:

- الاعتماد يُرحّل قيدًا واحدًا: مدين مصروف البند بالإجمالي / دائن التزام
  البند بالصافي / دائن ضريبة كسب العمل بالضريبة (حسابات بالربط).
- الصرف يقفل **الالتزام** لا المصروف، والضريبة لا تُقيَّد مرتين.
- فرق الضريبة بين الاعتماد والصرف يُسوّى بقيد فرق على الالتزام والضريبة.
- العكس: عكس الصرف يرجّع «معتمد» والالتزام قائم، وإلغاء الاعتماد يعكس
  قيد الاستحقاق ويعود «مُطبَّق».
- الاعتماد لا يتكرر، والحساب الناقص يُرفض برسالة تسمّى الحقل.
- البند المنفصل لا يدخل دورة مرتبات ولا يُسند لموظف.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from hr.models import ComponentApplication, EmployeeComponent, PayrollComponent, PayrollResult
from hr.services import (
    apply_component_application,
    approve_component_application,
    calculate_payroll_cycle,
    cancel_component_application_approval,
    cancel_component_application_payment,
    pay_component_application,
)
from hr.tests import make_company, make_user

PERIOD = (2026, 12)
PAID_ON = datetime.date(2026, 12, 20)


def make_separate_component(company, *, code="SEP-ACC", value="1000", accounts=True):
    """بند استحقاق بكشف منفصل، بحسابَي مصروف والتزام مربوطين."""
    expense = get_account(company, "6200")
    payable = get_account(company, "2150")
    return PayrollComponent.objects.create(
        company=company,
        code=code,
        name_ar="مكافأة كشف منفصل",
        kind=PayrollComponent.Kind.EARNING,
        method=PayrollComponent.Method.FIXED,
        default_value=Decimal(value),
        is_active=True,
        expense_account=expense if accounts else None,
        payable_account=payable if accounts else None,
        payout_mode="separate",
    )


class ComponentApplicationAccrualTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.hr = make_user(cls.company, cls.branch, "hr_accrual", "hr", cls.roles)

    def setUp(self):
        from hr.services import assign_default_components
        from treasury.models import TreasuryAccount

        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        from hr.models import Employee

        self.employee = Employee.objects.create(
            company=self.company,
            code="ACC-1",
            full_name_ar="موظف استحقاق",
            branch=self.branch,
            hire_date=datetime.date(2025, 1, 1),
            basic_salary=Decimal("20000"),
            currency=self.company.currency,
        )
        assign_default_components(self.employee)
        self.component = make_separate_component(self.company)
        # وعاء ضريبة الكشف يُقرأ من دورة الشهر نفسها، فلا تطبيق بلا دورة
        # محسوبة (services.py:_sheet_tax_base).
        self.cycle = self._cycle()
        calculate_payroll_cycle(self.cycle.pk, actor=self.hr)

    def _application(self, component=None):
        """تطبيق على موظف واحد — بلا دورة مرتبات للشهر، فوعاء الضريبة صفر."""
        return apply_component_application(
            self.company,
            component=component or self.component,
            year=PERIOD[0],
            month=PERIOD[1],
            scope=ComponentApplication.Scope.LIST,
            listed=[self.employee],
            actor=self.hr,
        )

    def _lines(self, journal):
        return list(journal.lines.select_related("account"))

    def test_approval_posts_one_accrual_entry_with_the_right_sides(self):
        application = self._application()

        approved = approve_component_application(application.pk, actor=self.hr)
        approved.refresh_from_db()

        self.assertEqual(approved.status, "approved")
        self.assertIsNotNone(approved.accrual_journal_id)
        entry = approved.accrual_journal
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(entry.source_type, "component_application")
        self.assertEqual(entry.source_id, str(application.pk))
        lines = {(line.account.code, line.debit, line.credit) for line in self._lines(entry)}
        total = Decimal(application.total_amount).quantize(Decimal("0.01"))
        tax = Decimal(application.tax_amount).quantize(Decimal("0.01"))
        net = total - tax
        self.assertIn(("6200", total, Decimal("0.00")), lines)
        self.assertIn(("2150", Decimal("0.00"), net), lines)
        if tax > 0:
            self.assertIn(("2110", Decimal("0.00"), tax), lines)
        self.assertEqual(sum(line.debit for line in entry.lines.all()), sum(line.credit for line in entry.lines.all()))

    def test_payment_settles_the_liability_and_never_touches_the_expense(self):
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)

        paid = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
            confirm_tax_correction=True,
        )

        self.assertEqual(paid.status, "paid")
        net = Decimal(paid.net_amount).quantize(Decimal("0.01"))
        # الالتزام انقفل بالكامل: مجموع مدين 2150 بعد الصرف = مجموع دائنه.
        payable = get_account(self.company, "2150")
        totals = JournalLine.objects.filter(account=payable).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual(totals["debit"], totals["credit"])
        # المصروف سُجل مرة واحدة فقط (عند الاعتماد): لا حركة مدينة على 6200
        # من قيد الصرف.
        payment_entry = paid.payment_transaction.journal_entry
        self.assertFalse(JournalLine.objects.filter(entry=payment_entry, account__code="6200", debit__gt=0).exists())
        self.assertTrue(JournalLine.objects.filter(entry=payment_entry, account=payable, debit=net).exists())
        # لو تحرّك وعاء الضريبة بين الاعتماد والصرف، قيد الفرق لا يمسّ المصروف:
        # سطوره على الالتزام وحساب الضريبة فقط.
        if paid.tax_journal_id:
            self.assertFalse(JournalLine.objects.filter(entry=paid.tax_journal, account__code="6200").exists())

    def test_net_paid_equals_the_liability_to_the_piaster(self):
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)
        application.refresh_from_db()
        payable = get_account(self.company, "2150")
        accrued = JournalLine.objects.filter(entry=application.accrual_journal, account=payable).aggregate(
            total=Sum("credit")
        )["total"]

        paid = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
            confirm_tax_correction=True,
        )

        # الصافي المدفوع + فرق الضريبة (إن وجد) = الالتزام المثبت عند الاعتماد.
        delta = Decimal(paid.tax_amount).quantize(Decimal("0.01")) - Decimal(application.tax_amount).quantize(
            Decimal("0.01")
        )
        self.assertEqual(accrued, Decimal(paid.net_amount).quantize(Decimal("0.01")) + delta)

    def test_approval_twice_is_rejected(self):
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)

        with self.assertRaises(ValidationError) as raised:
            approve_component_application(application.pk, actor=self.hr)

        self.assertIn("معتمد من قبل", "؛ ".join(raised.exception.messages))

    def test_payment_without_approval_is_rejected(self):
        application = self._application()

        with self.assertRaises(ValidationError) as raised:
            pay_component_application(
                application.pk,
                treasury_account=self.cash,
                actor=self.hr,
                payment_date=PAID_ON,
                confirm_tax_correction=True,
            )

        self.assertIn("لم يُعتمد", "؛ ".join(raised.exception.messages))

    def test_missing_account_is_rejected_with_the_field_name(self):
        # الحسابات موجودة وقت التطبيق (وإلا رُفض هناك)، ثم تُفرَّغ قبيل
        # الاعتماد: حارس الاعتماد هو المعنى بالفحص.
        component = make_separate_component(self.company, code="SEP-NOACC")
        application = self._application(component=component)
        PayrollComponent.objects.filter(pk=component.pk).update(expense_account=None, payable_account=None)

        with self.assertRaises(ValidationError) as raised:
            approve_component_application(application.pk, actor=self.hr)

        message = "؛ ".join(raised.exception.messages)
        self.assertIn("حساب المصروف", message)
        self.assertIn("حساب الالتزام", message)

    def test_payment_reversal_returns_to_approved_and_keeps_the_accrual(self):
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)
        pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
            confirm_tax_correction=True,
        )

        reverted = cancel_component_application_payment(application.pk, actor=self.hr)
        reverted.refresh_from_db()

        self.assertEqual(reverted.status, "approved")
        self.assertIsNotNone(reverted.accrual_journal_id)
        self.assertEqual(reverted.accrual_journal.status, JournalEntry.Status.POSTED)
        # والدفع التاني مسموح بعد العكس.
        again = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
            confirm_tax_correction=True,
        )
        self.assertEqual(again.status, "paid")

    def test_cancel_approval_reverses_the_accrual_and_returns_to_applied(self):
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)
        application.refresh_from_db()
        journal = application.accrual_journal

        cancelled = cancel_component_application_approval(application.pk, actor=self.hr)

        self.assertEqual(cancelled.status, "applied")
        journal.refresh_from_db()
        self.assertEqual(journal.status, JournalEntry.Status.REVERSED)
        payable = get_account(self.company, "2150")
        totals = JournalLine.objects.filter(account=payable).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual(totals["debit"], totals["credit"])
        # ولا يُلغى اعتماد كشف لم يُعتمد.
        with self.assertRaises(ValidationError):
            cancel_component_application_approval(application.pk, actor=self.hr)

    def test_payroll_component_cannot_be_approved_as_a_sheet(self):
        payroll_component = PayrollComponent.objects.create(
            company=self.company,
            code="SEP-PAYROLL",
            name_ar="بدل مع المرتب",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("100"),
            is_active=True,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2150"),
            payout_mode="payroll",
        )
        application = self._application(component=payroll_component)

        with self.assertRaises(ValidationError) as raised:
            approve_component_application(application.pk, actor=self.hr)

        self.assertIn("مع دورة المرتبات", "؛ ".join(raised.exception.messages))

    def test_negative_tax_delta_reverses_the_adjustment_side(self):
        """وعاء الضريبة قلّ: الالتزام يزيد والضريبة تقل — والقيد يتوازن.

        المرجع صار **قيد الاستحقاق** نفسه، فالتمهيد هنا يرفع سطر الضريبة
        داخله (ويقلّل سطر الالتزام بنفس المبلغ حتى يبقى متوازنًا): ضريبة
        مثبتة أعلى من الحقيقية، والصرف يعيد الحساب على وعاء أقل.
        """
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)
        application.refresh_from_db()
        journal = application.accrual_journal
        tax_payable = get_account(self.company, "2110")
        payable = get_account(self.company, "2150")
        real_tax = Decimal(application.tax_amount)
        real_net = Decimal(application.net_amount)
        extra_tax = Decimal("250.00")

        # ضريبة مثبتة أعلى بـ250، والالتزام أقل بـ250 — القيد يفضل متوازنًا.
        JournalLine.objects.filter(entry=journal, account=tax_payable).update(credit=real_tax + extra_tax)
        JournalLine.objects.filter(entry=journal, account=payable).update(credit=real_net - extra_tax)
        application.tax_amount = real_tax + extra_tax
        application.net_amount = real_net - extra_tax
        application.save(update_fields=("tax_amount", "net_amount"))

        paid = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
            confirm_tax_correction=True,
        )

        # الضريبة المحسوبة أقل من المثبتة ⇒ قيد فرق بالعكس: مدين ضريبة / دائن التزام.
        self.assertIsNotNone(paid.tax_journal_id)
        adjustment = paid.tax_journal
        self.assertEqual(
            JournalLine.objects.filter(entry=adjustment, account=tax_payable).aggregate(total=Sum("debit"))["total"],
            extra_tax,
        )
        self.assertEqual(
            JournalLine.objects.filter(entry=adjustment, account=payable).aggregate(total=Sum("credit"))["total"],
            extra_tax,
        )
        self.assertEqual(
            sum(line.debit for line in adjustment.lines.all()),
            sum(line.credit for line in adjustment.lines.all()),
        )
        # 2110 = الضريبة الحقيقية، والالتزام على البند مقفول للصفر.
        tax_totals = JournalLine.objects.filter(account=tax_payable).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual(
            (tax_totals["credit"] or Decimal("0")) - (tax_totals["debit"] or Decimal("0")),
            real_tax.quantize(Decimal("0.01")),
        )
        payable_totals = JournalLine.objects.filter(account=payable).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual(payable_totals["debit"], payable_totals["credit"])

    def test_approval_in_a_closed_period_moves_to_the_first_open_one(self):
        """كشف قديم في فترة مقفلة: يُعتمد ويُرحّل على أول فترة مفتوحة بالسبب."""
        from accounting.services import period_open_for
        from core.models import Period

        from core.services import create_fiscal_year

        # سنة مالية تالية مفتوحة: هدف النقل. ثم تُقفل فترات سنة الكشف.
        create_fiscal_year(self.company, PERIOD[0] + 1)
        application = self._application()
        self.assertTrue(period_open_for(self.company, application.effective_from))
        closed = Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=application.effective_from,
            end_date__gte=application.effective_from,
        )
        self.assertTrue(closed.exists(), "لا فترة تغطي تاريخ الكشف في التهيئة")
        closed.update(is_closed=True)
        self.assertFalse(period_open_for(self.company, application.effective_from))

        approved = approve_component_application(application.pk, actor=self.hr)
        approved.refresh_from_db()

        self.assertEqual(approved.status, "approved")
        entry = approved.accrual_journal
        self.assertGreater(entry.entry_date, application.effective_from)
        self.assertIn("فترة مقفلة", entry.description)
        self.assertIn("أول فترة مفتوحة", entry.description)

    def test_tax_correction_between_approval_and_payment_posts_the_difference(self):
        """تصحيح الضريبة بين الاعتماد والصرف: قيد الفرق لازم يتعمل.

        الاعتماد أثبت ضريبة أقل (وعاء الشهر كان أقل)، والصرف أعاد حسابها
        على وعاء أعلى. بلا قيد الفرق يبقى الالتزام برصيد معاكس والضريبة
        ناقصة — والعيب ده ما بيبانش في قائمة الدخل.
        """
        application = self._application()
        total = Decimal(application.total_amount)
        real_tax = Decimal(application.tax_amount)
        self.assertGreater(real_tax, Decimal("100.00"))
        # كأن الكشف اتطبق على وعاء أقل: الضريبة المخزنة ١٠٠ والصافي الباقي.
        application.tax_amount = Decimal("100.00")
        application.net_amount = total - Decimal("100.00")
        application.save(update_fields=("tax_amount", "net_amount"))
        approve_component_application(application.pk, actor=self.hr)
        application.refresh_from_db()
        tax_payable = get_account(self.company, "2110")
        payable = get_account(self.company, "2150")
        # قيد الاستحقاق أثبت ١٠٠ فقط على 2110.
        self.assertEqual(
            JournalLine.objects.filter(entry=application.accrual_journal, account=tax_payable).aggregate(
                total=Sum("credit")
            )["total"],
            Decimal("100.00"),
        )

        paid = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
            confirm_tax_correction=True,
        )

        # ١) قيد الفرق اتعمل بالمقدار الصح وباتجاهه الصح.
        self.assertIsNotNone(paid.tax_journal_id)
        adjustment = paid.tax_journal
        self.assertEqual(
            JournalLine.objects.filter(entry=adjustment, account=payable).aggregate(total=Sum("debit"))["total"],
            real_tax - Decimal("100.00"),
        )
        self.assertEqual(
            JournalLine.objects.filter(entry=adjustment, account=tax_payable).aggregate(total=Sum("credit"))["total"],
            real_tax - Decimal("100.00"),
        )
        # ٢) 2110 = الضريبة الحقيقية بالقرش، والالتزام على البند مقفول للصفر.
        tax_totals = JournalLine.objects.filter(account=tax_payable).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual(
            (tax_totals["credit"] or Decimal("0")) - (tax_totals["debit"] or Decimal("0")),
            real_tax.quantize(Decimal("0.01")),
        )
        payable_totals = JournalLine.objects.filter(account=payable).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        self.assertEqual(payable_totals["debit"], payable_totals["credit"])

    def test_separate_sheet_never_reaches_a_payroll_cycle(self):
        """حماية من التقييد المزدوج: الكشف المنفصل لا يُسند ولا يدخل الدورة."""
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)
        self.assertFalse(EmployeeComponent.objects.filter(component=self.component).exists())

        cycle = self.cycle
        result = PayrollResult.objects.filter(cycle=cycle, employee=self.employee).first()
        self.assertIsNotNone(result)
        self.assertFalse(result.lines.filter(code_snapshot=self.component.code).exists())
        calculate_payroll_cycle(cycle.pk, actor=self.hr)
        result = PayrollResult.objects.get(cycle=cycle, employee=self.employee)
        self.assertFalse(result.lines.filter(code_snapshot=self.component.code).exists())
        self.assertEqual(ComponentApplication.objects.get(pk=application.pk).status, "approved")

    def _cycle(self):
        from hr.models import PayrollCycle, PayrollRuleSet

        return PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(PERIOD[0], PERIOD[1], 1),
            period_end=datetime.date(PERIOD[0], PERIOD[1], 31),
            payment_date=datetime.date(2027, 1, 5),
            rule_set=PayrollRuleSet.objects.get(company=self.company),
        )
