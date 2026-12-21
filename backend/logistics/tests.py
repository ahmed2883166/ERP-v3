"""اختبارات وساطة النقل: بوالص، إضافات، فوترة، تسويات، تأمين، مطالبات، عهد."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import effective_journal_lines, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from hr.models import Employee
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice
from treasury.models import TreasuryAccount
from accounting.services import accounting_settings, get_account


class LogisticsBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة وساطة نقل")
        seed_default_chart(cls.company)
        # ربط حسابات استحقاق الإيراد والتكلفة (إعدادات المحاسبة) — التسليم
        # يرفض العملية بلا ربط. إعداد فقط، ولا تغيير في أي تأكيد.
        settings_row = accounting_settings(cls.company)
        settings_row.unbilled_revenue_account = get_account(cls.company, "4010")
        settings_row.unbilled_receivable_account = get_account(cls.company, "1230")
        settings_row.transport_cost_account = get_account(cls.company, "6100")
        settings_row.owner_payable_account = get_account(cls.company, "2000")
        settings_row.accrued_expense_account = get_account(cls.company, "2120")
        # بنود تصفية صاحب العربية: كل بند بحسابه المربوط (لا كود محفور).
        settings_row.owner_insurance_account = get_account(cls.company, "2320")
        settings_row.owner_savings_account = get_account(cls.company, "2321")
        settings_row.withholding_tax_account = get_account(cls.company, "2130")
        settings_row.transport_commission_account = get_account(cls.company, "4000")
        settings_row.save()
        activate_core_modules(cls.company)
        activate_activity(cls.company, "logistics")
        cls.roles = seed_default_roles(cls.company)
        # دور المحاسب الافتراضي لم يعد يمنح صلاحيات النقل (تقليم 0013) — تُمنح
        # هنا مرة واحدة لإعداد الموديول، حتى يُختبر منطق النقل لا غياب الصلاحية.
        for permission in Permission.objects.filter(module__code="logistics"):
            RolePermission.objects.get_or_create(role=cls.roles["accountant"], permission=permission)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, cls.roles["admin"], cls.company, cls.branch)
        cls.accountant = User.objects.create_user(
            username="accountant",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.accountant, cls.roles["accountant"], cls.company, cls.branch)
        cls.viewer = User.objects.create_user(
            username="viewer", password="pass1234", role=User.Role.VIEWER, company=cls.company, branch=cls.branch
        )
        assign_role(cls.viewer, cls.roles["viewer"], cls.company, cls.branch)
        cls.client = APIClient()
        cls.client.force_authenticate(user=cls.admin)
        # عميل المحاسب: مسارات الاعتماد/التسوية تحتاج منفّذًا غير منشئ المستند
        # (حارس منع اعتماد المنشئ لمستنده مفعّل افتراضيًا).
        cls.accountant_client = APIClient()
        cls.accountant_client.force_authenticate(user=cls.accountant)
        cls.today = datetime.date.today()
        cls.shipper = Customer.objects.create(company=cls.company, name="شركة الشحن الأولى")
        cls.shipper2 = Customer.objects.create(company=cls.company, name="شركة الشحن الثانية")
        cls.owner = Supplier.objects.create(company=cls.company, name="صاحب عربية أ")
        cls.owner2 = Supplier.objects.create(company=cls.company, name="صاحب عربية ب")
        cls.delegate = Employee.objects.create(
            company=cls.company,
            code="DEL-1",
            full_name_ar="مندوب الشركة الأولى",
            branch=cls.branch,
            hire_date=cls.today,
            status="active",
        )
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind="CASH",
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        resp = cls.client.post(
            "/api/logistics/shipper-profiles/",
            {"customer": cls.shipper.pk, "delegate": cls.delegate.pk},
            format="json",
        )
        if resp.status_code != 201:  # حارس إعداد (لا توكيد اختبار): الفشل هنا يوقف الكلاس
            raise AssertionError(f"إعداد الشعار فشل: {resp.status_code} {resp.content}")
        resp = cls.client.post(
            "/api/logistics/vehicles/",
            {"owner": cls.owner.pk, "branch": cls.branch.pk, "plate_number": "أ ب ج 123", "vehicle_type": "تريلا"},
            format="json",
        )
        if resp.status_code != 201:  # حارس إعداد (لا توكيد اختبار): الفشل هنا يوقف الكلاس
            raise AssertionError(f"إعداد الشعار فشل: {resp.status_code} {resp.content}")
        cls.vehicle = resp.data
        resp = cls.client.post(
            "/api/logistics/drivers/",
            {"owner": cls.owner.pk, "vehicle": cls.vehicle["id"], "branch": cls.branch.pk, "name": "سائق أ"},
            format="json",
        )
        if resp.status_code != 201:  # حارس إعداد (لا توكيد اختبار): الفشل هنا يوقف الكلاس
            raise AssertionError(f"إعداد الشعار فشل: {resp.status_code} {resp.content}")
        cls.driver = resp.data

    def setUp(self):
        # عميل نظيف لكل اختبار؛ عميل الإعداد على الكلاس بيلزمه setUpTestData فقط.
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def route_price(self, shipper=None, price="10000", origin="القاهرة", destination="الإسكندرية"):
        resp = self.client.post(
            "/api/logistics/route-prices/",
            {
                "branch": self.branch.pk,
                "shipper": (shipper or self.shipper).pk,
                "origin": origin,
                "destination": destination,
                "vehicle_type": "تريلا",
                "price": price,
                "effective_from": str(self.today - datetime.timedelta(days=30)),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def waybill(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "shipper": self.shipper.pk,
            "owner": self.owner.pk,
            "vehicle": self.vehicle["id"],
            "driver": self.driver["id"],
            "origin": "القاهرة",
            "destination": "الإسكندرية",
            "pickup_date": str(self.today),
            "cargo_description": "بضاعة عامة",
            "pieces": "10",
            "weight": "5000",
            "owner_price": "9000",
            "pricing_mode": "SPREAD",
        }
        payload.update(overrides)
        resp = self.client.post("/api/logistics/waybills/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def add_addition(self, waybill_id, **overrides):
        payload = {
            "waybill": waybill_id,
            "kind": "ROAD_SCALE",
            "description": "ميزان طريق",
            "amount": "200",
            "bearer": "CLIENT",
            "charge_date": str(self.today),
            "paid_by": "DRIVER",
            "reimburse_to": "OWNER_DRIVER",
        }
        payload.update(overrides)
        resp = self.client.post("/api/logistics/waybill-additions/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def deliver(self, waybill_id, treasury_account=None):
        payload = {"treasury_account": treasury_account} if treasury_account else {}
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{waybill_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/logistics/waybills/{waybill_id}/deliver/", payload, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def gl(self, code):
        rows = effective_journal_lines(self.company).filter(account__code=code)
        debit = sum((r.debit for r in rows), Decimal("0"))
        credit = sum((r.credit for r in rows), Decimal("0"))
        return debit - credit

    def post_invoice(self, invoice_id):
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.accountant)
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data


class WaybillPricingTests(LogisticsBase):
    def test_route_price_is_per_shipper_and_delegate_snapshot(self):
        self.route_price(price="10000")
        self.route_price(shipper=self.shipper2, price="12000")
        first = self.waybill()
        second = self.waybill(shipper=self.shipper2.pk, owner_price="10000")
        self.assertEqual(first["client_price"], "10000.00")
        self.assertEqual(second["client_price"], "12000.00")
        self.assertEqual(first["delegate_name"], "مندوب الشركة الأولى")
        self.assertEqual(first["profit_amount"], "1000.00")
        self.assertFalse(first["price_overridden"])

    def test_additions_road_scale_overnight_subtotal_and_grand_total(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.add_addition(wb["id"], amount="200")
        self.add_addition(
            wb["id"],
            kind="OVERNIGHT",
            description="مبيت السائق",
            amount="300",
            bearer="USER",
        )
        resp = self.client.get(f"/api/logistics/waybills/{wb['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["additions_subtotal"], "500.00")
        self.assertEqual(resp.data["extras_client"], "200.00")
        self.assertEqual(resp.data["extras_user"], "300.00")
        # إجمالي الشركة = 10000 + ميزان الطريق على الشركة؛ المبيت علينا ينقص الربح.
        self.assertEqual(resp.data["grand_total"], "10200.00")
        self.assertEqual(resp.data["owner_gross"], "9500.00")
        self.assertEqual(resp.data["profit_amount"], "700.00")
        self.assertEqual(len(resp.data["additions"]), 2)

    def test_commission_arithmetic_and_no_double_counting(self):
        wb = self.waybill(
            client_price="10000",
            owner_price="10000",
            pricing_mode="COMMISSION",
            commission_rate="10",
        )
        self.assertEqual(wb["commission_amount"], "1000.00")
        self.assertEqual(wb["profit_amount"], "1000.00")
        self.assertEqual(wb["owner_gross"], "9000.00")
        self.assertEqual(wb["grand_total"], "10000.00")
        resp = self.client.post(
            "/api/logistics/waybills/",
            {
                "branch": self.branch.pk,
                "shipper": self.shipper.pk,
                "owner": self.owner.pk,
                "origin": "القاهرة",
                "destination": "طنطا",
                "client_price": "11000",
                "owner_price": "10000",
                "pricing_mode": "COMMISSION",
                "commission_rate": "10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)


class InvoiceAndSettlementTests(LogisticsBase):
    def test_invoice_aggregates_waybills_multiple_owners_one_shipper_only(self):
        self.route_price(price="10000")
        first = self.waybill()
        self.add_addition(first["id"], amount="200")
        self.add_addition(first["id"], kind="OVERNIGHT", description="مبيت", amount="300", bearer="CLIENT")
        second = self.waybill(owner=self.owner2.pk, vehicle=None, driver=None, owner_price="8500")
        other_company = self.waybill(shipper=self.shipper2.pk, client_price="12000", owner_price="10000")
        for wb in (first, second, other_company):
            self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [first["id"], other_company["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [first["id"], second["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        # 10000 + إضافات 500 + بوليصة ثانية 10000.
        self.assertEqual(Decimal(invoice["total"]), Decimal("20500.00"))
        descriptions = " ".join(line["description"] for line in invoice["lines"])
        self.assertIn("ميزان طريق", descriptions)
        self.assertIn("مبيت", descriptions)
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [first["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.post_invoice(invoice["id"])
        self.assertEqual(self.gl("1100"), Decimal("20500.00"))

    def test_settlement_withholding_custody_claim_advance_and_insurance_release(self):
        self.route_price(price="10000")
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": "5",
                "release_month": 12,
                "release_day": 31,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self.waybill()
        self.add_addition(wb["id"], amount="200")  # ميزان طريق على الشركة، يعوض في التسوية
        self.add_addition(wb["id"], kind="OVERNIGHT", description="مبيت", amount="300", bearer="USER")
        delivered = self.deliver(wb["id"])
        self.assertEqual(delivered["owner_gross"], "9500.00")
        self.assertEqual(delivered["withholding_amount"], "475.00")
        # التكلفة تُثبت عند التسليم (لا تأجيل في 1220)، والمستحق لصاحب العربية قائم.
        self.assertEqual(self.gl("6100"), Decimal("9500.00"))
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("2000"), Decimal("-9500.00"))

        resp = self.client.post(
            "/api/logistics/driver-custodies/",
            {
                "waybill": wb["id"],
                "driver": self.driver["id"],
                "owner": self.owner.pk,
                "amount": "1000",
                "custody_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        custody = resp.data
        resp = self.client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": "500",
                "advance_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        advance = resp.data
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "waybill": wb["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "400",
                "reason": "عجز موثق بمحضر",
                "deduction_source": "SETTLEMENT",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = resp.data
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "claims": [claim["id"]],
                "custodies": [{"id": custody["id"], "amount": "600"}],
                "advances": [advance["id"]],
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = resp.data
        # 9500 - تأمين 475 - مطالبة 400 - عهدة 600 - دفعة مقدمة 500 = 7525،
        # وناقص خصم المنبع ١٪ على (9500 − 475 = 9025) = 90.25 ⇒ 7434.75.
        self.assertEqual(settlement["net_paid"], "7434.75")
        self.assertEqual(settlement["withholding_total"], "475.00")
        self.assertEqual(settlement["wht_base"], "9025.00")
        self.assertEqual(settlement["wht_amount"], "90.25")
        self.assertEqual(self.gl("2130"), Decimal("-90.25"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        self.assertEqual(self.gl("2320"), Decimal("-475.00"))
        self.assertEqual(self.gl("1170"), Decimal("400.00"))  # باقي عهدة السائق
        self.assertEqual(self.gl("1180"), Decimal("0.00"))
        self.assertEqual(self.gl("2120"), Decimal("-400.00"))

        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

        resp = self.client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "amount": "475",
                "release_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["insurance_balance"], "0.00")
        self.assertEqual(self.gl("2320"), Decimal("0.00"))

    def test_claim_from_insurance_and_reports_permissions(self):
        self.route_price(price="10000")
        self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "INSURANCE", "withholding_fixed": "1000"},
            format="json",
        )
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "waybill": wb["id"],
                "owner": self.owner.pk,
                "kind": "DAMAGE",
                "amount": "250",
                "reason": "تلفيات موثقة",
                "deduction_source": "INSURANCE",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        claim = resp.data
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SETTLED")
        self.assertEqual(self.gl("2320"), Decimal("-750.00"))

        resp = self.client.get("/api/logistics/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["by_shipper"][0]["name"], "شركة الشحن الأولى")
        self.assertEqual(resp.data["owner_balances"][0]["insurance_balance"], "750.00")
        self.assertEqual(len(resp.data["uninvoiced_delivered"]), 1)

        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post(
            "/api/logistics/waybills/",
            {
                "branch": self.branch.pk,
                "shipper": self.shipper.pk,
                "owner": self.owner.pk,
                "origin": "القاهرة",
                "destination": "طنطا",
                "client_price": "1000",
                "owner_price": "900",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403)
        # لا قيود بلا توازن في أي مرحلة.
        for entry_id in JournalLine.objects.values_list("entry_id", flat=True).distinct():
            lines = JournalLine.objects.filter(entry_id=entry_id)
            self.assertEqual(
                sum((line.debit for line in lines), Decimal("0")),
                sum((line.credit for line in lines), Decimal("0")),
            )
        self.assertEqual(SalesInvoice.objects.count(), 0)


class DeferredCostAndSettlementGuardTests(LogisticsBase):
    def test_delivery_recognizes_cost_and_owner_extra_recovers_expense(self):
        from reports.services import income_statement
        from retail.services import reverse_sales_invoice

        self.route_price(price="10000")
        wb = self.waybill(pickup_date="2026-05-30", client_price="10000")
        self.add_addition(
            wb["id"], amount="80", bearer="OWNER", paid_by="USER", reimburse_to="NONE", charge_date="2026-05-31"
        )
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/logistics/waybills/{wb['id']}/deliver/",
            {"delivery_date": "2026-05-31", "treasury_account": self.treasury.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # التسليم يثبت التكلفة والإيراد غير المفوتر في شهر التسليم نفسه.
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("9080.00"))
        # LG-04: المصروف المدفوع عن صاحب العربية خرج من الخزينة، فلا يُفتح
        # التزام في 2120 يبقى دائنًا بعد التسوية.
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.assertEqual(self.gl("1230"), Decimal("10000.00"))
        self.assertEqual(self.gl("4010"), Decimal("-10000.00"))
        may = income_statement(self.company, datetime.date(2026, 5, 1), datetime.date(2026, 5, 31))
        self.assertEqual(Decimal(may["revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(may["other_expenses"]), Decimal("9080.00"))
        self.assertEqual(Decimal(may["net_income"]), Decimal("920.00"))

        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]], "invoice_date": "2026-06-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.assertEqual(self.gl("6100"), Decimal("9080.00"))  # المسودة لا تغيّر التكلفة المثبتة
        self.post_invoice(invoice_id)
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("9080.00"))  # لا ازدواج للتكلفة عند الفوترة
        self.assertEqual(self.gl("1230"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        june = income_statement(self.company, datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))
        # شهر الفاتورة يعكس الاستحقاق ويثبت الفاتورة، فيصفّر الإيراد والتكلفة.
        self.assertEqual(Decimal(june["revenue"]), Decimal("0.00"))
        self.assertEqual(Decimal(june["other_expenses"]), Decimal("0.00"))
        self.assertEqual(Decimal(june["net_income"]), Decimal("0.00"))

        reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice_id), created_by=self.admin)
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("9080.00"))
        self.assertEqual(self.gl("1230"), Decimal("10000.00"))
        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/release-invoice/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]], "invoice_date": "2026-06-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        self.assertEqual(self.gl("6100"), Decimal("9080.00"))  # لا ازدواج بعد إعادة الفوترة

        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": "2026-06-21",
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # 9000 − 80 مصروف علينا = 8920، وناقص خصم المنبع ١٪ على 9000 = 90 ⇒ 8830.
        self.assertEqual(resp.data["net_paid"], "8830.00")
        self.assertEqual(resp.data["wht_amount"], "90.00")
        self.assertEqual(self.gl("6100"), Decimal("9000.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))

    def test_reverse_settlement_refused_after_insurance_used(self):
        from logistics.models import InsuranceRelease, OwnerSettlement

        self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "INSURANCE", "withholding_fixed": "1000"},
            format="json",
        )
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                # التسوية لا تسبق التسليم (T-02): التاريخ بعد تسليم البوليصة.
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "amount": "1000",
                "release_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        release_id = resp.data["id"]
        self.treasury.refresh_from_db()
        balance_before = self.treasury.current_balance
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # السلوك هو المطلوب تثبيته: رفض عكس التسوية لأن التأمين المحتجَز فيها
        # استُخدم لاحقًا. رقم الحساب في نص الرسالة عرضة للتغيير، والتوكيد عليه
        # بالحرف يجعل التست يفشل على إعادة صياغة سليمة.
        self.assertIn("التأمين", str(resp.data))
        self.assertIn("استُخدم لاحقًا في صرف أو مطالبة", str(resp.data))
        settlement = OwnerSettlement.objects.get(pk=settlement_id)
        self.assertEqual(settlement.status, OwnerSettlement.Status.POSTED)
        self.assertEqual(self.gl("2320"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, balance_before)

        resp = self.client.post(f"/api/logistics/insurance-releases/{release_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        release = InsuranceRelease.objects.get(pk=release_id)
        reversal = release.treasury_transaction.journal_entry.reversals.get()
        self.assertEqual(reversal.entry_date, self.today)
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.journal_entry.reversals.get().entry_date, self.today)
        self.assertEqual(
            settlement.treasury_transaction.journal_entry.reversals.get().entry_date,
            self.today,
        )
