"""أنواع العمولات: واجهتها (رفض 400)، وحساب النسبة والمبلغ المقطوع، وحساب القيد.

المطلوب في هذه الجولة:
- شاشة/واجهة نوع عمولة: الاسم، طريقة الحساب، الاتجاه، الطبيعة، الحساب، نشط.
- رفض أي حساب من شركة أخرى، ورفض نوع بلا حساب.
- لا ينشئ البرنامج حسابات في الشجرة بنفسه.
- نوع إيراد يُحسب على العميل، ونوع التزام يُخصم من صاحب العربية أو من المكتب،
  والنسبة والمبلغ المقطوع صحيحان، والقيد يذهب إلى الحساب المختار.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles

from .commissions import commission_amount, commission_totals, post_commission_entry
from .models import CommissionType


class CommissionBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة عمولات نقل")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "logistics")
        cls.roles = seed_default_roles(cls.company)
        for permission in Permission.objects.filter(module__code="logistics"):
            RolePermission.objects.get_or_create(role=cls.roles["accountant"], permission=permission)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, cls.roles["admin"], cls.company, cls.branch)
        cls.today = datetime.date.today()
        cls.revenue_account = get_account(cls.company, "4200")  # إيرادات أخرى
        cls.liability_account = get_account(cls.company, "2320")  # تأمين وادخار محتجَز (خصوم)
        cls.expense_account = get_account(cls.company, "6100")  # مصروفات النقل والشحن
        cls.customer_account = get_account(cls.company, "1100")  # ذمم العملاء
        cls.owner_account = get_account(cls.company, "2000")  # ذمم الموردين (مستحق صاحب العربية)
        cls.other_company = create_company_with_setup(name="شركة تانية")
        seed_default_chart(cls.other_company)
        cls.other_account = get_account(cls.other_company, "4200")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def make_type(self, **overrides):
        values = {
            "company": self.company,
            "name": "عمولة وساطة",
            "calc_method": CommissionType.CalcMethod.PERCENT,
            "rate": Decimal("5"),
            "amount": Decimal("0"),
            "direction": CommissionType.Direction.CUSTOMER,
            "nature": CommissionType.Nature.REVENUE,
            "account": self.revenue_account,
            "is_active": True,
        }
        values.update(overrides)
        return CommissionType.objects.create(**values)

    def post(self, payload):
        return self.client.post("/api/logistics/commission-types/", payload, format="json")


class CommissionTypeApiTests(CommissionBase):
    def test_create_revenue_type_on_customer(self):
        response = self.post(
            {
                "name": "عمولة وساطة على العميل",
                "calc_method": "PERCENT",
                "rate": "5.00",
                "direction": "CUSTOMER",
                "nature": "REVENUE",
                "account": self.revenue_account.pk,
                "is_active": True,
            }
        )
        self.assertEqual(response.status_code, 201, response.data)
        created = CommissionType.objects.get(pk=response.data["id"])
        self.assertEqual(created.company, self.company)
        self.assertEqual(created.account, self.revenue_account)
        self.assertEqual(response.data["account_name"], self.revenue_account.name_ar)
        listing = self.client.get("/api/logistics/commission-types/")
        self.assertEqual(listing.status_code, 200)
        names = [row["name"] for row in listing.data if isinstance(row, dict)] or [
            row["name"] for row in listing.data["results"]
        ]
        self.assertIn("عمولة وساطة على العميل", names)

    def test_reject_account_from_another_company(self):
        response = self.post(
            {
                "name": "عمولة بحساب شركة تانية",
                "calc_method": "FIXED",
                "amount": "100.00",
                "direction": "OWNER",
                "nature": "REVENUE",
                "account": self.other_account.pk,
            }
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("account", response.data)
        self.assertFalse(CommissionType.objects.filter(name="عمولة بحساب شركة تانية").exists())

    def test_reject_type_without_account(self):
        response = self.post(
            {
                "name": "عمولة بلا حساب",
                "calc_method": "PERCENT",
                "rate": "3.00",
                "direction": "CUSTOMER",
                "nature": "REVENUE",
            }
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("account", response.data)
        self.assertFalse(CommissionType.objects.filter(name="عمولة بلا حساب").exists())

    def test_reject_account_kind_that_does_not_match_nature(self):
        response = self.post(
            {
                "name": "إيراد على حساب مصروف",
                "calc_method": "PERCENT",
                "rate": "3.00",
                "direction": "CUSTOMER",
                "nature": "REVENUE",
                "account": self.expense_account.pk,
            }
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(CommissionType.objects.filter(name="إيراد على حساب مصروف").exists())

    def test_revenue_type_borne_by_office_is_allowed(self):
        """«المكتب بيدفع لي أتعاب» إيراد ليّا فعلاً — الاتجاه بيان من يتحمل، لا حكم على الحساب."""
        response = self.post(
            {
                "name": "أتعاب على المكتب",
                "calc_method": "FIXED",
                "amount": "50.00",
                "direction": "OFFICE",
                "nature": "REVENUE",
                "account": self.revenue_account.pk,
            }
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(CommissionType.objects.filter(name="أتعاب على المكتب").exists())

    def test_all_six_direction_nature_combinations_are_accepted(self):
        accounts = {"REVENUE": self.revenue_account, "LIABILITY": self.liability_account}
        created = 0
        for direction in ("CUSTOMER", "OWNER", "OFFICE"):
            for nature in ("REVENUE", "LIABILITY"):
                response = self.post(
                    {
                        "name": f"نوع {direction} {nature}",
                        "calc_method": "PERCENT",
                        "rate": "1.00",
                        "direction": direction,
                        "nature": nature,
                        "account": accounts[nature].pk,
                    }
                )
                self.assertEqual(response.status_code, 201, (direction, nature, response.data))
                created += 1
        self.assertEqual(created, 6)

    def test_reject_duplicate_name_in_same_company(self):
        self.make_type(name="عمولة مكررة")
        response = self.post(
            {
                "name": "عمولة مكررة",
                "calc_method": "FIXED",
                "amount": "10.00",
                "direction": "CUSTOMER",
                "nature": "REVENUE",
                "account": self.revenue_account.pk,
            }
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(CommissionType.objects.filter(name="عمولة مكررة").count(), 1)

    def test_list_shows_only_own_company_types(self):
        self.make_type(name="عمولتي")
        CommissionType.objects.create(
            company=self.other_company,
            name="عمولة الشركة التانية",
            calc_method=CommissionType.CalcMethod.FIXED,
            amount=Decimal("20"),
            direction=CommissionType.Direction.CUSTOMER,
            nature=CommissionType.Nature.REVENUE,
            account=self.other_account,
        )
        listing = self.client.get("/api/logistics/commission-types/")
        self.assertEqual(listing.status_code, 200)
        rows = listing.data["results"] if isinstance(listing.data, dict) else listing.data
        self.assertEqual([row["name"] for row in rows], ["عمولتي"])

    def test_percent_and_fixed_are_normalised(self):
        """الطريقة تحدد الحقل الفعّال: النسبة تُصفّر المبلغ والعكس."""
        percent = self.post(
            {
                "name": "نسبة مع مبلغ",
                "calc_method": "PERCENT",
                "rate": "2.50",
                "amount": "999.00",
                "direction": "CUSTOMER",
                "nature": "REVENUE",
                "account": self.revenue_account.pk,
            }
        )
        self.assertEqual(percent.status_code, 201, percent.data)
        created = CommissionType.objects.get(pk=percent.data["id"])
        self.assertEqual(created.amount, Decimal("0"))
        self.assertEqual(created.rate, Decimal("2.50"))


class CommissionCalculationTests(CommissionBase):
    def test_percent_amount_from_shipment_price(self):
        percent_type = self.make_type(calc_method=CommissionType.CalcMethod.PERCENT, rate=Decimal("5"))
        self.assertEqual(commission_amount(percent_type, Decimal("10000")), Decimal("500.00"))
        # تقريب القرش: 3% من 333.33 = 9.9999 ← 10.00
        rounding_type = self.make_type(name="نسبة 3", rate=Decimal("3"))
        self.assertEqual(commission_amount(rounding_type, Decimal("333.33")), Decimal("10.00"))

    def test_fixed_amount_does_not_depend_on_price(self):
        fixed_type = self.make_type(
            name="مبلغ مقطوع",
            calc_method=CommissionType.CalcMethod.FIXED,
            rate=Decimal("0"),
            amount=Decimal("250"),
        )
        self.assertEqual(commission_amount(fixed_type, Decimal("10000")), Decimal("250.00"))
        self.assertEqual(commission_amount(fixed_type, Decimal("50")), Decimal("250.00"))

    def test_totals_split_by_direction_and_nature(self):
        customer_revenue = self.make_type(name="على العميل", rate=Decimal("5"))
        owner_revenue = self.make_type(
            name="على صاحب العربية", direction=CommissionType.Direction.OWNER, rate=Decimal("2")
        )
        office_liability = self.make_type(
            name="التزام على المكتب",
            direction=CommissionType.Direction.OFFICE,
            nature=CommissionType.Nature.LIABILITY,
            account=self.liability_account,
            calc_method=CommissionType.CalcMethod.FIXED,
            rate=Decimal("0"),
            amount=Decimal("100"),
        )
        totals = commission_totals(
            [
                (customer_revenue, Decimal("10000")),  # 500
                (owner_revenue, Decimal("10000")),  # 200
                (office_liability, Decimal("10000")),  # 100
            ]
        )
        self.assertEqual(totals["CUSTOMER"], Decimal("500.00"))
        self.assertEqual(totals["OWNER"], Decimal("200.00"))
        self.assertEqual(totals["OFFICE"], Decimal("100.00"))
        self.assertEqual(totals["REVENUE"], Decimal("700.00"))
        self.assertEqual(totals["LIABILITY"], Decimal("100.00"))


class CommissionPostingTests(CommissionBase):
    def entry_lines(self, entry):
        return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account").all()}

    def test_revenue_type_on_customer_credits_its_account(self):
        customer_type = self.make_type(
            name="عمولة على العميل", rate=Decimal("5"), direction=CommissionType.Direction.CUSTOMER
        )
        entry = post_commission_entry(
            company=self.company,
            entry_date=self.today,
            description="عمولة على العميل — اختبار",
            applications=[(customer_type, Decimal("10000"))],
            counterpart_accounts={CommissionType.Direction.CUSTOMER: self.customer_account},
            branch=self.branch,
        )
        self.assertIsNotNone(entry)
        lines = self.entry_lines(entry)
        # مدين ذمة العميل 500 / دائن حساب النوع (إيرادات أخرى 4200) 500
        self.assertEqual(lines["1100"], (Decimal("500.00"), Decimal("0.00")))
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("500.00")))

    def test_liability_type_deducted_from_owner_payable(self):
        owner_type = self.make_type(
            name="تأمين محتجَز على صاحب العربية",
            direction=CommissionType.Direction.OWNER,
            nature=CommissionType.Nature.LIABILITY,
            account=self.liability_account,
            calc_method=CommissionType.CalcMethod.FIXED,
            rate=Decimal("0"),
            amount=Decimal("200"),
        )
        entry = post_commission_entry(
            company=self.company,
            entry_date=self.today,
            description="التزام على صاحب العربية — اختبار",
            applications=[(owner_type, Decimal("10000"))],
            counterpart_accounts={CommissionType.Direction.OWNER: self.owner_account},
            branch=self.branch,
        )
        lines = self.entry_lines(entry)
        # مدين مستحق صاحب العربية 200 / دائن حساب الالتزام 2320 بـ200
        self.assertEqual(lines["2000"], (Decimal("200.00"), Decimal("0.00")))
        self.assertEqual(lines["2320"], (Decimal("0.00"), Decimal("200.00")))
        self.assertNotIn("4200", lines)

    def test_liability_type_borne_by_office_is_cost_and_liability(self):
        office_type = self.make_type(
            name="رسم على المكتب",
            direction=CommissionType.Direction.OFFICE,
            nature=CommissionType.Nature.LIABILITY,
            account=self.liability_account,
            calc_method=CommissionType.CalcMethod.PERCENT,
            rate=Decimal("1"),
        )
        entry = post_commission_entry(
            company=self.company,
            entry_date=self.today,
            description="التزام على المكتب — اختبار",
            applications=[(office_type, Decimal("10000"))],
            counterpart_accounts={CommissionType.Direction.OFFICE: self.expense_account},
            branch=self.branch,
        )
        lines = self.entry_lines(entry)
        # نتحملها نحن: مدين مصروفات النقل 100 / دائن الالتزام 2320 بـ100
        self.assertEqual(lines["6100"], (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines["2320"], (Decimal("0.00"), Decimal("100.00")))

    def test_every_combination_posts_balanced_entry_on_its_account(self):
        """ست تركيبات (اتجاه × طبيعة): القيد متوازن، والطرف المدين هو من يتحمل المبلغ."""
        cases = [
            # (الاتجاه، الطبيعة، حساب النوع، حساب الطرف المقابل، حساب المدين المتوقع)
            ("CUSTOMER", "REVENUE", self.revenue_account, self.customer_account, "1100"),
            ("CUSTOMER", "LIABILITY", self.liability_account, self.customer_account, "1100"),
            ("OWNER", "REVENUE", self.revenue_account, self.owner_account, "2000"),
            ("OWNER", "LIABILITY", self.liability_account, self.owner_account, "2000"),
            ("OFFICE", "REVENUE", self.revenue_account, self.expense_account, "6100"),
            ("OFFICE", "LIABILITY", self.liability_account, self.expense_account, "6100"),
        ]
        for direction, nature, type_account, counterpart, expected_debit_code in cases:
            with self.subTest(direction=direction, nature=nature):
                typed = self.make_type(
                    name=f"تركيبة {direction} {nature}",
                    direction=direction,
                    nature=nature,
                    account=type_account,
                    calc_method=CommissionType.CalcMethod.PERCENT,
                    rate=Decimal("10"),
                )
                entry = post_commission_entry(
                    company=self.company,
                    entry_date=self.today,
                    description=f"تركيبة {direction} {nature}",
                    applications=[(typed, Decimal("1000"))],
                    counterpart_accounts={direction: counterpart},
                    branch=self.branch,
                )
                lines = list(entry.lines.select_related("account").all())
                debit = sum(line.debit for line in lines)
                credit = sum(line.credit for line in lines)
                self.assertEqual(debit, credit, f"قيد غير متوازن: {direction} {nature}")
                self.assertEqual(debit, Decimal("100.00"))
                by_code = {line.account.code: (line.debit, line.credit) for line in lines}
                self.assertEqual(by_code[expected_debit_code][0], Decimal("100.00"))
                self.assertEqual(by_code[type_account.code][1], Decimal("100.00"))

    def test_same_account_on_both_sides_is_refused_with_reason(self):
        """الطرف المقابل نفسه حساب النوع: قيد صفري — يُرفض برسالة عربية."""
        typed = self.make_type(
            name="عمولة على حسابها نفسه",
            direction="OFFICE",
            nature="REVENUE",
            account=self.revenue_account,
            calc_method=CommissionType.CalcMethod.PERCENT,
            rate=Decimal("5"),
        )
        entries_before = JournalEntry.objects.filter(company=self.company).count()
        with self.assertRaises(ValueError) as caught:
            post_commission_entry(
                company=self.company,
                entry_date=self.today,
                description="نفس الحساب",
                applications=[(typed, Decimal("1000"))],
                counterpart_accounts={"OFFICE": self.revenue_account},
                branch=self.branch,
            )
        self.assertIn("نفسه حساب العمولة", str(caught.exception))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    def test_entry_uses_the_type_account_not_a_fixed_one(self):
        """الحساب المختار في النوع هو ما يُقيَّد — وليس حسابًا محفورًا في الكود."""
        other_revenue = ChartOfAccount.objects.create(
            company=self.company, code="4299", name_ar="إيرادات عمولات نقل", kind=ChartOfAccount.Kind.REVENUE
        )
        typed = self.make_type(name="عمولة بحساب مخصص", account=other_revenue, rate=Decimal("4"))
        entry = post_commission_entry(
            company=self.company,
            entry_date=self.today,
            description="عمولة بحساب مخصص",
            applications=[(typed, Decimal("5000"))],
            counterpart_accounts={CommissionType.Direction.CUSTOMER: self.customer_account},
            branch=self.branch,
        )
        lines = self.entry_lines(entry)
        self.assertEqual(lines["4299"], (Decimal("0.00"), Decimal("200.00")))
        self.assertNotIn("4200", lines)

    def test_never_creates_accounts_and_blocks_on_missing_counterpart(self):
        office_type = self.make_type(
            name="التزام بلا طرف مقابل",
            direction=CommissionType.Direction.OFFICE,
            nature=CommissionType.Nature.LIABILITY,
            account=self.liability_account,
        )
        before = ChartOfAccount.objects.filter(company=self.company).count()
        entries_before = JournalEntry.objects.filter(company=self.company).count()
        with self.assertRaises(ValueError):
            post_commission_entry(
                company=self.company,
                entry_date=self.today,
                description="بلا حساب مقابل",
                applications=[(office_type, Decimal("10000"))],
                counterpart_accounts={},
                branch=self.branch,
            )
        self.assertEqual(ChartOfAccount.objects.filter(company=self.company).count(), before)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    def test_type_without_account_is_refused_by_schema_and_service(self):
        """نوع بلا حساب مرفوض: حفظًا في القاعدة، وفحصًا في الخدمة، بلا إنشاء حساب."""
        broken = CommissionType(
            company=self.company,
            name="نوع بلا حساب",
            calc_method=CommissionType.CalcMethod.FIXED,
            amount=Decimal("10"),
            direction=CommissionType.Direction.CUSTOMER,
            nature=CommissionType.Nature.REVENUE,
        )
        before = ChartOfAccount.objects.filter(company=self.company).count()
        with self.assertRaises(DjangoValidationError):
            broken.full_clean()
        with self.assertRaises(ValueError):
            commission_amount(broken, Decimal("1000"))
        with self.assertRaises(DjangoValidationError):
            broken.save()
        # العمود نفسه إلزامي في القاعدة: لا صف بلا حساب حتى من مسار لا يفحص.
        self.assertFalse(CommissionType._meta.get_field("account").null)
        self.assertEqual(ChartOfAccount.objects.filter(company=self.company).count(), before)
        self.assertFalse(CommissionType.objects.filter(name="نوع بلا حساب").exists())

    def test_type_from_another_company_is_refused(self):
        foreign = CommissionType.objects.create(
            company=self.other_company,
            name="عمولة شركة تانية",
            calc_method=CommissionType.CalcMethod.FIXED,
            amount=Decimal("10"),
            direction=CommissionType.Direction.CUSTOMER,
            nature=CommissionType.Nature.REVENUE,
            account=self.other_account,
        )
        with self.assertRaises(ValueError):
            post_commission_entry(
                company=self.company,
                entry_date=self.today,
                description="نوع من شركة أخرى",
                applications=[(foreign, Decimal("1000"))],
                counterpart_accounts={CommissionType.Direction.CUSTOMER: self.customer_account},
                branch=self.branch,
            )
        self.assertFalse(JournalEntry.objects.filter(company=self.company).exists())
