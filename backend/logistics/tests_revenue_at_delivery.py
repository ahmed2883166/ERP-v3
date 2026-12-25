"""إيراد النقل يُعترف به عند التسليم لا عند الفاتورة.

قيد التسليم: تكلفة النقل على حساب التكلفة المربوط / مستحق صاحب
العربية، ومعه ذمم غير مفوترة / إيراد غير مفوتر. قيد الفاتورة يعكس
الاستحقاق ويثبت الإيراد المفوتر والضريبة، فلا يتكرر إيراد ولا تكلفة.
"""

import datetime
from decimal import Decimal

from accounting.services import accounting_settings
from reports.services import income_statement
from retail.models import SalesInvoice
from retail.services import reverse_sales_invoice

from .models import Waybill
from .services import unbilled_revenue_report
from .tests import LogisticsBase


class RevenueAtDeliveryTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price(price="4000")

    def deliver_on(self, waybill_id, day):
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{waybill_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/logistics/waybills/{waybill_id}/deliver/", {"delivery_date": str(day)}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def invoice_on(self, waybill_id, day):
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [waybill_id], "invoice_date": str(day)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        return resp.data

    def period(self, year, month):
        last = (datetime.date(year + (month == 12), month % 12 + 1, 1)) - datetime.timedelta(days=1)
        return income_statement(self.company, datetime.date(year, month, 1), last)

    def test_delivery_and_invoice_in_the_same_month_record_one_revenue_and_one_cost(self):
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-10")
        # الاستحقاق عند التسليم: ذمة غير مفوترة وإيراد غير مفوتر وتكلفة.
        self.assertEqual(self.gl("1230"), Decimal("4000.00"))
        self.assertEqual(self.gl("4010"), Decimal("-4000.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))
        self.assertEqual(self.gl("1220"), Decimal("0.00"))

        self.invoice_on(wb["id"], "2026-03-20")
        self.assertEqual(self.gl("1230"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        self.assertEqual(self.gl("4000"), Decimal("-4000.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))

        march = self.period(2026, 3)
        self.assertEqual(Decimal(march["revenue"]), Decimal("4000.00"))
        self.assertEqual(Decimal(march["other_expenses"]), Decimal("3500.00"))
        self.assertEqual(Decimal(march["net_income"]), Decimal("500.00"))

    def test_delivery_month_keeps_the_profit_and_the_invoice_month_nets_to_zero(self):
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-28")
        self.invoice_on(wb["id"], "2026-04-05")

        march = self.period(2026, 3)
        self.assertEqual(Decimal(march["revenue"]), Decimal("4000.00"))
        self.assertEqual(Decimal(march["other_expenses"]), Decimal("3500.00"))
        self.assertEqual(Decimal(march["net_income"]), Decimal("500.00"))

        april = self.period(2026, 4)
        self.assertEqual(Decimal(april["revenue"]), Decimal("0.00"))
        self.assertEqual(Decimal(april["other_expenses"]), Decimal("0.00"))
        self.assertEqual(Decimal(april["net_income"]), Decimal("0.00"))

        # بلا ازدواج: الإيراد مرة واحدة والتكلفة مرة واحدة على الشهرين.
        self.assertEqual(self.gl("4000") + self.gl("4010"), Decimal("-4000.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))
        self.assertEqual(self.gl("1230"), Decimal("0.00"))

    def test_delivered_and_uninvoiced_at_period_end_is_visible_and_matches_the_books(self):
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-28")

        march = self.period(2026, 3)
        self.assertEqual(Decimal(march["revenue"]), Decimal("4000.00"))
        self.assertEqual(Decimal(march["other_expenses"]), Decimal("3500.00"))

        report = unbilled_revenue_report(self.company, as_of_date=datetime.date(2026, 3, 31))
        self.assertEqual(report["waybills"], 1)
        self.assertEqual(report["totals"]["unbilled_revenue"], "4000.00")
        self.assertEqual(report["totals"]["accrued_cost"], "3500.00")
        self.assertEqual(report["totals"]["profit"], "500.00")
        self.assertTrue(report["gl"]["available"])
        self.assertEqual(report["gl"]["revenue_difference"], "0.00")
        self.assertEqual(report["gl"]["receivable_difference"], "0.00")

        # نفس التقرير من الواجهة.
        resp = self.client.get("/api/logistics/reports/unbilled/?as_of=2026-03-31")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["unbilled_revenue"], "4000.00")

        self.invoice_on(wb["id"], "2026-04-05")
        # التاريخ اللاحق للفاتورة لا يعرض البوليصة، والتاريخ السابق يبقى كما هو.
        self.assertEqual(unbilled_revenue_report(self.company, as_of_date=datetime.date(2026, 4, 30))["rows"], [])
        earlier = unbilled_revenue_report(self.company, as_of_date=datetime.date(2026, 3, 31))
        self.assertEqual(len(earlier["rows"]), 1)
        self.assertEqual(earlier["gl"]["revenue_difference"], "0.00")

    def test_edit_and_cancel_after_delivery_leave_the_accrual_untouched(self):
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-10")
        before = (self.gl("1230"), self.gl("4010"), self.gl("6100"))

        # تعديل الملاحظات مسموح ولا يمس الاستحقاق.
        resp = self.client.patch(f"/api/logistics/waybills/{wb['id']}/", {"notes": "تعديل بعد التسليم"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # تعديل السعر مرفوض بعد التسليم.
        resp = self.client.patch(f"/api/logistics/waybills/{wb['id']}/", {"client_price": "5000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # الإلغاء بعد التسليم مرفوض.
        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

        self.assertEqual((self.gl("1230"), self.gl("4010"), self.gl("6100")), before)

    def test_reversing_the_invoice_restores_the_accrual_and_reinvoicing_clears_it_once(self):
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-10")
        invoice = self.invoice_on(wb["id"], "2026-03-20")
        self.assertEqual(self.gl("1230"), Decimal("0.00"))

        reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice["id"]), created_by=self.admin)
        self.assertEqual(self.gl("1230"), Decimal("4000.00"))
        self.assertEqual(self.gl("4010"), Decimal("-4000.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))

        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/release-invoice/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.invoice_on(wb["id"], "2026-04-02")

        self.assertEqual(self.gl("1230"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))  # التكلفة مرة واحدة فقط
        self.assertEqual(self.gl("4000"), Decimal("-4000.00"))

    def test_posting_the_invoice_marks_the_waybill_invoiced(self):
        # الاتجاه التاني: الحالة تتغيّر عند الترحيل مش عند إنشاء المسودة.
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-10")
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]], "invoice_date": "2026-03-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        waybill = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(waybill.status, Waybill.Status.DELIVERED)

        self.post_invoice(resp.data["id"])

        waybill = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(waybill.status, Waybill.Status.INVOICED)
        self.assertIsNotNone(waybill.invoiced_at)
        self.assertEqual(self.gl("4000"), Decimal("-4000.00"))
        self.assertEqual(self.gl("1230"), Decimal("0.00"))

    def test_client_and_user_extras_split_between_unbilled_revenue_and_cost(self):
        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.add_addition(wb["id"], amount="200")  # ميزان طريق على الشركة
        self.add_addition(wb["id"], kind="OVERNIGHT", description="مبيت", amount="300", bearer="USER")
        delivered = self.deliver_on(wb["id"], "2026-03-10")

        self.assertEqual(delivered["grand_total"], "4200.00")
        self.assertEqual(delivered["owner_gross"], "4000.00")
        self.assertEqual(delivered["profit_amount"], "200.00")
        self.assertEqual(self.gl("1230"), Decimal("4200.00"))
        self.assertEqual(self.gl("4010"), Decimal("-4200.00"))
        self.assertEqual(self.gl("6100"), Decimal("4000.00"))

    def test_delivery_is_refused_with_a_clear_message_when_a_mapping_is_missing(self):
        settings_row = accounting_settings(self.company)
        settings_row.unbilled_revenue_account = None
        settings_row.save()

        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/logistics/waybills/{wb['id']}/deliver/", {"delivery_date": "2026-03-10"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الإيراد غير المفوتر", str(resp.data))

        # لا قيد ولا مستحق ولا تغيير حالة، ولا حساب أُنشئ تلقائيًا.
        waybill = Waybill.objects.get(pk=wb["id"])
        self.assertIsNone(waybill.owner_journal_id)
        self.assertIsNone(waybill.unbilled_revenue_journal_id)
        self.assertEqual(waybill.status, Waybill.Status.IN_TRANSIT)
        self.assertEqual(self.gl("6100"), Decimal("0.00"))
        self.assertEqual(self.gl("1230"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("0.00"))

    def test_mapping_rejects_an_account_of_another_company_or_wrong_kind(self):
        from accounting.models import ChartOfAccount
        from core.services import create_company_with_setup

        other = create_company_with_setup(name="شركة أخرى")
        foreign = ChartOfAccount.objects.create(
            company=other, code="9001", name_ar="إيراد شركة أخرى", kind=ChartOfAccount.Kind.REVENUE
        )
        resp = self.client.patch(
            "/api/accounting/account-settings/",
            {"unbilled_revenue_account": foreign.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        wrong_kind = ChartOfAccount.objects.create(
            company=self.company, code="9002", name_ar="أصل لا إيراد", kind=ChartOfAccount.Kind.ASSET
        )
        resp = self.client.patch(
            "/api/accounting/account-settings/",
            {"unbilled_revenue_account": wrong_kind.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        # الربط الصحيح يمر ويظهر في القراءة.
        revenue = ChartOfAccount.objects.get(company=self.company, code="4010")
        resp = self.client.patch(
            "/api/accounting/account-settings/",
            {"unbilled_revenue_account": revenue.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["unbilled_revenue_account_code"], "4010")

    def test_delivery_is_refused_when_the_owner_payable_mapping_is_missing(self):
        # المصروفات المستحقة لم تعد تدخل التسليم: مصروفات البوليصة التي
        # دفعتها الشركة تُقيَّد على الخزينة (LG-04) لا على حساب مستحق.
        for field, label in (("owner_payable_account", "مستحق صاحب العربية"),):
            with self.subTest(field=field):
                settings_row = accounting_settings(self.company)
                original = getattr(settings_row, field)
                setattr(settings_row, field, None)
                settings_row.save()

                wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
                for action in ("confirm", "start-transit"):
                    resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
                    self.assertEqual(resp.status_code, 200, resp.content)
                resp = self.client.post(
                    f"/api/logistics/waybills/{wb['id']}/deliver/",
                    {"delivery_date": "2026-03-10"},
                    format="json",
                )
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn(label, str(resp.data))

                waybill = Waybill.objects.get(pk=wb["id"])
                self.assertIsNone(waybill.owner_journal_id)
                self.assertIsNone(waybill.unbilled_revenue_journal_id)
                self.assertEqual(waybill.status, Waybill.Status.IN_TRANSIT)

                settings_row = accounting_settings(self.company)
                setattr(settings_row, field, original)
                settings_row.save()

    def test_deleting_the_invoice_draft_returns_the_waybill_to_delivered_and_uninvoiced(self):
        from retail.services import delete_sales_invoice_draft

        wb = self.waybill(client_price="4000", owner_price="3500", pickup_date="2026-03-01")
        self.deliver_on(wb["id"], "2026-03-10")
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]], "invoice_date": "2026-03-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        waybill = Waybill.objects.get(pk=wb["id"])
        # مسودة غير مرحّلة: البوليصة تفضل «مسلمة» لحد الترحيل.
        self.assertEqual(waybill.status, Waybill.Status.DELIVERED)
        self.assertIsNotNone(waybill.invoiced_at)
        self.assertEqual(waybill.sales_invoice_id, invoice["id"])

        delete_sales_invoice_draft(SalesInvoice.objects.get(pk=invoice["id"]), created_by=self.admin)

        waybill = Waybill.objects.get(pk=wb["id"])
        self.assertIsNone(waybill.sales_invoice_id)
        self.assertIsNone(waybill.invoiced_at)
        self.assertEqual(waybill.status, Waybill.Status.DELIVERED)
        # المسودة حُذفت فالإيراد يرجع مستحقًا غير مفوتر، والتكلفة مرة واحدة.
        self.assertEqual(self.gl("1230"), Decimal("4000.00"))
        self.assertEqual(self.gl("4010"), Decimal("-4000.00"))
        self.assertEqual(self.gl("4000"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))

        report = unbilled_revenue_report(self.company, as_of_date=datetime.date(2026, 3, 31))
        self.assertEqual(report["waybills"], 1)
        # ويمكن فوترتها من جديد بلا ازدواج.
        self.invoice_on(wb["id"], "2026-04-02")
        self.assertEqual(self.gl("1230"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        self.assertEqual(self.gl("4000"), Decimal("-4000.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))
