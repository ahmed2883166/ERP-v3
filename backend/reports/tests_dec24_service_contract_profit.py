"""ربحية العقد الخدمي — إيراد مفوتر ناقص خامات مصروفة وعمالة موزّعة.

الأرقام مشتقة من المستندات التي يبنيها التست نفسه: فاتورة دورة، وخامة
مصروفة بأمر شغل، وتوزيع عمالة من دورة رواتب مرحّلة. الإجمالي = مجموع
الصفوف، وما لا يُنسب لعقد يظهر «غير موزّع» ولا يختفي.
"""

import datetime
from decimal import Decimal

from hr.models import AttendanceRecord, Employee, PayrollCycle, PayrollResult
from partners.models import Customer
from reports.export_specs import REPORT_SPECS
from reports.services import service_contract_profitability
from retail.models import Product, SalesInvoice
from services.models import (
    ServiceBillingCycle,
    ServiceContract,
    ServiceOrder,
    ServiceWorkOrderMaterial,
)
from services.tests import ServicesBase

D = Decimal
JAN = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


class ServiceContractProfitabilityTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.customer = Customer.objects.create(company=self.company, name="عميل عقود")
        self.contract = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد صيانة سنوي",
            price=D("12000"),
            start_date=JAN[0],
        )
        self.empty_contract = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد بلا حركة",
            price=D("5000"),
            start_date=JAN[0],
        )

    def _invoiced_cycle(self, amount, day=10):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"SVC-{day}",
            invoice_date=datetime.date(2027, 1, day),
            status=SalesInvoice.Status.POSTED,
            currency=self.company.currency,
            exchange_rate=D("1"),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.subtotal = amount
        invoice.discount_total = D("0")
        invoice.save(update_fields=["subtotal", "discount_total"])
        ServiceBillingCycle.objects.create(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
            invoice_date=invoice.invoice_date,
            amount=amount,
            sales_invoice=invoice,
        )
        return invoice

    def _order(self, hours, contract="own", title="أمر شغل"):
        return ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            contract=self.contract if contract == "own" else None,
            customer=self.customer,
            title=title,
            status=ServiceOrder.Status.DONE,
            order_date=datetime.date(2027, 1, 20),
            completed_date=datetime.date(2027, 1, 20),
            actual_hours=D(str(hours)),
        )

    def _material(self, order, cost, day=21):
        product = Product.objects.create(
            company=self.company, name=f"خامة {day}", sku=f"MAT-{day}", purchase_price=D("10"), sale_price=D("20")
        )
        return ServiceWorkOrderMaterial.objects.create(
            order=order,
            product=product,
            quantity=D("1"),
            total_cost=D(str(cost)),
            consumed=True,
            consumed_at=datetime.datetime(2027, 1, day, 10, 0, tzinfo=datetime.timezone.utc),
        )

    def _posted_payroll(self, company_cost, hours):
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=JAN[0],
            period_end=JAN[1],
            payment_date=datetime.date(2027, 2, 5),
        )
        technician = Employee.objects.create(
            company=self.company,
            code="T-PROF",
            full_name_ar="فني الربحية",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=D("8000"),
            currency=self.company.currency,
        )
        PayrollResult.objects.create(
            cycle=cycle,
            employee=technician,
            basic_salary_snapshot=D("8000"),
            earnings_total=D("800"),
            employee_deductions_total=D("0"),
            employer_share_total=D("200"),
            net_pay=D("800"),
            company_cost=D(str(company_cost)),
        )
        AttendanceRecord.objects.create(
            employee=technician,
            work_date=datetime.date(2027, 1, 15),
            status=AttendanceRecord.Status.PRESENT,
            worked_hours=D(str(hours)),
            overtime_hours=D("0"),
        )
        PayrollCycle.objects.filter(pk=cycle.pk).update(status=PayrollCycle.Status.POSTED)
        return technician

    def test_revenue_materials_and_totals_are_derived_from_documents(self):
        invoice = self._invoiced_cycle(D("3000"))
        order = self._order(5)
        material = self._material(order, "700")

        report = service_contract_profitability(self.company, JAN[0], JAN[1])

        self.assertTrue(report["read_only"])
        self.assertEqual(report["count"], len(report["rows"]))
        row = next(item for item in report["rows"] if item["contract_id"] == self.contract.pk)
        expected_revenue = (invoice.subtotal - invoice.discount_total) * invoice.exchange_rate
        self.assertEqual(D(row["revenue"]), expected_revenue)
        self.assertEqual(D(row["materials_cost"]), material.total_cost)
        self.assertEqual(D(row["labor_cost"]), D("0"))
        self.assertEqual(D(row["profit"]), expected_revenue - material.total_cost)
        # الإجمالي = مجموع الصفوف.
        for key in ("revenue", "materials_cost", "labor_cost", "total_cost", "profit"):
            self.assertEqual(
                D(report["totals"][key]),
                sum((D(item[key]) for item in report["rows"]), D("0")),
                key,
            )
        # عقد بلا مستندات يظهر بصف أصفار لا يختفي.
        empty = next(item for item in report["rows"] if item["contract_id"] == self.empty_contract.pk)
        self.assertEqual(D(empty["revenue"]), D("0"))
        self.assertEqual(D(empty["total_cost"]), D("0"))

    def test_labor_comes_from_the_posted_payroll_allocation(self):
        order = self._order(40)
        technician = self._posted_payroll(D("1000"), 40)
        ServiceOrder.objects.filter(pk=order.pk).update(technician=technician)

        report = service_contract_profitability(self.company, JAN[0], JAN[1])

        row = next(item for item in report["rows"] if item["contract_id"] == self.contract.pk)
        # التوزيع: التكلفة × ساعات الأمر ÷ ساعات الحضور.
        expected_labor = D("1000") * D("40") / D("40")
        self.assertEqual(D(row["labor_cost"]), expected_labor)
        self.assertEqual(D(row["profit"]), -expected_labor)
        self.assertEqual(D(report["unallocated"]["labor_cost"]), D("0"))

    def test_order_without_contract_shows_as_unallocated(self):
        free_order = self._order(0, contract=None, title="أمر بلا عقد")
        material = self._material(free_order, "250")

        report = service_contract_profitability(self.company, JAN[0], JAN[1])

        self.assertEqual(D(report["unallocated"]["materials_cost"]), material.total_cost)
        self.assertEqual(report["unallocated"]["orders"], 1)
        # المجموع + غير الموزّع = كل التكلفة المصروفة في الفترة.
        total_materials = sum((D(item["materials_cost"]) for item in report["rows"]), D("0")) + D(
            report["unallocated"]["materials_cost"]
        )
        self.assertEqual(total_materials, material.total_cost)

    def test_endpoint_and_export_spec_are_registered(self):
        from django.urls import reverse

        self.assertIn("service-contract-profitability", REPORT_SPECS)
        self.assertIsNotNone(REPORT_SPECS["service-contract-profitability"][1])
        self.assertTrue(reverse("service-contract-profitability").endswith("/service-contract-profitability/"))
