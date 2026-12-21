"""RISK-013: صرفان متزامنان من تأمين صاحب العربية لا يتجاوزان الرصيد."""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase

from accounting.services import get_account, seed_default_chart
from contracting.tests_concurrency import run_concurrent
from core.models import User
from core.services import create_company_with_setup
from logistics.models import InsuranceRelease, OwnerClaim, OwnerSettlement
from logistics.services import approve_claim, insurance_balance, release_insurance
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


def _link_owner_accounts(company):
    """ربط حسابات بنود تصفية صاحب العربية — التسوية ترفض بلا ربط."""
    from accounting.services import accounting_settings

    row = accounting_settings(company)
    row.owner_insurance_account = get_account(company, "2320")
    row.owner_savings_account = get_account(company, "2321")
    row.withholding_tax_account = get_account(company, "2130")
    row.transport_commission_account = get_account(company, "4000")
    row.save()


class InsuranceReleaseConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_releases_reject_excess(self):
        company = create_company_with_setup(name="شركة نقل")
        seed_default_chart(company)
        # بنود تصفية صاحب العربية على مفاتيح ربط صريحة (لا كود محفور في الخدمة).
        _link_owner_accounts(company)
        activate_core_modules(company)
        activate_activity(company, "logistics")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        owner = Supplier.objects.create(company=company, name="صاحب عربية")
        cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="الصندوق",
            kind="CASH",
            account=get_account(company, "1000"),
            current_balance=Decimal("100000"),
        )
        from accounting.services import post_journal

        post_journal(
            company=company,
            entry_date=datetime.date.today(),
            description="تمويل",
            lines=[
                {"account": get_account(company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=user,
        )
        OwnerSettlement.objects.create(
            company=company,
            branch=branch,
            owner=owner,
            settlement_date=datetime.date.today(),
            withholding_total=Decimal("10000"),
            status=OwnerSettlement.Status.POSTED,
        )

        def release():
            return release_insurance(
                company=company,
                branch=branch,
                owner=Supplier.objects.get(pk=owner.pk),
                amount=Decimal("8000"),
                release_date=datetime.date.today(),
                treasury_account=cash,
                actor=user,
            ).pk

        results = run_concurrent(release)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(InsuranceRelease.objects.filter(owner=owner).count(), 1)
        self.assertEqual(insurance_balance(owner, company), Decimal("2000.00"))


class InsuranceClaimReleaseConcurrencyTests(TransactionTestCase):
    """صرف 700 واعتماد مطالبة 600 على رصيد 1000: واحد فقط يمر."""

    serialized_rollback = True

    def test_concurrent_release_and_claim_reject_excess(self):
        import threading

        company = create_company_with_setup(name="شركة نقل")
        seed_default_chart(company)
        # بنود تصفية صاحب العربية على مفاتيح ربط صريحة (لا كود محفور في الخدمة).
        _link_owner_accounts(company)
        activate_core_modules(company)
        activate_activity(company, "logistics")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        owner = Supplier.objects.create(company=company, name="صاحب عربية")
        cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="الصندوق",
            kind="CASH",
            account=get_account(company, "1000"),
            current_balance=Decimal("100000"),
        )
        from accounting.services import post_journal

        post_journal(
            company=company,
            entry_date=datetime.date.today(),
            description="تمويل",
            lines=[
                {"account": get_account(company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=user,
        )
        OwnerSettlement.objects.create(
            company=company,
            branch=branch,
            owner=owner,
            settlement_date=datetime.date.today(),
            withholding_total=Decimal("1000"),
            status=OwnerSettlement.Status.POSTED,
        )
        claim = OwnerClaim.objects.create(
            company=company,
            branch=branch,
            owner=owner,
            amount=Decimal("600"),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.INSURANCE,
            claim_date=datetime.date.today(),
        )

        def release():
            return release_insurance(
                company=company,
                branch=branch,
                owner=Supplier.objects.get(pk=owner.pk),
                amount=Decimal("700"),
                release_date=datetime.date.today(),
                treasury_account=cash,
                actor=user,
            ).pk

        ops = iter([release, lambda: approve_claim(claim.pk, company=company, actor=user).pk])
        lock = threading.Lock()

        def dispatch():
            with lock:
                op = next(ops)
            return op()

        results = run_concurrent(dispatch)
        # الخاصية المقصودة بعد M-066: المطالبة تُطبَّق جزئيًا على المتاح،
        # فقد ينجح الطرفان معًا (٧٠٠ إفراج ثم ٦٠٠ مطالبة تأخذ الـ٣٠٠ الباقية).
        # الشرط الحقيقي ليس شكل النتيجة بل ألا يصير الرصيد سالبًا أبدًا.
        self.assertIn(sorted(kind for kind, _ in results), (["err", "ok"], ["ok", "ok"]), results)
        balance = insurance_balance(owner, company)
        self.assertGreaterEqual(balance, Decimal("0"))
        self.assertIn(balance, (Decimal("0"), Decimal("300.00"), Decimal("400.00")))


class InsuranceReleaseLockTests(TransactionTestCase):
    """صرفان متزامنان 700 + 700 على رصيد 1000: واحد فقط يمر.

    يغطّي `_lock_owner` في مسار الصرف وحده: الفحص عند إنشاء المسودة لا
    يكفي (المسودة لا تستهلك الرصيد)، والحارس الحقيقي هو إعادة الفحص
    داخل معاملة الترحيل.
    """

    serialized_rollback = True

    def test_two_concurrent_releases_of_seven_hundred_on_a_thousand(self):
        company = create_company_with_setup(name="شركة نقل")
        seed_default_chart(company)
        # بنود تصفية صاحب العربية على مفاتيح ربط صريحة (لا كود محفور في الخدمة).
        _link_owner_accounts(company)
        activate_core_modules(company)
        activate_activity(company, "logistics")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        owner = Supplier.objects.create(company=company, name="صاحب عربية")
        cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="الصندوق",
            kind="CASH",
            account=get_account(company, "1000"),
            current_balance=Decimal("100000"),
        )
        from accounting.services import post_journal

        post_journal(
            company=company,
            entry_date=datetime.date.today(),
            description="تمويل",
            lines=[
                {"account": get_account(company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=user,
        )
        OwnerSettlement.objects.create(
            company=company,
            branch=branch,
            owner=owner,
            settlement_date=datetime.date.today(),
            withholding_total=Decimal("1000"),
            status=OwnerSettlement.Status.POSTED,
        )

        def release():
            return release_insurance(
                company=company,
                branch=branch,
                owner=Supplier.objects.get(pk=owner.pk),
                amount=Decimal("700"),
                release_date=datetime.date.today(),
                treasury_account=cash,
                actor=user,
            ).pk

        results = run_concurrent(release)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(InsuranceRelease.objects.filter(owner=owner).count(), 1)
        self.assertEqual(insurance_balance(owner, company), Decimal("300.00"))
