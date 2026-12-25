"""دفعة ٣ — بنود متوسطة الأنشطة (78617e94).

T-03/T-04، مقاولات ١٤ + NC-1، خدمي ٦/١٠، طبي M3/M5/N2،
مطاعم ٨، سيارات ٩ (NCAR-1)، خارجي FT-8.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check, pre_close_notices
from accounting.services import get_account
from accounting.tests import make_company
from core.services import create_fiscal_year
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount, TreasuryTransaction

D = Decimal
DEC28 = datetime.date(2025, 12, 28)


class Fix3Base(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.fy25 = create_fiscal_year(self.company, 2025)
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("1000000"),
        )

    def kinds(self, rows):
        return {r["kind"] for r in rows}


class ClosingMediumTests(Fix3Base):
    def test_m3_draft_visit_invoice_dated_january_blocks_december_close(self):
        from hr.models import Employee
        from medical.models import Patient, Visit, VisitInvoice

        patient = Patient.objects.create(company=self.company, name="مريض")
        doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="DR1",
            full_name_ar="طبيب",
            hire_date=datetime.date(2024, 1, 1),
        )
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=patient,
            doctor=doctor,
            visit_date=DEC28,
            status=Visit.Status.OPEN,
        )
        VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=datetime.date(2026, 1, 5),
            status=VisitInvoice.Status.DRAFT,
            total_amount=D("3000"),
        )
        blockers = pre_close_check(self.company, self.fy25)
        self.assertIn("visit_invoices", self.kinds(blockers))

    def test_s6_done_uninvoiced_service_order_blocks(self):
        from services.models import ServiceOrder

        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="صيانة",
            status=ServiceOrder.Status.DONE,
            amount=D("7000"),
            completed_date=datetime.date(2025, 12, 20),
        )
        blockers = pre_close_check(self.company, self.fy25)
        self.assertIn("service_orders_done_uninvoiced", self.kinds(blockers))

    def test_ft8_customs_draft_blocks_and_in_transit_warns(self):
        from foreigntrade.models import CustomsDeclaration, Shipment

        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            status=Shipment.Status.IN_TRANSIT,
            shipping_date=datetime.date(2025, 12, 1),
        )
        CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_date=datetime.date(2025, 12, 15),
            duty_amount=D("5000"),
            status=CustomsDeclaration.Status.DRAFT,
        )
        self.assertIn("customs_declaration_drafts", self.kinds(pre_close_check(self.company, self.fy25)))
        self.assertIn(
            "foreigntrade_shipments_in_transit",
            self.kinds(pre_close_notices(self.company, self.fy25)),
        )

    def test_t03_delivered_uninvoiced_and_open_custody_warn_not_block(self):
        from logistics.models import Driver, DriverCustody, Waybill

        Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.customer,
            owner=self.supplier,
            status=Waybill.Status.DELIVERED,
            delivery_date=DEC28,
            client_price=D("80000"),
        )
        driver = Driver.objects.create(company=self.company, branch=self.branch, name="سائق", owner=self.supplier)
        DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            driver=driver,
            owner=self.supplier,
            amount=D("2000"),
            amount_recovered=D("500"),
            custody_date=DEC28,
            treasury_account=self.treasury,
            status=DriverCustody.Status.PARTIAL,
        )
        notices = pre_close_notices(self.company, self.fy25)
        self.assertIn("logistics_delivered_uninvoiced", self.kinds(notices))
        self.assertIn("logistics_driver_custodies_open", self.kinds(notices))
        blockers = pre_close_check(self.company, self.fy25)
        self.assertNotIn("logistics_delivered_uninvoiced", self.kinds(blockers))


class ContractingMediumTests(Fix3Base):
    def test_c14_addition_on_cash_and_deduction_on_equity_refused(self):
        from contracting.services import assert_billing_adjustment_account

        with self.assertRaises(ValueError):
            assert_billing_adjustment_account(get_account(self.company, "1000"), kind="ADDITION")
        with self.assertRaises(ValueError):
            assert_billing_adjustment_account(get_account(self.company, "3200"), kind="DEDUCTION")
        # مشروع: إضافة إيراد، خصم مصروف، خصم منبع 1140
        assert_billing_adjustment_account(get_account(self.company, "4200"), kind="ADDITION")
        assert_billing_adjustment_account(get_account(self.company, "6100"), kind="DEDUCTION")
        assert_billing_adjustment_account(get_account(self.company, "1140"), kind="DEDUCTION")

    def test_nc1_advance_received_after_billing_not_recovered(self):
        from contracting.models import Contract, ContractAdvance, ProgressBilling, Project
        from contracting.services import _recover_contract_advances

        project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع",
            client=self.customer,
            budget=D("1000000"),
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            title="عقد",
            amount=D("1000000"),
            status=Contract.Status.ACTIVE,
        )
        ContractAdvance.objects.create(
            company=self.company,
            contract=contract,
            amount=D("100000"),
            recovery_rate=D("10"),
            treasury_account=self.treasury,
            advance_date=datetime.date(2026, 12, 1),
            status=ContractAdvance.Status.POSTED,
        )
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=contract,
            billing_date=datetime.date(2026, 1, 15),
        )
        recoveries, _ = _recover_contract_advances(
            billing, executed=D("200000"), gross=D("200000"), net=D("180000"), retention=D("20000")
        )
        self.assertEqual(recoveries, [])


class LogisticsMediumTests(Fix3Base):
    def test_t04_recovered_custody_without_live_deduction_does_not_block_reverse_delivery(self):
        from logistics.models import Driver, DriverCustody, Waybill
        from logistics.services import reverse_waybill_delivery

        waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.customer,
            owner=self.supplier,
            status=Waybill.Status.DELIVERED,
            delivery_date=datetime.date.today(),
            client_price=D("10000"),
        )
        driver = Driver.objects.create(company=self.company, branch=self.branch, name="سائق", owner=self.supplier)
        DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            waybill=waybill,
            driver=driver,
            owner=self.supplier,
            amount=D("2000"),
            amount_recovered=D("200"),
            custody_date=datetime.date.today(),
            treasury_account=self.treasury,
            status=DriverCustody.Status.PARTIAL,
        )
        result = reverse_waybill_delivery(waybill.pk, company=self.company, reason="تسليم مكرر بالخطأ", actor=self.user)
        self.assertEqual(result.status, Waybill.Status.IN_TRANSIT)


class MedicalMediumTests(Fix3Base):
    def _opening(self, amount="3000", as_of=None):
        from medical.models import Patient
        from medical.services import create_insurance_opening_receivable

        patient = Patient.objects.create(company=self.company, name="مريض")
        return create_insurance_opening_receivable(
            company=self.company,
            branch=self.branch,
            patient=patient,
            insurance_company="تأمين أ",
            amount=D(amount),
            as_of_date=as_of or datetime.date.today(),
            actor=self.user,
        )

    def test_n2_same_receivable_different_date_refused(self):
        self._opening(as_of=datetime.date.today() - datetime.timedelta(days=1))
        from medical.models import Patient
        from medical.services import create_insurance_opening_receivable

        patient = Patient.objects.first()
        with self.assertRaises(ValueError):
            create_insurance_opening_receivable(
                company=self.company,
                branch=self.branch,
                patient=patient,
                insurance_company="تأمين أ",
                amount=D("3000"),
                as_of_date=datetime.date.today(),
                actor=self.user,
            )

    def test_m5_collect_opening_receivable_partial_then_settled(self):
        from medical.models import InsuranceOpeningReceivable
        from medical.services import collect_insurance_opening_receivable

        row = self._opening()
        row = collect_insurance_opening_receivable(
            row.pk,
            company=self.company,
            treasury_account=self.treasury,
            amount=D("1000"),
            actor=self.user,
        )
        self.assertEqual(row.status, InsuranceOpeningReceivable.Status.PARTIALLY_COLLECTED)
        self.assertEqual(row.remaining_amount, D("2000.00"))
        with self.assertRaises(ValueError):
            collect_insurance_opening_receivable(
                row.pk,
                company=self.company,
                treasury_account=self.treasury,
                amount=D("2001"),
                actor=self.user,
            )
        row = collect_insurance_opening_receivable(
            row.pk,
            company=self.company,
            treasury_account=self.treasury,
            amount=D("2000"),
            actor=self.user,
        )
        self.assertEqual(row.status, InsuranceOpeningReceivable.Status.SETTLED)


class ServicesMediumTests(Fix3Base):
    def test_s10_recognition_splits_vat(self):
        from retail.services import create_customer_advance, recognize_customer_advance

        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=D("11400"),
            advance_date=datetime.date.today(),
            created_by=self.user,
        )
        recognition = recognize_customer_advance(advance, amount=D("11400"), tax_rate=D("14"), created_by=self.user)
        lines = {
            line.account.code: (line.debit, line.credit)
            for line in recognition.journal_entry.lines.select_related("account")
        }
        self.assertEqual(lines["4000"], (D("0.00"), D("10000.00")))
        self.assertEqual(lines["2100"], (D("0.00"), D("1400.00")))

    def test_s9_contract_wht_rate_inherited_by_cycle_invoice(self):
        from services.models import ServiceContract
        from services.services import generate_billing_cycle

        today = datetime.date.today()
        start = today.replace(day=1)
        contract = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد صيانة",
            start_date=start,
            billing_mode=ServiceContract.BillingMode.MONTHLY,
            price=D("10000"),
            tax_rate=D("14"),
            wht_rate=D("3"),
            status=ServiceContract.Status.ACTIVE,
        )
        cycle, created = generate_billing_cycle(contract.pk, period_day=today, actor=self.user)
        self.assertTrue(created)
        self.assertEqual(cycle.sales_invoice.wht_rate, D("3.00"))


class RestaurantMediumTests(Fix3Base):
    def test_r8_cancelled_order_tax_in_payment_month_and_negative_in_cancel_month(self):
        from reports.services import _sales_tax_monthly
        from restaurant.models import RestaurantOrder

        from accounting.services import post_journal

        create_fiscal_year(self.company, 2026)

        def txn(day, kind, lines):
            entry = post_journal(
                company=self.company,
                entry_date=day,
                description="طلب مطعم R8",
                lines=[{"account": code, "debit": D(debit), "credit": D(credit)} for code, debit, credit in lines],
                branch=self.branch,
                confirm_negative_treasury=True,
                confirm_budget_overrun=True,
            )
            return TreasuryTransaction.objects.create(
                company=self.company,
                treasury_account=self.treasury,
                kind=kind,
                amount=D("11400"),
                transaction_date=day,
                counterpart_account=get_account(self.company, "4000"),
                journal_entry=entry,
            )

        RestaurantOrder.objects.create(
            company=self.company,
            branch=self.branch,
            table_number="1",
            status=RestaurantOrder.Status.CANCELLED,
            subtotal=D("10000"),
            tax_total=D("1400"),
            total_amount=D("11400"),
            treasury_transaction=txn(
                datetime.date(2026, 1, 10),
                TreasuryTransaction.Kind.RECEIPT,
                [("1000", "11400", "0"), ("4000", "0", "10000"), ("2100", "0", "1400")],
            ),
            cancellation_transaction=txn(
                datetime.date(2026, 2, 3),
                TreasuryTransaction.Kind.PAYMENT,
                [("4000", "10000", "0"), ("2100", "1400", "0"), ("1000", "0", "11400")],
            ),
            cancelled_at=datetime.datetime(2026, 2, 3, tzinfo=datetime.timezone.utc),
        )
        monthly = {
            row["month"]: row["output_tax"]
            for row in _sales_tax_monthly(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 2, 28))
        }
        # التقرير يعيد المبالغ نصوصًا — المقارنة رقمية لا نوعية.
        self.assertEqual(D(str(monthly["2026-01"])), D("1400.00"))
        self.assertEqual(D(str(monthly["2026-02"])), D("-1400.00"))


class CarMediumTests(Fix3Base):
    def test_ncar1_return_releases_vehicle(self):
        from cartrade.models import Vehicle
        from cartrade.services import release_vehicles_on_sales_return
        from retail.models import Product, SalesInvoice, SalesReturn, SalesReturnLine

        product = Product.objects.create(company=self.company, name="سيارة", tracking_mode=Product.TrackingMode.SERIAL)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            status=SalesInvoice.Status.POSTED,
        )
        from retail.models import SalesInvoiceLine

        inv_line = SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=D("1"), unit_price=D("1000000")
        )
        vehicle = Vehicle.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            chassis_number="CH-1",
            make="مرسيدس",
            status=Vehicle.Status.SOLD,
            sale_invoice_line=inv_line,
        )
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date.today(),
            status=SalesReturn.Status.POSTED,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            invoice_line=inv_line,
            product=product,
            quantity=D("1"),
            unit_price=D("1000000"),
            serial_numbers=["CH-1"],
        )
        released = release_vehicles_on_sales_return(sales_return)
        vehicle.refresh_from_db()
        self.assertEqual(released, [vehicle.pk])
        self.assertEqual(vehicle.status, Vehicle.Status.AVAILABLE)
        self.assertIsNone(vehicle.sale_invoice_line_id)


class ContractingBudgetRetentionTests(Fix3Base):
    def _project_contract(self, **kw):
        from contracting.models import Contract, Project

        project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع",
            client=self.customer,
            budget=D("700000"),
            budget_enforcement=kw.get("enforcement", "INHERIT"),
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            title="عقد",
            amount=D("1000000"),
            status=Contract.Status.ACTIVE,
            retention_due_date=kw.get("due"),
        )
        return project, contract

    def test_c10_boq_over_contract_refused(self):
        from contracting.serializers import BOQItemSerializer

        project, _ = self._project_contract()
        serializer = BOQItemSerializer(
            data={
                "project": project.pk,
                "code": "B1",
                "description": "خرسانة",
                "quantity": "2000",
                "unit_price": "1000",
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("المقايسة", str(serializer.errors))

    def test_c10_project_block_budget_enforced(self):
        from contracting.services import assert_project_budget_allows

        project, _ = self._project_contract(enforcement="BLOCK")
        with self.assertRaises(ValueError):
            assert_project_budget_allows(self.company, project, D("750000"), actor=None)

    def test_c13_retention_release_before_due_refused(self):
        from contracting.models import ProgressBilling
        from contracting.services import release_retention

        project, contract = self._project_contract(due=datetime.date.today() + datetime.timedelta(days=30))
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=contract,
            billing_date=datetime.date.today(),
            status=ProgressBilling.Status.APPROVED,
            amount=D("100000"),
            retention_amount=D("10000"),
            net_amount=D("90000"),
        )
        with self.assertRaises(ValueError):
            release_retention(billing.pk, D("10000"), company=self.company, actor=self.user)
