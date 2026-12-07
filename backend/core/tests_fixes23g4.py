"""fixes23 G4: حدود الشركة (11/12 + ملحقا 119/76) وعزل فروع 10 واجهات (13)."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient, APIRequestFactory

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from assets.services import resolve_asset_accounts
from cheques.models import Cheque
from cheques.services import _validate_invoice_link
from contracting.models import Project
from contracting.serializers import ContractSerializer
from core.models import Branch, User
from core.services import create_company_with_setup
from core.tests_branch_scoping import make_company
from hr.models import Employee
from medical.models import Patient
from medical.serializers import AppointmentSerializer
from medical.services import create_visit
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice
from warehouses.models import Warehouse
from warehouses.serializers import WarehouseTransferSerializer


class CompanyBoundaryFixes23g4Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(self.other)
        self.other_branch = self.other.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        request = APIRequestFactory().get("/")
        request.user = self.admin
        self.context = {"request": request}

    def test_appointment_patient_other_company_refused(self):
        patient = Patient.objects.create(company=self.other, name="مريض آخر")
        doctor = Employee.objects.create(
            company=self.company, branch=self.branch, code="D1", full_name_ar="طبيب", hire_date=self.today
        )
        serializer = AppointmentSerializer(
            data={
                "patient": patient.pk,
                "doctor": doctor.pk,
                "appointment_date": "2026-12-10T10:00:00Z",
                "duration_minutes": 30,
            },
            context=self.context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("patient", serializer.errors)

    def test_contract_project_other_company_refused(self):
        project = Project.objects.create(company=self.other, name="مشروع آخر")
        serializer = ContractSerializer(
            data={"project": project.pk, "number": "C1", "title": "عقد", "amount": "1000"},
            context=self.context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("project", serializer.errors)

    def test_warehouse_transfer_other_company_warehouse_refused(self):
        own = Warehouse.objects.create(company=self.company, branch=self.branch, code="W1", name="مخزننا")
        foreign = Warehouse.objects.create(company=self.other, branch=self.other_branch, code="W2", name="مخزن آخر")
        serializer = WarehouseTransferSerializer(
            data={
                "from_warehouse": own.pk,
                "to_warehouse": foreign.pk,
                "transfer_date": str(self.today),
                "lines": [],
            },
            context=self.context,
        )
        self.assertFalse(serializer.is_valid())

    def test_warehouse_transfer_between_own_branches_allowed(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        own = Warehouse.objects.create(company=self.company, branch=self.branch, code="W1", name="مخزننا")
        own2 = Warehouse.objects.create(company=self.company, branch=branch2, code="W2", name="مخزن الفرع الثاني")
        serializer = WarehouseTransferSerializer(
            data={
                "branch": self.branch.pk,
                "from_warehouse": own.pk,
                "to_warehouse": own2.pk,
                "transfer_date": str(self.today),
                "lines": [],
            },
            context=self.context,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_cheque_invoice_link_other_company_refused(self):
        customer = create_customer_with_opening(company=self.other, name="عميل آخر", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.other,
            branch=self.other_branch,
            customer=customer,
            number="INV-OTHER",
            invoice_date=self.today,
        )
        with self.assertRaises(ValueError):
            _validate_invoice_link(Cheque.Kind.RECEIVED, invoice.pk, company=self.company)
        # نفس الفاتورة لشركتها تمر.
        _validate_invoice_link(Cheque.Kind.RECEIVED, invoice.pk, company=self.other)

    def test_create_visit_patient_other_company_refused(self):
        patient = Patient.objects.create(company=self.other, name="مريض آخر")
        doctor = Employee.objects.create(
            company=self.company, branch=self.branch, code="D1", full_name_ar="طبيب", hire_date=self.today
        )
        with self.assertRaises(ValueError):
            create_visit(
                company=self.company,
                branch=self.branch,
                patient=patient,
                doctor=doctor,
                visit_date=self.today,
            )

    def test_resolve_asset_accounts_other_company_account_refused(self):
        foreign_account = get_account(self.other, "1400")
        with self.assertRaises(ValueError):
            resolve_asset_accounts(self.company, explicit={"asset_account": foreign_account})
        accounts = resolve_asset_accounts(self.company)
        self.assertTrue(all(a.company_id == self.company.pk for a in accounts.values()))


class BranchIsolationFixes23g4Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.today = datetime.date.today()
        JournalEntry.objects.create(company=self.company, branch=self.branch, number="JE-OWN", entry_date=self.today)
        JournalEntry.objects.create(company=self.company, branch=self.branch2, number="JE-OTHER", entry_date=self.today)
        JournalEntry.objects.create(company=self.company, branch=None, number="JE-NONE", entry_date=self.today)
        roles = seed_default_roles(self.company)
        self.limited = User.objects.create_user(
            username="branch_acc23",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, roles["accountant"], self.company, self.branch)
        self.other_user = User.objects.create_user(
            username="branch2_user23",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch2,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_journal_entries_scoped_to_user_branch(self):
        resp = self.client.get("/api/accounting/journals/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        numbers = {row["number"] for row in resp.data["results"]}
        # فرعه + بلا فرع (قديم)، لا فرع آخر.
        self.assertEqual(numbers, {"JE-OWN", "JE-NONE"})

    def test_users_scoped_to_user_branch(self):
        resp = self.client.get("/api/core/users/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        usernames = {row["username"] for row in rows}
        self.assertNotIn("branch2_user23", usernames)
        self.assertIn("branch_acc23", usernames)

    def test_ten_viewsets_carry_branch_mixin(self):
        from accounting.views import JournalEntryViewSet
        from assets.views import AssetPhysicalInventoryViewSet
        from contracting.views import (
            BillingCollectionViewSet,
            DirectExpenseViewSet,
            SubcontractorPaymentViewSet,
        )
        from core.permissions import BranchScopedMixin
        from core.views import UserViewSet
        from medical.views import VisitInvoiceViewSet, VisitViewSet
        from purchasing.views import SupplierPaymentViewSet
        from retail.views import PosSessionViewSet

        for viewset in (
            JournalEntryViewSet,
            SupplierPaymentViewSet,
            SubcontractorPaymentViewSet,
            BillingCollectionViewSet,
            DirectExpenseViewSet,
            VisitViewSet,
            VisitInvoiceViewSet,
            AssetPhysicalInventoryViewSet,
            PosSessionViewSet,
            UserViewSet,
        ):
            self.assertTrue(issubclass(viewset, BranchScopedMixin), viewset.__name__)

    def test_mixin_covers_appendix_serializers(self):
        # عينة من ملحق 119: كل مسلسل يحمل المزيج.
        from core.serializers import CompanyScopedRelatedFieldsMixin
        from medical.serializers import VisitSerializer
        from retail.serializers import SalesInvoiceLineSerializer
        from treasury.serializers import TreasuryTransferSerializer

        for serializer in (VisitSerializer, SalesInvoiceLineSerializer, TreasuryTransferSerializer):
            self.assertTrue(issubclass(serializer, CompanyScopedRelatedFieldsMixin), serializer.__name__)
