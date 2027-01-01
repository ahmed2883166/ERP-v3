"""بنود 198–200: أساس كل حساب رقابي ومصادر الذمة غير المرئية.

- 198 (N1): تقرير الفجوات الرقابية كان يقارن 1100 بأعمار الذمم وحدها (بلا
  ذمم المرضى) و1120 بإجمالي أعمار المرضى والتأمين معًا — فعيادة بحصة مريض
  10,000 وحصة تأمين 20,000 تُظهر فرقين متعاكسين والدفتر سليم.
- 199 (N2): تسوية غرامة تأخير مقاولات (مدين 4300 / دائن 1100) تخفض 1100
  ولا تظهر في الأعمار ولا في كشف الحساب.
- 200 (N3): تطبيق عربون حجز عربية (مدين 2140 / دائن 1100) لا يظهر في
  الأعمار: سيارة بمليون وعربون 200,000 أعمارها 1,000,000 ودفترها 800,000.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import effective_journal_lines, get_account, post_journal, seed_default_chart
from contracting.models import Contract, ContractPenaltySettlement, ProgressBilling, Project
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee
from medical.models import Patient, Visit, VisitInvoice
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .services import ar_aging, control_account_gaps, partner_statement


def gl_balance(company, code):
    """رصيد حساب في الدفتر (مدين − دائن) من القيود الفعّالة."""
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


def make_company():
    company = create_company_with_setup(name="شركة أساس رقابي", currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="basis-user", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, 2026)
    return company, branch, user


class ControlAccountBasisTests(TestCase):
    """بند 198: كل حساب رقابي يُقارن بأساسه هو."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.day = datetime.date(2026, 3, 10)

    def _medical_invoice(self, patient_share, insurance_share):
        patient = Patient.objects.create(company=self.company, name="مريض العيادة")
        doctor = Employee.objects.create(
            company=self.company, code="DOC-1", full_name_ar="د. اختبار", branch=self.branch, hire_date=self.day
        )
        visit = Visit.objects.create(
            company=self.company, branch=self.branch, patient=patient, doctor=doctor, visit_date=self.day
        )
        total = patient_share + insurance_share
        entry = post_journal(
            company=self.company,
            entry_date=self.day,
            description="فاتورة زيارة عيادة",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": patient_share, "credit": Decimal("0")},
                {"account": get_account(self.company, "1120"), "debit": insurance_share, "credit": Decimal("0")},
                {"account": get_account(self.company, "4100"), "debit": Decimal("0"), "credit": total},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        return VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=self.day,
            status=VisitInvoice.Status.POSTED,
            patient_share=patient_share,
            insurance_share=insurance_share,
            total_amount=total,
            journal_entry=entry,
        )

    def test_medical_shares_do_not_produce_opposite_phantom_gaps(self):
        self._medical_invoice(Decimal("10000"), Decimal("20000"))

        payload = control_account_gaps(self.company, self.day)
        rows = {row["code"]: row for row in payload["rows"]}

        # 1100 يحمل حصة المريض وحدها، و1120 حصة التأمين وحدها.
        self.assertEqual(Decimal(rows["1100"]["ledger_balance"]), Decimal("10000.00"))
        self.assertEqual(Decimal(rows["1100"]["subledger_total"]), Decimal("10000.00"))
        self.assertEqual(Decimal(rows["1100"]["difference"]), Decimal("0.00"))
        self.assertEqual(rows["1100"]["status"], "مطابق")
        self.assertEqual(Decimal(rows["1120"]["ledger_balance"]), Decimal("20000.00"))
        self.assertEqual(Decimal(rows["1120"]["subledger_total"]), Decimal("20000.00"))
        self.assertEqual(Decimal(rows["1120"]["difference"]), Decimal("0.00"))
        self.assertEqual(rows["1120"]["status"], "مطابق")
        self.assertEqual(payload["gap_count"], 0)
        self.assertEqual(Decimal(payload["gap_total"]), Decimal("0.00"))

    def test_each_control_row_names_its_basis(self):
        self._medical_invoice(Decimal("10000"), Decimal("20000"))
        payload = control_account_gaps(self.company, self.day)
        rows = {row["code"]: row for row in payload["rows"]}
        self.assertIn("ذمم المرضى", rows["1100"]["basis"])
        self.assertIn("التأمين", rows["1120"]["basis"])

    def test_custom_chart_role_decides_the_basis_not_the_code(self):
        # دليل مخصص: دور 1120 على كود آخر — يُقارن بأساس التأمين لا يُترك بلا دفتر فرعي.
        custom = ChartOfAccount.objects.create(
            company=self.company, code="1135", name_ar="ذمم تأمين (دليل مخصص)", kind=ChartOfAccount.Kind.ASSET
        )
        custom.control_role = "1120"
        custom.save(update_fields=["control_role"])
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="قيد يدوي على ذمم التأمين المخصصة",
            lines=[
                {"account": custom, "debit": Decimal("700"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("700")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        rows = {row["code"]: row for row in control_account_gaps(self.company, self.day)["rows"]}
        self.assertIn("1135", rows)
        self.assertEqual(Decimal(rows["1135"]["difference"]), Decimal("700.00"))
        self.assertEqual(rows["1135"]["status"], "فرق يحتاج تسوية")

    def test_credit_opening_balance_is_not_a_phantom_gap(self):
        # رصيد افتتاحي دائن (مقدم) على 1100 يظهر في الأعمار «مقدمًا» خارج
        # الإجمالي: مقارنة 1100 بالإجمالي قبل خصمه تُظهر فرقًا وهميًا.
        day = datetime.date.today()
        Customer.objects.create(company=self.company, name="عميل برصيد دائن", opening_balance=Decimal("-5000"))
        post_journal(
            company=self.company,
            entry_date=day,
            description="رصيد افتتاحي دائن للعميل",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal("5000")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("5000"), "credit": Decimal("0")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("-5000.00"))
        payload = control_account_gaps(self.company, day)
        rows = {row["code"]: row for row in payload["rows"]}
        self.assertEqual(Decimal(rows["1100"]["difference"]), Decimal("0.00"))
        self.assertEqual(payload["gap_count"], 0)


class ContractingPenaltyAgingTests(TestCase):
    """بند 199: تسوية الغرامة المستقلة تُخصم من الأعمار وتظهر في الكشف."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = Customer.objects.create(company=self.company, name="عميل المشروع")
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج", client=self.customer
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-1",
            title="تنفيذ",
            amount=Decimal("1000000"),
            retention_rate=Decimal("0"),
        )
        self.billing_day = datetime.date(2026, 2, 1)
        self.settlement_day = datetime.date(2026, 2, 20)
        entry = post_journal(
            company=self.company,
            entry_date=self.billing_day,
            description="مستخلص معتمد",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4300"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        self.billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number="PB-1",
            billing_date=self.billing_day,
            amount=Decimal("50000"),
            retention_amount=Decimal("0"),
            net_amount=Decimal("50000"),
            status=ProgressBilling.Status.APPROVED,
            journal_entry=entry,
        )

    def _settle(self, amount):
        entry = post_journal(
            company=self.company,
            entry_date=self.settlement_day,
            description="تسوية غرامة تأخير",
            lines=[
                {"account": get_account(self.company, "4300"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        return ContractPenaltySettlement.objects.create(
            company=self.company,
            contract=self.contract,
            number="CPEN-1",
            settlement_date=self.settlement_day,
            amount=amount,
            journal_entry=entry,
            status=ContractPenaltySettlement.Status.POSTED,
            created_by=self.user,
        )

    def test_penalty_reduces_aging_to_match_1100(self):
        self._settle(Decimal("30000"))
        payload = ar_aging(self.company, self.settlement_day)
        self.assertEqual(Decimal(payload["total"]), Decimal("20000.00"))
        self.assertEqual(Decimal(payload["net_total"]), Decimal("20000.00"))
        self.assertEqual(Decimal(payload["overdue"]), Decimal("20000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("20000.00"))

    def test_penalty_appears_in_customer_statement(self):
        self._settle(Decimal("30000"))
        statement = partner_statement(
            self.company,
            "customer",
            self.customer,
            datetime.date(2026, 1, 1),
            self.settlement_day,
        )
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("20000.00"))
        labels = [row["doc_type"] for row in statement["lines"]]
        self.assertIn("تسوية غرامة تأخير", labels)

    def test_penalty_beyond_open_billings_shows_as_customer_credit(self):
        # تسوية أكبر من المستحقات المفتوحة: الباقي رصيد دائن للعميل لا فرق.
        self._settle(Decimal("50000"))
        payload = ar_aging(self.company, self.settlement_day)
        self.assertEqual(Decimal(payload["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["net_total"]), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))


class CarDepositAgingTests(TestCase):
    """بند 200: تطبيق عربون حجز العربية يظهر في الأعمار والكشف."""

    def setUp(self):
        from cartrade.models import Vehicle
        from cartrade.services import create_vehicle, receive_vehicle_purchase

        self.company, self.branch, self.user = make_company()
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.product = Product.objects.create(
            company=self.company, name="شاحنة", sku="TRK", tracking_mode=Product.TrackingMode.SERIAL
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("2000000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
            branch=self.branch,
        )
        vehicle = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number="CH-1",
            make="Mercedes",
            model_name="Actros",
            year=2020,
            user=self.user,
        )
        receive_vehicle_purchase(
            vehicle,
            supplier=self.supplier,
            purchase_date=datetime.date(2026, 1, 2),
            unit_cost=Decimal("500000"),
            user=self.user,
        )
        self.vehicle = Vehicle.objects.get(pk=vehicle.pk)

    def _sell_with_deposit(self):
        from cartrade.services import reserve_vehicle, sell_vehicle

        reserve_vehicle(
            self.vehicle,
            customer=self.customer,
            deposit_amount=Decimal("200000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        return sell_vehicle(
            self.vehicle,
            customer=self.customer,
            sale_price=Decimal("1000000"),
            sale_date=datetime.date(2026, 1, 15),
            payment_method="CREDIT",
            user=self.user,
        )

    def test_deposit_application_reduces_aging_to_match_1100(self):
        self._sell_with_deposit()
        payload = ar_aging(self.company, datetime.date(2026, 1, 31))
        self.assertEqual(Decimal(payload["total"]), Decimal("800000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("800000.00"))

    def test_deposit_application_appears_in_customer_statement(self):
        self._sell_with_deposit()
        statement = partner_statement(
            self.company,
            "customer",
            self.customer,
            datetime.date(2026, 1, 1),
            datetime.date(2026, 1, 31),
        )
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("800000.00"))
        labels = [row["doc_type"] for row in statement["lines"]]
        self.assertIn("تطبيق عربون حجز عربية", labels)
