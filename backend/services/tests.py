"""اختبارات الخدمات العامة: عقود وأوامر شغل وتنفيذ وفوترة واشتراكات."""

import datetime
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from hr.models import Employee
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, Stock, StockMovement
from services.models import ServiceBillingCycle, ServiceOrder
from warehouses.models import Warehouse


class ServicesBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة خدمات الاختبار")
        # عبور رأس السنة: قيود/مدفوعات ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "services")
        self.roles = seed_default_roles(self.company)
        # دور المحاسب الافتراضي لم يعد يمنح صلاحيات الخدمات (تقليم 0013) — تُمنح
        # هنا مرة واحدة لإعداد الموديول، حتى يُختبر منطق الخدمات لا غياب الصلاحية.
        for permission in Permission.objects.filter(module__code="services"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.accountant = User.objects.create_user(
            username="accountant",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, self.roles["accountant"], self.company, self.branch)
        self.viewer = User.objects.create_user(
            username="viewer",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.viewer, self.roles["viewer"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.customer = Customer.objects.create(company=self.company, name="عميل الخدمات")
        self.technician = Employee.objects.create(
            company=self.company,
            code="TECH-1",
            full_name_ar="فني الصيانة",
            branch=self.branch,
            hire_date=datetime.date.today(),
            status="active",
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="MAIN",
            name="المخزن الرئيسي",
            is_default=True,
        )
        self.today = datetime.date.today()

    def make_contract(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "title": "عقد صيانة",
            "service_type": "صيانة",
            "category": "دورية",
            "start_date": str(self.today.replace(day=1)),
            "billing_mode": "ONE_OFF",
            "price": "1000",
            "hourly_rate": "100",
            "tax_rate": "0",
        }
        payload.update(overrides)
        resp = self.client.post("/api/services/contracts/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def activate_contract(self, contract_id):
        resp = self.client.post(f"/api/services/contracts/{contract_id}/activate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def make_order(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "title": "زيارة صيانة",
            "scheduled_date": str(self.today),
            "amount": "500",
            "checklist": [{"title": "فحص الجهاز", "done": True}],
        }
        payload.update(overrides)
        resp = self.client.post("/api/services/orders/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def make_product(self, sku="PART-1", quantity="10", cost="50", sale="80"):
        product = Product.objects.create(
            company=self.company,
            name="قطعة غيار",
            sku=sku,
            purchase_price=Decimal(cost),
            sale_price=Decimal(sale),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost),
            source_type="test",
            source_id=f"{sku}-receipt",
        )
        return product

    def add_material(self, order_id, product, quantity="2"):
        resp = self.client.post(
            "/api/services/materials/",
            {
                "order": order_id,
                "product": product.pk,
                "warehouse": self.warehouse.pk,
                "quantity": quantity,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def run_order_to_done(self, order_id, actual_hours="2"):
        resp = self.client.post(
            f"/api/services/orders/{order_id}/assign/",
            {"technician": self.technician.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/services/orders/{order_id}/start/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/services/orders/{order_id}/complete/",
            {"actual_hours": actual_hours, "completion_notes": "تم الإصلاح"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def post_sales_invoice(self, invoice_id):
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data


class ContractAndOrderFlowTests(ServicesBase):
    def test_contract_lifecycle_and_monthly_validation(self):
        bad = self.make_contract(title="اشتراك ناقص", billing_mode="MONTHLY", price="0", start_date=None)
        resp = self.client.post(f"/api/services/contracts/{bad['id']}/activate/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

        contract = self.make_contract()
        self.assertEqual(contract["status"], "DRAFT")
        self.assertEqual(contract["price"], "1000.00")
        self.assertEqual(contract["total_amount"], "1000.00")
        activated = self.activate_contract(contract["id"])
        self.assertEqual(activated["status"], "ACTIVE")
        resp = self.client.post(f"/api/services/contracts/{contract['id']}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "COMPLETED")

    def test_order_transitions_checklist_and_reopen_rules(self):
        order = self.make_order(checklist=[{"title": "فحص", "done": False}])
        resp = self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(
            f"/api/services/orders/{order['id']}/assign/",
            {"technician": self.technician.pk},
            format="json",
        )
        self.assertEqual(resp.data["status"], "ASSIGNED")
        resp = self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        self.assertEqual(resp.data["status"], "IN_PROGRESS")
        resp = self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "1"}, format="json")
        self.assertEqual(resp.status_code, 400)
        resp = self.client.patch(
            f"/api/services/orders/{order['id']}/",
            {"checklist": [{"title": "فحص", "done": True}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "1.5"}, format="json")
        self.assertEqual(resp.data["status"], "DONE")
        resp = self.client.post(f"/api/services/orders/{order['id']}/reopen/", {}, format="json")
        self.assertEqual(resp.data["status"], "IN_PROGRESS")
        resp = self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "2"}, format="json")
        self.assertEqual(resp.data["status"], "DONE")


class ExecutionAndInvoiceTests(ServicesBase):
    def test_materials_consumed_once_and_invoice_posts_without_second_stock_out(self):
        product = self.make_product()
        order = self.make_order()
        material = self.add_material(order["id"], product, quantity="2")
        self.assertEqual(material["unit_price"], "80.00")

        done = self.run_order_to_done(order["id"])
        self.assertEqual(done["materials_cost"], "100.00")
        self.assertEqual(done["materials_charge"], "160.00")
        stock = Stock.objects.get(company=self.company, branch=self.branch, warehouse=self.warehouse, product=product)
        self.assertEqual(stock.quantity, Decimal("8.000"))
        self.assertEqual(
            StockMovement.objects.filter(
                company=self.company, product=product, kind=StockMovement.Kind.SERVICE_ISSUE
            ).count(),
            1,
        )
        journal = JournalEntry.objects.get(source_type="service_material_issue", source_id=str(material["id"]))
        lines = {line.account.code: (line.debit, line.credit) for line in JournalLine.objects.filter(entry=journal)}
        # تكلفة الخامة تُقيَّد على أعمال تحت التنفيذ (1240) لا مصروفًا
        # فوريًا (5000): الأمر لم يُنجز بعد (M-101).
        self.assertEqual(lines["1240"], (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines["1200"], (Decimal("0.00"), Decimal("100.00")))
        self.assertNotIn("5000", lines)

        # إعادة الإنجاز والصرف لا تخصم ثانية.
        resp = self.client.post(f"/api/services/orders/{order['id']}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/services/orders/{order['id']}/consume-materials/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("8.000"))

        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        self.assertEqual(invoice["status"], "DRAFT")
        self.assertEqual(invoice["total"], "660.00")
        # الأجرة والخامة بنفس نسبة الضريبة تُجمَّعان في بند خدمة واحد
        # (القيد الفريد فاتورة/منتج) بالمبلغ الكلي والأوصاف معًا.
        self.assertEqual(len(invoice["lines"]), 1)
        self.assertEqual(invoice["lines"][0]["product_name"], "خدمة")
        self.assertEqual(invoice["lines"][0]["line_total"], "660.00")
        self.assertIn("خامة: قطعة غيار", invoice["lines"][0]["description"])

        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order["id"]]}, format="json")
        self.assertEqual(resp.status_code, 400)

        posted = self.post_sales_invoice(invoice["id"])
        self.assertEqual(posted["status"], "POSTED")
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("8.000"))
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, Decimal("660.00"))
        resp = self.client.post(f"/api/services/orders/{order['id']}/reopen/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_hourly_pricing_and_release_after_draft_invoice_delete(self):
        order = self.make_order(amount="0", hourly_rate="120")
        self.run_order_to_done(order["id"], actual_hours="2.5")
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["total"], "300.00")
        invoice_id = resp.data["id"]
        resp = self.client.delete(f"/api/retail/invoices/{invoice_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        # حذف المسودة يحرّر الأمر تلقائيًا (لا تحرير يدوي بعد الآن).
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.DONE)
        self.assertIsNone(order_obj.sales_invoice_id)
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertNotEqual(resp.data["id"], invoice_id)

    def test_material_issue_uses_actual_date_not_closed_scheduled_month(self):
        from core.models import Period

        product = self.make_product(sku="PART-DATE")
        scheduled = datetime.date(self.today.year, 5, 15)
        order = self.make_order(scheduled_date=str(scheduled))
        material = self.add_material(order["id"], product, quantity="1")
        for action in ("assign", "start"):
            payload = {"technician": self.technician.pk} if action == "assign" else {}
            resp = self.client.post(f"/api/services/orders/{order['id']}/{action}/", payload, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        Period.objects.filter(
            fiscal_year__company=self.company, start_date__lte=scheduled, end_date__gte=scheduled
        ).update(is_closed=True)
        resp = self.client.post(
            f"/api/services/orders/{order['id']}/consume-materials/",
            {"issue_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        journal = JournalEntry.objects.get(source_type="service_material_issue", source_id=str(material["id"]))
        self.assertEqual(journal.entry_date, self.today)


class SubscriptionTests(ServicesBase):
    def test_monthly_cycle_includes_materials_and_is_idempotent(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        product = self.make_product(sku="PART-M")
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="999")
        self.assertEqual(order["customer"], self.customer.pk)
        self.add_material(order["id"], product, quantity="1")
        self.run_order_to_done(order["id"])

        # الأمر الثابت لم يُفوتر بعد: دورة العقد هي التي تُفوتره مرة واحدة
        # (قرار ٣/١٠) — الفوترة المنفردة متاحة لكنها ليست المسار هنا.
        self.assertIsNone(ServiceOrder.objects.get(pk=order["id"]).sales_invoice_id)

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle = resp.data
        self.assertEqual(cycle["amount"], "3000.00")
        self.assertEqual(cycle["invoice_status"], "DRAFT")
        self.assertEqual(cycle["invoice_total"], "4079.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, Decimal("1079.00"))

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["id"], cycle["id"])
        self.assertEqual(ServiceBillingCycle.objects.filter(contract_id=contract["id"]).count(), 1)
        self.assertEqual(SalesInvoice.objects.filter(customer=self.customer).count(), 1)

    def test_monthly_cycle_invoices_hourly_labor(self):
        contract = self.make_contract(
            title="اشتراك مع أجرة ساعات",
            billing_mode="MONTHLY",
            price="3000",
            hourly_rate="100",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="0", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["invoice_total"], "3200.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.billed_amount, Decimal("200.00"))

    def test_partial_month_proration_due_catchup_and_command(self):
        partial = self.make_contract(
            title="اشتراك جزئي",
            billing_mode="MONTHLY",
            price="3000",
            start_date="2026-04-16",
            end_date="2026-04-30",
            billing_day=16,
        )
        self.activate_contract(partial["id"])
        resp = self.client.post(
            f"/api/services/contracts/{partial['id']}/generate-cycle/",
            {"period": "2026-04-20", "invoice_date": "2026-04-30"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["amount"], "1500.00")

        due = self.make_contract(
            title="اشتراك مستحق",
            billing_mode="MONTHLY",
            price="1000",
            start_date="2026-01-01",
            billing_day=1,
        )
        self.activate_contract(due["id"])
        resp = self.client.post(
            "/api/services/contracts/generate-due-invoices/",
            {"as_of": "2026-03-02"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        created_for_due = [row for row in resp.data["created"] if row["contract"] == due["id"]]
        self.assertEqual(len(created_for_due), 3)
        resp = self.client.post(
            "/api/services/contracts/generate-due-invoices/",
            {"as_of": "2026-03-02"},
            format="json",
        )
        self.assertEqual([row for row in resp.data["created"] if row["contract"] == due["id"]], [])
        self.assertGreaterEqual(resp.data["existing"], 3)

        out = StringIO()
        call_command(
            "generate_due_service_invoices",
            as_of="2026-03-02",
            company_id=self.company.pk,
            stdout=out,
        )
        self.assertIn("0 دورة جديدة", out.getvalue())


class ReportsAndPermissionsTests(ServicesBase):
    def test_reports_posted_revenue_open_and_unbilled(self):
        contract = self.make_contract()
        self.activate_contract(contract["id"])
        product = self.make_product(sku="PART-R")
        done = self.make_order(contract=contract["id"], customer=None, branch=None)
        self.add_material(done["id"], product, quantity="2")
        self.run_order_to_done(done["id"])
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [done["id"]]}, format="json")
        invoice_id = resp.data["id"]

        # المسودة لا تدخل الإيراد.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.data["total_revenue"], "0.00")
        self.post_sales_invoice(invoice_id)

        open_order = self.make_order(title="أمر مفتوح")
        self.client.post(
            f"/api/services/orders/{open_order['id']}/assign/",
            {"technician": self.technician.pk},
            format="json",
        )
        unbilled = self.make_order(title="منفذ غير مفوتر", amount="250")
        self.run_order_to_done(unbilled["id"])

        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["total_revenue"], "660.00")
        self.assertEqual(resp.data["revenue_by_contract"][0]["name"], "عقد صيانة")
        self.assertEqual(resp.data["revenue_by_customer"][0]["revenue"], "660.00")
        self.assertEqual(resp.data["open_by_technician"][0]["open_count"], 1)
        self.assertEqual(resp.data["unbilled_total"], "250.00")
        self.assertEqual(resp.data["unbilled_done"][0]["title"], "منفذ غير مفوتر")

    def test_viewer_cannot_create_or_generate_and_branch_scope(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post(
            "/api/services/contracts/",
            {"branch": self.branch.pk, "customer": self.customer.pk, "title": "ممنوع"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post("/api/services/contracts/generate-due-invoices/", {}, format="json")
        self.assertEqual(resp.status_code, 403)

        self.client.force_authenticate(user=self.admin)
        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        other = self.make_order(title="أمر فرع آخر", branch=other_branch.pk)
        resp = self.client.get("/api/services/orders/", HTTP_X_BRANCH=str(self.branch.pk))
        self.assertNotIn(other["id"], [row["id"] for row in resp.data["results"]])
        resp = self.client.get("/api/services/orders/", HTTP_X_BRANCH="all")
        self.assertIn(other["id"], [row["id"] for row in resp.data["results"]])
