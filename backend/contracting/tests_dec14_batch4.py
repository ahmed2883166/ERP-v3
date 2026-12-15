"""دفعة ١٤ ديسمبر — مقاولات: صرف مواد متتبعة (تشغيلة/سيريال).

القاعدة: صرفية المواد تمرّ على مسار التتبع نفسه الذي يمرّ عليه البيع:
لا صرف من تشغيلة منتهية، ولا سيريال يبقى «متاحًا» بعد خروجه للمشروع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, ProductSerial
from retail.tracking import create_serials

from .models import (
    Contract,
    MaterialIssue,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorContract,
    SubcontractorRetentionRelease,
)
from .services import post_material_issue


class MaterialIssueTrackedStockTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة صرف المواد")
        from accounting.services import seed_default_chart

        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company, self.branch, self.user = company, branch, user
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        self.customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=company,
            branch=branch,
            name="مشروع",
            client=self.customer,
            status=Project.Status.ACTIVE,
        )
        Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )

    def _product(self, mode):
        product = Product.objects.create(
            company=self.company,
            name="حديد",
            sku=f"ST-{mode}",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tracking_mode=mode,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id=f"recv-{mode}",
        )
        return product

    def _issue(self, product, qty="2"):
        return MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=Decimal(qty),
            issue_date=timezone.localdate(),
        )

    def test_issue_never_takes_from_expired_batch(self):
        product = self._product(Product.TrackingMode.BATCH)
        expired = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="OLD",
            expiry_date=timezone.localdate() - datetime.timedelta(days=10),
            quantity=Decimal("5"),
        )
        valid = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="NEW",
            expiry_date=timezone.localdate() + datetime.timedelta(days=200),
            quantity=Decimal("5"),
        )
        post_material_issue(self._issue(product).pk, company=self.company, actor=self.user)
        expired.refresh_from_db()
        valid.refresh_from_db()
        self.assertEqual(expired.quantity, Decimal("5"), "الصرف أخذ من تشغيلة منتهية")
        self.assertEqual(valid.quantity, Decimal("3"))

    def test_issue_marks_serials_sold(self):
        product = self._product(Product.TrackingMode.SERIAL)
        create_serials(company=self.company, branch=self.branch, product=product, serial_numbers=["A-1", "A-2", "A-3"])
        post_material_issue(self._issue(product).pk, company=self.company, actor=self.user)
        self.assertEqual(
            ProductSerial.objects.filter(product=product, status=ProductSerial.Status.SOLD).count(),
            2,
        )
        self.assertEqual(
            ProductSerial.objects.filter(product=product, status=ProductSerial.Status.AVAILABLE).count(),
            1,
        )


class SubcontractorRetentionReleaseApiTests(TestCase):
    """صرف محجوز ضمان مقاول الباطن له API (كان غائبًا فبقي المحجوز عالقًا)."""

    def setUp(self):
        from accounting.services import seed_default_chart
        from partners.services import create_supplier_with_opening
        from treasury.models import TreasuryAccount

        company = create_company_with_setup(name="شركة المحجوز")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company, self.branch, self.user = company, branch, user
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        supplier = create_supplier_with_opening(company=company, name="مورّد", opening_balance=0)
        self.project = Project.objects.create(
            company=company, branch=branch, name="مشروع", client=customer, status=Project.Status.ACTIVE
        )
        self.contract = SubcontractorContract.objects.create(
            company=company,
            subcontractor=Subcontractor.objects.create(company=company, name="مقاول", supplier=supplier),
            project=self.project,
            number="SC-1",
            title="أعمال",
            amount=Decimal("50000"),
            retention_rate=Decimal("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        from accounting.services import post_journal

        post_journal(
            company=company,
            entry_date=timezone.localdate(),
            description="رصيد افتتاحي للصندوق",
            lines=[
                {"account": get_account(company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(company, "3100"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            source_type="opening_balance",
        )
        self.cash = TreasuryAccount.objects.create(
            company=company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
            current_balance=Decimal("100000"),
        )

    def _certify(self, amount="10000"):
        from .services import approve_subcontractor_certificate, create_subcontractor_certificate

        approver = User.objects.create_user(
            username="approver", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        from permissions.services import assign_role as _assign
        from permissions.services import seed_default_roles as _roles

        _assign(approver, _roles(self.company)["accountant"], self.company, self.branch)
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=timezone.localdate(),
            amount=Decimal(amount),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=approver)
        return certificate

    def test_release_endpoint_pays_held_retention(self):
        self._certify()
        resp = self.client.post(
            "/api/contracting/subcontractor-retention-releases/",
            {
                "contract": self.contract.pk,
                "treasury_account": self.cash.pk,
                "release_date": str(timezone.localdate()),
                "amount": "1000",
                "notes": "انتهاء فترة الضمان",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["amount"], "1000.00")
        self.assertTrue(SubcontractorRetentionRelease.objects.filter(contract=self.contract).exists())

    def test_release_above_held_amount_refused(self):
        self._certify()
        resp = self.client.post(
            "/api/contracting/subcontractor-retention-releases/",
            {
                "contract": self.contract.pk,
                "treasury_account": self.cash.pk,
                "release_date": str(timezone.localdate()),
                "amount": "999999",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(SubcontractorRetentionRelease.objects.filter(contract=self.contract).exists())


class ContractAmountBelowApprovedTests(TestCase):
    """تخفيض قيمة العقد تحت المعتمد من المستخلصات مرفوض."""

    def setUp(self):
        from accounting.services import seed_default_chart
        from partners.services import create_customer_with_opening
        from rest_framework.test import APIClient

        company = create_company_with_setup(name="شركة العقد")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin-ctr", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        self.company, self.branch = company, branch
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=company, branch=branch, name="مشروع", client=customer, status=Project.Status.ACTIVE
        )
        self.contract = Contract.objects.create(
            company=company,
            project=self.project,
            number="C-AMT",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("10"),
            status=Contract.Status.ACTIVE,
        )
        ProgressBilling.objects.create(
            company=company,
            project=self.project,
            contract=self.contract,
            number="PB-AMT",
            billing_date=timezone.localdate(),
            retention_rate=Decimal("10"),
            amount=Decimal("40000"),
            net_amount=Decimal("36000"),
            status=ProgressBilling.Status.APPROVED,
        )

    def test_amount_cannot_drop_below_approved_billing(self):
        resp = self.client.patch(f"/api/contracting/contracts/{self.contract.pk}/", {"amount": "30000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal("100000"))

    def test_amount_above_approved_is_refused_after_posted_billing(self):
        # قرار دفعة 12: العقد الذي عليه مستخلصات مرحّلة تُجمَّد قيمته ونسبته
        # ومشروعه — رفع القيمة كذلك يغيّر سقف أرقام رُحّلت بالفعل.
        resp = self.client.patch(f"/api/contracting/contracts/{self.contract.pk}/", {"amount": "120000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستخلصات مرحّلة", resp.content.decode())
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal("100000"))
