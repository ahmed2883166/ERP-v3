"""دفعة ٢ أنشطة: العالي المتبقي (مقاولات ٣/٤/٥، طبي M3، مطاعم ٢/٥، سيارات ٤/٥/٦/٧)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.closing import pre_close_check
from accounting.models import AccountingSettings
from accounting.services import get_account
from contracting.models import (
    BOQItem,
    BillingLine,
    Contract,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorContract,
)
from contracting.serializers import ProgressBillingSerializer
from contracting.services import approve_billing, approve_subcontractor_certificate, create_subcontractor_certificate
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from partners.models import Customer
from partners.services import create_customer_with_opening
from tax.services import withholding_tax_report

D = Decimal
YEAR = 2026


def gl(company, code):
    from accounting.services import effective_journal_lines

    rows = effective_journal_lines(company).filter(account__code=code)
    return (sum((r.debit for r in rows), D("0")) - sum((r.credit for r in rows), D("0"))).quantize(D("0.01"))


class ContractingFix2Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.fy = create_fiscal_year(self.company, YEAR)
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع",
            client=self.customer,
            status=Project.Status.ACTIVE,
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد",
            amount=D("1000000"),
            retention_rate=D("10"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="1",
            description="بند",
            quantity=D("10"),
            unit_price=D("20000"),
        )

    def _billing(self, **kw):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=datetime.date(YEAR, 5, 10),
            retention_rate=D("10"),
            tax_rate=D("14"),
            created_by=self.user,
            **kw,
        )
        BillingLine.objects.create(billing=billing, boq_item=self.boq, executed_quantity=D("10"), unit_price=D("20000"))
        return billing

    def test_completed_project_rejects_billing(self):
        billing = self._billing()
        self.project.status = Project.Status.COMPLETED
        self.project.save(update_fields=["status"])
        with self.assertRaisesMessage(ValueError, "مكتمل"):
            approve_billing(billing.pk, company=self.company, actor=self.approver)

    def test_retention_above_contract_rejected_and_serializer_inherits(self):
        billing = self._billing()
        billing.retention_rate = D("50")
        billing.save(update_fields=["retention_rate"])
        with self.assertRaisesMessage(ValueError, "تخالف نسبة العقد"):
            approve_billing(billing.pk, company=self.company, actor=self.approver)
        serializer = ProgressBillingSerializer(
            data={"project": self.project.pk, "contract": self.contract.pk, "billing_date": "2026-06-01"}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["retention_rate"], D("10.00"))

    def test_billing_wht_posts_1140_and_tax_report_includes_billing_and_certificate(self):
        billing = approve_billing(self._billing(wht_rate=D("3")).pk, company=self.company, actor=self.approver)
        # منفَّذ 200,000 + VAT 28,000 − محجوز 20,000 − خصم منبع 6,000 = 202,000
        self.assertEqual(billing.wht_amount, D("6000.00"))
        self.assertEqual(billing.net_amount, D("202000.00"))
        self.assertEqual(billing.tax_total, D("28000.00"))
        self.assertEqual(gl(self.company, "1140"), D("6000.00"))
        self.assertEqual(gl(self.company, "1100"), D("202000.00"))

        # الصف موجود من seed_default_chart — نحدّث الربط بدل إنشاء صف ثانٍ.
        _settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        _settings.input_vat_account = get_account(self.company, "1200")
        _settings.withholding_tax_account = get_account(self.company, "2130")
        _settings.save(update_fields=["input_vat_account", "withholding_tax_account"])
        sub = Subcontractor.objects.create(company=self.company, name="باطن")
        sub_contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            title="باطن",
            amount=D("500000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        cert = create_subcontractor_certificate(
            company=self.company,
            contract=sub_contract,
            certificate_date=datetime.date(YEAR, 5, 11),
            amount=D("100000"),
            withholding_rate=D("3"),
            user=self.user,
        )
        approve_subcontractor_certificate(cert.pk, company=self.company, actor=self.approver)
        report = withholding_tax_report(self.company, datetime.date(YEAR, 1, 1), datetime.date(YEAR, 12, 31))
        self.assertEqual(report["totals"]["customer_wht"], "6000.00")
        self.assertEqual(report["totals"]["supplier_wht"], "3000.00")
        self.assertTrue(any(r.get("subcontractor_id") == sub.pk for r in report["suppliers"]))


class ClosingAndPartnersFix2Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.fy = create_fiscal_year(self.company, YEAR)

    def test_partner_opening_nonzero_defaults_to_fiscal_year_start(self):
        from accounting.models import JournalEntry

        customer = create_customer_with_opening(company=self.company, name="قديم", opening_balance=D("5000"))
        entry = JournalEntry.objects.get(
            company=self.company, source_type="customer_opening", source_id=str(customer.pk)
        )
        # بداية السنة المالية للشركة (كانت ٢٠٢٦ ثابتة، وصارت تتبع ساعة التشغيل).
        from core.models import FiscalYear

        from core.clock import today as clock_today

        today = clock_today()
        fy_start = (
            FiscalYear.objects.filter(company=self.company, start_date__lte=today, end_date__gte=today)
            .order_by("start_date")
            .first()
            .start_date
        )
        self.assertEqual(entry.entry_date, fy_start)

    def test_closing_blockers_medical_restaurant_cars(self):
        from cartrade.models import Vehicle, VehicleExpense
        from medical.models import Patient, Visit, VisitInvoice
        from partners.models import Supplier
        from procurement.models import LandedCostDocument
        from purchasing.models import PurchaseInvoice
        from restaurant.models import RestaurantOrder
        from retail.models import Product

        from hr.models import Employee

        patient = Patient.objects.create(company=self.company, name="مريض")
        doctor = Employee.objects.create(
            company=self.company,
            code="DOC-1",
            full_name_ar="د. طبيب",
            branch=self.branch,
            hire_date=datetime.date(YEAR, 1, 1),
        )
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=patient,
            doctor=doctor,
            visit_date=datetime.date(YEAR, 12, 28),
            status=Visit.Status.OPEN,
        )
        VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=datetime.date(YEAR + 1, 1, 5),
            status=VisitInvoice.Status.DRAFT,
            total_amount=D("3000"),
        )
        order = RestaurantOrder.objects.create(
            company=self.company,
            branch=self.branch,
            table_number="1",
            status=RestaurantOrder.Status.SERVED,
            total_amount=D("2500"),
        )
        RestaurantOrder.objects.filter(pk=order.pk).update(
            created_at=timezone.make_aware(datetime.datetime(YEAR, 12, 20, 12, 0))
        )
        supplier = Supplier.objects.create(company=self.company, name="مورد")
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=datetime.date(YEAR, 12, 1),
        )
        LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=supplier,
            document_date=datetime.date(YEAR, 12, 15),
            total_amount=D("50000"),
        )
        product = Product.objects.create(
            company=self.company, name="سيارة", sku="CAR1", tracking_mode=Product.TrackingMode.SERIAL
        )
        vehicle = Vehicle.objects.create(
            company=self.company, branch=self.branch, product=product, chassis_number="CH1", make="x"
        )
        VehicleExpense.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=vehicle,
            amount=D("50000"),
            expense_date=datetime.date(YEAR, 12, 15),
        )
        kinds = {b["kind"] for b in pre_close_check(self.company, self.fy)}
        self.assertTrue(
            {"visit_invoices", "restaurant_unpaid_orders", "landed_cost_drafts", "vehicle_expense_drafts"} <= kinds,
            kinds,
        )


class RestaurantPlatformFix2Tests(TestCase):
    def test_platform_commission_nets_bank_and_return_reverses_it(self):
        from restaurant.models import RestaurantOrder
        from restaurant.services import post_restaurant_order, return_restaurant_order
        from restaurant.tests import make_company as make_restaurant_company
        from treasury.models import TreasuryAccount

        company, branch, user = make_restaurant_company()
        create_fiscal_year(company, YEAR)
        bank = TreasuryAccount.objects.create(
            company=company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(company, "1010"),
            branch=branch,
        )
        order = RestaurantOrder.objects.create(
            company=company,
            branch=branch,
            table_number="9",
            status=RestaurantOrder.Status.PAID,
            total_amount=D("1140"),
            payment_method=RestaurantOrder.PaymentMethod.PLATFORM,
            commission_amount=D("171"),
        )
        # بلا بنود: الإجمالي قبل الضريبة 1140 (طلب قديم) — العمولة هي محل الفحص.
        post_restaurant_order(order, user=user)
        bank.refresh_from_db()
        self.assertEqual(bank.current_balance, D("969.00"))
        self.assertEqual(gl(company, "6010"), D("171.00"))
        self.assertEqual(gl(company, "4000"), D("-1140.00"))
        return_restaurant_order(order, reason="مرتجع", user=user)
        bank.refresh_from_db()
        self.assertEqual(bank.current_balance, D("0.00"))
        self.assertEqual(gl(company, "6010"), D("0.00"))


class CarsFix2Tests(TestCase):
    def setUp(self):
        from accounting.services import seed_default_chart
        from core.models import User
        from core.services import create_company_with_setup
        from core.testing import unique_company_name
        from modules.services import activate_core_modules
        from permissions.services import assign_role, seed_default_roles
        from retail.models import Product
        from tax.models import TaxCode
        from treasury.models import TreasuryAccount

        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin2", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, YEAR)
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.product = Product.objects.create(
            company=self.company, name="كورولا", sku="COR2", tracking_mode=Product.TrackingMode.SERIAL
        )
        self.tax = TaxCode.objects.create(company=self.company, code="VAT14", name="قيمة مضافة", rate=D("14"))
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )

    def test_opening_vehicle_sells_from_module_and_nrv_per_serial(self):
        from cartrade.models import Vehicle
        from cartrade.services import create_vehicle, sell_vehicle
        from retail.models import InventoryValuationAssessment, ProductSerial, StockCostLayer
        from retail.services import create_opening_stock, post_nrv_assessment

        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=D("2"),
            unit_cost=D("800000"),
            opening_date=datetime.date(YEAR, 1, 1),
            serial_numbers=["GOOD", "BAD"],
            created_by=self.user,
        )
        bad = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number="BAD",
            make="تويوتا",
            user=self.user,
        )
        self.assertEqual(bad.purchase_cost, D("800000"))
        serial_bad = ProductSerial.objects.get(company=self.company, serial_number="BAD")
        assessment = InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            serial=serial_bad,
            assessment_date=datetime.date(YEAR, 6, 1),
            nrv_per_unit=D("400000"),
        )
        post_nrv_assessment(assessment, created_by=self.user)
        layers = {
            layer.serial.serial_number: layer.unit_cost
            for layer in StockCostLayer.objects.filter(company=self.company, product=self.product, quantity__gt=0)
        }
        self.assertEqual(layers["BAD"], D("400000.0000"))
        self.assertEqual(layers["GOOD"], D("800000.0000"))
        sold = sell_vehicle(
            bad,
            customer=self.customer,
            sale_price=D("500000"),
            sale_date=datetime.date(YEAR, 6, 2),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        self.assertEqual(sold.status, Vehicle.Status.SOLD)
        sold.sale_invoice_line.refresh_from_db()
        self.assertEqual(sold.sale_invoice_line.cogs_amount, D("400000.00"))
