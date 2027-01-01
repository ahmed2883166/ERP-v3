"""أعمار الذمم وكشف حساب العميل يشملان مستخلصات المقاولات (مراجعة 2026-12-12).

كان التقريران يُبنيان من فواتير البيع وحدها، بينما المستخلص يرحّل ذممًا
على 1100 باسم عميل المشروع — فتظهر أعمار بإجمالي صفر ورصيد 1100 ليس صفرًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from contracting.models import BillingLine, BOQItem, Contract, ProgressBilling, Project
from contracting.services import approve_billing, collect_billing, release_retention, submit_billing
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from reports.services import ar_aging, partner_statement
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((l.debit for l in lines), Decimal("0"))
    credit = sum((l.credit for l in lines), Decimal("0"))
    return debit - credit


class ContractingArAgingTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(
            name="شركة مقاولات", currency_code="EGP", country="EG", prevent_self_approval=False
        )
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="con-user", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        create_fiscal_year(company, 2026)
        self.company = company
        self.branch = branch
        self.customer = Customer.objects.create(company=company, name="عميل المشروع")
        self.cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="الخزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
        )
        post_treasury_transaction(
            company=company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            counterpart_account=get_account(company, "3000"),
            created_by=self.user,
        )
        self.project = Project.objects.create(company=company, branch=branch, name="برج", client=self.customer)
        self.contract = Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="تنفيذ",
            amount=Decimal("1000000"),
            retention_rate=Decimal("5"),
        )
        self.boq = BOQItem.objects.create(
            company=company,
            project=self.project,
            code="B1",
            description="خرسانة",
            quantity=Decimal("1000"),
            unit_price=Decimal("1000"),
        )

    def _approved_billing(self, billing_date=datetime.date(2026, 2, 1), qty="300", number="BILL-T1"):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=billing_date,
            retention_rate=Decimal("5"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000")
        )
        submit_billing(billing.pk, company=self.company, actor=self.user)
        return approve_billing(billing.pk, company=self.company, actor=self.user)

    def test_aging_includes_uncollected_billing(self):
        billing = self._approved_billing()
        aging = ar_aging(self.company, datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(aging["total"]), Decimal("285000.00"))
        self.assertEqual(Decimal(aging["overdue"]), Decimal("285000.00"))
        row = aging["customers"][0]
        self.assertEqual(row["customer_id"], self.customer.pk)
        self.assertEqual(Decimal(row["over_90"]), Decimal("285000.00"))
        self.assertEqual(Decimal(aging["total"]), gl_balance(self.company, "1100"))
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)

    def test_collection_and_retention_release_match_gl(self):
        billing = self._approved_billing()
        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=datetime.date(2026, 2, 10),
            amount=Decimal("285000"),
            user=self.user,
        )
        self.assertEqual(Decimal(ar_aging(self.company, datetime.date(2026, 12, 31))["total"]), Decimal("0.00"))
        release_retention(
            billing.pk,
            Decimal("15000"),
            company=self.company,
            release_date=datetime.date(2026, 3, 1),
            actor=self.user,
        )
        aging = ar_aging(self.company, datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(aging["total"]), Decimal("15000.00"))
        self.assertEqual(Decimal(aging["total"]), gl_balance(self.company, "1100"))

    def test_aging_before_billing_date_is_zero(self):
        self._approved_billing()
        aging = ar_aging(self.company, datetime.date(2026, 1, 15))
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))

    def test_statement_matches_gl(self):
        billing = self._approved_billing()
        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=datetime.date(2026, 2, 10),
            amount=Decimal("285000"),
            user=self.user,
        )
        release_retention(
            billing.pk,
            Decimal("15000"),
            company=self.company,
            release_date=datetime.date(2026, 3, 1),
            actor=self.user,
        )
        statement = partner_statement(
            self.company,
            "customer",
            self.customer,
            datetime.date(2026, 1, 1),
            datetime.date(2026, 12, 31),
        )
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("15000.00"))
        self.assertEqual(Decimal(str(statement["closing_balance"])), gl_balance(self.company, "1100"))
        labels = [line["doc_type"] for line in statement["lines"]]
        self.assertIn("مستخلص مقاولات", labels)
        self.assertIn("تحصيل مستخلص", labels)
        self.assertIn("إفراج عن محجوز مستخلص", labels)
