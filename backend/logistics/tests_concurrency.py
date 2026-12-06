"""RISK-013: صرفان متزامنان من تأمين صاحب العربية لا يتجاوزان الرصيد."""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase

from accounting.services import get_account, seed_default_chart
from contracting.tests_concurrency import run_concurrent
from core.models import User
from core.services import create_company_with_setup
from logistics.models import InsuranceRelease, OwnerSettlement
from logistics.services import insurance_balance, release_insurance
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


class InsuranceReleaseConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_releases_reject_excess(self):
        company = create_company_with_setup(name="شركة نقل")
        seed_default_chart(company)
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
