"""عكس فاتورة خدمة: تحرير أوامر الشغل والدورة تلقائيًا (SV-01).

عكس فاتورة دورة اشتراك أو فاتورة أوامر شغل كان يترك الأمر «مفوترًا»
والدورة «منشأة»، فلا يعيد التوليد فوترتها ولا يراها تقرير «منفذ غير
مفوتر» — يختفي الشهر من الفوترة بلا إشعار.
"""

from io import StringIO

from django.core.management import call_command

from retail.models import SalesInvoice
from services.models import ServiceBillingCycle, ServiceOrder
from services.tests import ServicesBase


class ReverseServiceInvoiceTests(ServicesBase):
    def make_monthly_contract(self, **overrides):
        payload = {
            "title": "اشتراك صيانة شهري",
            "billing_mode": "MONTHLY",
            "price": "3000",
            "hourly_rate": "100",
            "start_date": str(self.today.replace(day=1)),
            "billing_day": 1,
        }
        payload.update(overrides)
        contract = self.make_contract(**payload)
        self.activate_contract(contract["id"])
        return contract

    def generate_cycle(self, contract_id, period=None):
        resp = self.client.post(
            f"/api/services/contracts/{contract_id}/generate-cycle/",
            {"period": period or str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def reverse_invoice(self, invoice_id):
        return self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": "سبب اختباري للعكس"}, format="json"
        )

    def test_reversing_cycle_invoice_releases_orders_and_cycle(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="0", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        cycle = self.generate_cycle(contract["id"])
        self.assertEqual(cycle["invoice_total"], "3200.00")
        self.post_sales_invoice(cycle["sales_invoice"])
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)

        resp = self.reverse_invoice(cycle["sales_invoice"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")

        # الأمر عاد منفذًا بلا فاتورة، والدورة أُلغيت — لا نصف حالة.
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, ServiceOrder.Status.DONE)
        self.assertIsNone(order_obj.sales_invoice_id)
        self.assertIsNone(order_obj.billing_cycle_id)
        self.assertEqual(order_obj.billed_amount, 0)
        self.assertIsNone(order_obj.invoiced_at)
        cycle_obj = ServiceBillingCycle.objects.get(pk=cycle["id"])
        self.assertEqual(cycle_obj.status, ServiceBillingCycle.Status.CANCELLED)
        self.assertIsNone(cycle_obj.sales_invoice_id)

        # الأمر ظهر في «منفذ غير مفوتر» بدل أن يختفي.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn(order["id"], [row["id"] for row in resp.data["unbilled_done"]])

        # الشهر يعود للفوترة: التوليد ينشئ دورة جديدة بدل اعتبار القديمة موجودة.
        resp = self.client.post(
            "/api/services/contracts/generate-due-invoices/",
            {"as_of": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        created = [row for row in resp.data["created"] if row["contract"] == contract["id"]]
        self.assertEqual(len(created), 1, resp.data)
        self.assertNotEqual(created[0]["cycle"], cycle["id"])
        self.assertEqual(resp.data["needs_release"], [])
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, 200)

    def test_deleting_draft_cycle_invoice_releases_and_month_is_rebilled(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="0", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        cycle = self.generate_cycle(contract["id"])
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)

        resp = self.client.delete(f"/api/retail/invoices/{cycle['sales_invoice']}/")
        self.assertEqual(resp.status_code, 204, resp.content)

        # الأمر عاد منفذًا، والدورة أُلغيت بدل أن تبقى بلا فاتورة.
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, ServiceOrder.Status.DONE)
        self.assertIsNone(order_obj.sales_invoice_id)
        self.assertIsNone(order_obj.billing_cycle_id)
        self.assertEqual(order_obj.billed_amount, 0)
        cycle_obj = ServiceBillingCycle.objects.get(pk=cycle["id"])
        self.assertEqual(cycle_obj.status, ServiceBillingCycle.Status.CANCELLED)
        self.assertIsNone(cycle_obj.sales_invoice_id)
        self.assertFalse(SalesInvoice.objects.filter(pk=cycle["sales_invoice"]).exists())

        resp = self.client.get("/api/services/reports/")
        self.assertIn(order["id"], [row["id"] for row in resp.data["unbilled_done"]])

        # الشهر يعود للفوترة بلا أي «تحتاج تحريرًا».
        resp = self.client.post(
            "/api/services/contracts/generate-due-invoices/",
            {"as_of": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        created = [row for row in resp.data["created"] if row["contract"] == contract["id"]]
        self.assertEqual(len(created), 1, resp.data)
        self.assertEqual(resp.data["needs_release"], [])
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, 200)

    def test_reversing_work_order_invoice_releases_order_for_rebilling(self):
        order = self.make_order(amount="500")
        self.run_order_to_done(order["id"], actual_hours="0")
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_sales_invoice(invoice_id)
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, 500)

        resp = self.reverse_invoice(invoice_id)
        self.assertEqual(resp.status_code, 200, resp.content)

        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, ServiceOrder.Status.DONE)
        self.assertIsNone(order_obj.sales_invoice_id)
        self.assertEqual(order_obj.billed_amount, 0)
        # ويمكن فوترته من جديد.
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertNotEqual(resp.data["id"], invoice_id)
        self.assertEqual(resp.data["total"], "500.00")

    def test_generate_due_invoices_flags_reversed_cycle_instead_of_counting_existing(self):
        contract = self.make_monthly_contract()
        cycle = self.generate_cycle(contract["id"])
        self.post_sales_invoice(cycle["sales_invoice"])
        # حالة عكس قديمة: فاتورة معكوسة والدورة ما زالت «منشأة» (بلا تحرير).
        SalesInvoice.objects.filter(pk=cycle["sales_invoice"]).update(status=SalesInvoice.Status.REVERSED)

        resp = self.client.post(
            "/api/services/contracts/generate-due-invoices/",
            {"as_of": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row for row in resp.data["created"] if row["contract"] == contract["id"]], [])
        self.assertEqual(resp.data["existing"], 0)
        flagged = [row for row in resp.data["needs_release"] if row["contract"] == contract["id"]]
        self.assertEqual(len(flagged), 1, resp.data)
        self.assertEqual(flagged[0]["cycle"], cycle["id"])
        self.assertEqual(flagged[0]["reason"], "invoice_reversed")
        self.assertEqual(flagged[0]["invoice"], cycle["sales_invoice"])
        self.assertIn("معكوسة", flagged[0]["message"])

        # نفس الإشارة تظهر في أمر الصيانة (cron).
        out = StringIO()
        call_command(
            "generate_due_service_invoices",
            as_of=str(self.today),
            company_id=self.company.pk,
            stdout=out,
        )
        self.assertIn("NEEDS RELEASE", out.getvalue())
        self.assertIn("1 دورة تحتاج تحريرًا", out.getvalue())

        # وبعد تحرير الدورة يدويًا يعود التوليد لإنشاء فاتورة جديدة.
        resp = self.client.post(f"/api/services/billing-cycles/{cycle['id']}/release/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            "/api/services/contracts/generate-due-invoices/",
            {"as_of": str(self.today)},
            format="json",
        )
        created = [row for row in resp.data["created"] if row["contract"] == contract["id"]]
        self.assertEqual(len(created), 1, resp.data)
        self.assertEqual(resp.data["needs_release"], [])

    def test_reversal_fails_loudly_when_an_order_cannot_be_released(self):
        order = self.make_order(amount="500")
        self.run_order_to_done(order["id"], actual_hours="0")
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_sales_invoice(invoice_id)
        # حالة غير متسقة: الأمر يعود «منفذًا» وفاتورته ما زالت مربوطة.
        ServiceOrder.objects.filter(pk=order["id"]).update(status=ServiceOrder.Status.DONE)

        resp = self.reverse_invoice(invoice_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أمر الشغل", resp.data["detail"])

        # لا نصف حالة: الفاتورة ما زالت مرحّلة بقيدها والأمر كما هو.
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertIsNotNone(invoice.journal_entry_id)
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.DONE)
        self.assertEqual(order_obj.sales_invoice_id, invoice.pk)
        self.assertEqual(order_obj.billed_amount, 500)
