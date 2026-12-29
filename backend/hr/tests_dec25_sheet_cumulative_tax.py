"""الوعاء التراكمي للكشف المنفصل: المصروف وحده يستهلك الشرائح، حتى تاريخ الصرف.

- تطبيق لم يُصرف بعد لا يدخل الأساس التراكمي لكشف تالٍ.
- كشف صُرف ثم عُكس صرفه يخرج من الأساس (المبلغ رجع للموظف).
- الترتيب بتاريخ مستند الصرف، لا بتاريخ التطبيق.
- الصرف يعيد الحساب على التراكمي الفعلي حتى تاريخه: الفرق يُسجَّل في التدقيق
  ولا يُدفع مبلغ على أساس قديم بصمت.
- صافي صفر محفوظ يُرفض ولا يتحول لدفع الإجمالي نقدًا.

الأرقام محسوبة على شرائح مصر (قانون 7/2024، إعفاء 20,000):
وعاء شهري 6,000 → سنوي 72,000 − 20,000 = 52,000 → ضريبة 12,000×10% = 1,200.
كشف 5,000 فوقه: 57,000 → 15,000×10% + 2,000×15% = 1,800 → الفرق 600.
كشف 5,000 تانٍ فوق 57,000: 62,000 → 1,500 + 7,000×15% = 2,550 → الفرق 750.
"""

import calendar
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import get_account
from audit.models import AuditLog
from core.clock import today as clock_today
from hr.models import ComponentApplication, PayrollComponent, PayrollCycle, PayrollResult, PayrollResultLine
from hr.exceptions import SheetTaxChangedConfirmationRequired
from hr.services import (
    apply_component_application,
    cancel_component_application_payment,
    approve_component_application,
    pay_component_application,
    refresh_component_application_tax,
)
from hr.tests import make_company, make_user
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

PERIOD = (2026, 11)
MONTHLY_TAXABLE_BASE = "6000"
SHEET_AMOUNT = "5000"


def make_component(company, code, value=SHEET_AMOUNT, taxable=True, reference=""):
    """بند استحقاق بكشف منفصل — الصرف بطريقة الكشف لا يعفى من الضريبة."""
    from accounting.models import ChartOfAccount

    expense = ChartOfAccount.objects.filter(company=company, code="6200").first() or (
        ChartOfAccount.objects.filter(company=company).first()
    )
    payable = ChartOfAccount.objects.filter(company=company, code="2150").first() or (
        ChartOfAccount.objects.filter(company=company).first()
    )
    return PayrollComponent.objects.create(
        company=company,
        code=code,
        name_ar=f"حافز {code}",
        kind=PayrollComponent.Kind.EARNING,
        method=PayrollComponent.Method.FIXED,
        default_value=Decimal(value),
        is_active=True,
        expense_account=expense,
        payable_account=payable,
        payout_mode="separate",
        affects_taxable_base=taxable,
        tax_exemption_reference=reference,
    )


class SheetCumulativeTaxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.hr = make_user(cls.company, cls.branch, "hr_sheet_cum", "hr", cls.roles)
        # الصرف عبر الـAPI يمرّ على صلاحية treasury:post: بلاها الطلب يرجع 403
        # قبل أن يصل إلى منطق علم التأكيد، فيقيس التست الصلاحية لا العلم —
        # ونصفه الأول (بـ"false") كان ينجح للسبب الغلط.
        from permissions.models import Permission, RolePermission

        RolePermission.objects.get_or_create(
            role=cls.roles["hr"],
            permission=Permission.objects.get(module__code="treasury", action="post"),
        )

    def setUp(self):
        from hr.models import Employee

        self.employee = Employee.objects.create(
            company=self.company,
            code="SC-1",
            full_name_ar="موظف كشف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("6000"),
            currency=self.company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
        )
        self._month_cycle()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        # وقود الاختبار لا موضوعه: الصرف يمرّ على حارس الرصيد السالب، والحارس
        # يقرأ رصيد **دفتر** حساب الخزينة لا عمود `current_balance`، فبدون
        # قبض حقيقي يبقى الدفتر صفرًا ويُرفض الصرف. قبض 50,000 يغطي كشوف
        # الاختبار (أقصاها ٤,٤٠٠).
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=clock_today(),
            description="تمويل خزينة الاختبار",
            created_by=self.hr,
        )
        # رصيد البداية بعد التمويل: توقّعات الرصيد تُقاس منه لا من رقم ثابت،
        # فلا يتغيّر معنى «نزل بالصافي» بتغيّر وقود الاختبار.
        self.cash.refresh_from_db()
        self.opening_balance = self.cash.current_balance

    def _month_cycle(self, taxable_base=MONTHLY_TAXABLE_BASE):
        """دورة الشهر: مصدر وعاء ضريبة الكشف (لقطة سطر TAX)."""
        start = datetime.date(PERIOD[0], PERIOD[1], 1)
        end = datetime.date(PERIOD[0], PERIOD[1], calendar.monthrange(PERIOD[0], PERIOD[1])[1])
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=start,
            period_end=end,
            payment_date=end,
            status=PayrollCycle.Status.CALCULATED,
        )
        result = PayrollResult.objects.create(
            cycle=cycle,
            employee=self.employee,
            branch=self.branch,
            basic_salary_snapshot=Decimal("6000"),
            earnings_total=Decimal("6000"),
            employee_deductions_total=Decimal("0"),
            employer_share_total=Decimal("0"),
            net_pay=Decimal("6000"),
            company_cost=Decimal("6000"),
        )
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX",
            name_snapshot="ضريبة كسب العمل",
            kind_snapshot="deduction",
            amount=Decimal("0"),
            calculation_snapshot={"method": "progressive_tax", "taxable_base": taxable_base},
        )
        return cycle

    def _apply(self, code):
        component = make_component(self.company, code)
        return apply_component_application(
            self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )

    def _pay(self, application, payment_date=None, confirm=False):
        # البوابة: كشف مستحقات غير معتمد مايتصرفش. الاعتماد يُثبت الاستحقاق
        # (مصروف البند / التزامه) ثم يُصرف — والاختبارات هنا للضريبة التراكمية.
        # الاعتماد مرة واحدة فقط: بعد صرف مرفوض (ضريبة اتغيرت) الكشف «معتمد»
        # بالفعل، وإعادة الاعتماد مرفوضة من الخدمة نفسها.
        application.refresh_from_db()
        if application.status == "applied":
            approve_component_application(application.pk, actor=self.hr)
        return pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=payment_date or clock_today(),
            confirm_tax_correction=confirm,
        )

    # 1
    def test_unpaid_sheet_does_not_consume_the_bracket(self):
        """تطبيق بانتظار الصرف ليس دخلًا: الكشف التالي يُحسب كأنه الأول."""
        first = self._apply("SC-A")
        second = self._apply("SC-B")

        self.assertEqual(first.status, "applied")
        self.assertEqual(Decimal(first.tax_amount), Decimal("600"))
        # 600 لا 750: الأول لم يُصرف بعد فلم يستهلك شريحة 15%.
        self.assertEqual(Decimal(second.tax_amount), Decimal("600"))

    # 2
    def test_paid_sheet_counts_in_the_cumulative(self):
        """المصروف يستهلك الشريحة: الكشف التالي يقع على الشريحة الأعلى."""
        first = self._apply("SC-C")
        self._pay(first)
        second = self._apply("SC-D")

        self.assertEqual(Decimal(second.tax_amount), Decimal("750"))
        self.assertEqual(Decimal(second.net_amount), Decimal("4250"))

    # 3
    def test_reversed_payment_leaves_the_cumulative(self):
        """كشف صُرف ثم عُكس رجع مبلغه — فلا يبقى في الأساس التراكمي."""
        first = self._apply("SC-E")
        self._pay(first)
        cancel_component_application_payment(first.pk, actor=self.hr)

        second = self._apply("SC-F")

        self.assertEqual(Decimal(second.tax_amount), Decimal("600"))

    # 4
    def test_payment_stops_once_and_shows_the_new_numbers(self):
        """تطبيقان قبل الصرف: الصرف يقف مرة بالرقمين، والتأكيد يمضي بالجديد."""
        first = self._apply("SC-G")
        second = self._apply("SC-H")
        self.assertEqual(Decimal(second.tax_amount), Decimal("600"))

        self._pay(first)
        with self.assertRaises(SheetTaxChangedConfirmationRequired) as raised:
            self._pay(second)

        message = str(raised.exception)
        self.assertIn("اتغيرت من 600.00 لـ750.00", message)
        self.assertIn("الصافي بقى 4250.00 بدل 4400.00", message)
        second.refresh_from_db()
        # بلا تأكيد لا يتغير شيء في المستند ولا في الخزينة، والكشف يبقى
        # «معتمد»: البوابة عدّت، والصرف وحده هو اللي اتوقف.
        self.assertEqual(Decimal(second.tax_amount), Decimal("600"))
        self.assertEqual(second.status, "approved")
        self.assertIsNone(second.payment_transaction_id)

        paid = self._pay(second, confirm=True)

        self.assertEqual(Decimal(paid.tax_amount), Decimal("750"))
        self.assertEqual(Decimal(paid.net_amount), Decimal("4250"))
        # الصرف الفعلي هو اللي ينقل الحالة إلى «مصروف».
        second.refresh_from_db()
        self.assertEqual(second.status, "paid")
        self.assertIsNotNone(second.payment_transaction_id)
        self.cash.refresh_from_db()
        # الخزينة دفعت صافي كل كشف: 4,400 ثم 4,250 المصحّح (لا 4,400 القديم).
        self.assertEqual(self.cash.current_balance, self.opening_balance - Decimal("4400") - Decimal("4250"))
        entry = AuditLog.objects.filter(
            resource_type="component_application", object_id=paid.pk, action="update"
        ).latest("id")
        self.assertEqual(entry.details["tax_correction"]["from_tax"], "600.00")
        self.assertEqual(entry.details["tax_correction"]["to_tax"], "750.00")

    # 6
    def test_screen_refresh_shows_the_final_numbers_before_paying(self):
        """الرقم اللي المستخدم بيشوفه قبل «تأكيد الصرف» هو اللي هيتدفع."""
        first = self._apply("SC-I")
        second = self._apply("SC-J")
        self._pay(first)

        refreshed = refresh_component_application_tax(second.pk, actor=self.hr)

        self.assertEqual(Decimal(refreshed.tax_amount), Decimal("750"))
        self.assertEqual(Decimal(refreshed.net_amount), Decimal("4250"))
        self.assertEqual(refreshed.tax_refresh["from_tax"], "600.00")
        self.assertEqual(refreshed.tax_refresh["to_tax"], "750.00")
        entry = AuditLog.objects.filter(
            resource_type="component_application", object_id=second.pk, action="update"
        ).latest("id")
        self.assertEqual(entry.details["event"], "component_sheet_tax_refreshed")
        # بعد التحديث الصرف يمضي بلا سؤال: الرقم اللي على الشاشة هو الصحيح.
        paid = self._pay(second)
        self.assertEqual(Decimal(paid.net_amount), Decimal("4250"))

    # 5
    def test_zero_net_sheet_is_refused_instead_of_paying_the_gross(self):
        """صافي صفر محفوظ لا يتحول لدفع الإجمالي: الحارس يرفض ولا حركة خزينة."""
        component = make_component(self.company, "SC-EXEMPT", taxable=False, reference="م ١٣ — بدل يقابل مصروفًا فعليًا")
        application = apply_component_application(
            self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        self.assertEqual(Decimal(application.net_amount), Decimal("5000"))
        ComponentApplication.objects.filter(pk=application.pk).update(net_amount=Decimal("0"))

        # `_pay` يعتمد أولًا، فالفحص هنا لحارس «صافي صفر» لا لحارس الاعتماد.
        before = TreasuryTransaction.objects.count()
        with self.assertRaises(ValidationError) as raised:
            self._pay(application)

        message = "؛ ".join(raised.exception.messages)
        self.assertIn("صافي الكشف صفر", message)
        self.assertNotIn("لم يُعتمد", message)
        self.assertEqual(TreasuryTransaction.objects.count(), before)
        application.refresh_from_db()
        # معتمد ولم يُصرف: لا حركة خزينة ولا نقد خرج.
        self.assertEqual(application.status, "approved")
        self.assertIsNone(application.payment_transaction_id)

    # 5ب
    def test_payment_without_approval_is_refused(self):
        """كشف غير معتمد لا يُصرف: الاستحقاق يُثبت بالاعتماد أولًا."""
        application = self._apply("SC-NOAPPROVE")
        self.assertEqual(application.status, "applied")
        before = TreasuryTransaction.objects.count()

        with self.assertRaises(ValidationError) as raised:
            pay_component_application(
                application.pk,
                treasury_account=self.cash,
                actor=self.hr,
                payment_date=clock_today(),
            )

        self.assertIn("لم يُعتمد", "؛ ".join(raised.exception.messages))
        self.assertEqual(TreasuryTransaction.objects.count(), before)
        application.refresh_from_db()
        self.assertEqual(application.status, "applied")
        self.assertIsNone(application.accrual_journal_id)

    def test_api_text_false_does_not_confirm_tax_correction(self):
        """النص "false" ليس تأكيدًا لتصحيح الضريبة — bool("false") كانت تفتحه."""
        from rest_framework.test import APIClient

        first = self._apply("SC-API-A")
        second = self._apply("SC-API-B")
        self._pay(first)

        client = APIClient()
        client.force_authenticate(user=self.hr)
        # الـaction على EmployeeComponentViewSet (router: employee-components)،
        # مش payroll-components — العنوان الغلط بيرجع 404 فيعدّي الفحص الأول كذبًا.
        approve_url = f"/api/hr/employee-components/applications/{second.pk}/approve/"
        approved = client.post(approve_url, {}, format="json")
        # البوابة من نفس مسار الـAPI: الاعتماد شرط للصرف، فبلا هذا النداء
        # الطلب بيرجع 400 «لم يُعتمد» ويقيس البوابة لا علم التأكيد.
        self.assertEqual(approved.status_code, 200, approved.content)
        second.refresh_from_db()
        self.assertEqual(second.status, "approved")
        self.assertIsNotNone(second.accrual_journal_id)

        url = f"/api/hr/employee-components/applications/{second.pk}/pay/"
        payload = {"treasury_account": self.cash.pk, "confirm_tax_correction": "false"}
        before = TreasuryTransaction.objects.count()
        resp = client.post(url, payload, format="json")
        self.assertNotEqual(resp.status_code, 404, resp.content)
        # 409 بتغيير الضريبة: النص "false" لا يؤكد شيئًا.
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.json().get("code"), "sheet_tax_changed")
        second.refresh_from_db()
        self.assertEqual(second.status, "approved", 'الصرف مضى بنص "false"')
        self.assertEqual(Decimal(second.tax_amount), Decimal("600"))
        self.assertEqual(TreasuryTransaction.objects.count(), before, "حركة خزينة اتسجلت بلا تأكيد حقيقي")

        resp = client.post(url, {**payload, "confirm_tax_correction": "true"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        second.refresh_from_db()
        self.assertEqual(second.status, "paid")
        self.assertEqual(Decimal(second.tax_amount), Decimal("750"))
        self.assertEqual(Decimal(second.net_amount), Decimal("4250"))
