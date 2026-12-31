"""اختبارات الضرائب: نسب خصم المنبع، تقريرها، وإقرار القيمة المضافة
(ملء تلقائي + تسوية يدوية + تقديم + تسوية بقيد)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from tax.models import TaxCode, VatReturn, WithholdingTaxRate
from tax.services import (
    seed_tax_codes,
    settle_vat_return,
    seed_wht_rates,
    vat_by_code,
    withholding_tax_report,
)
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class WhtRateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_seed_default_egyptian_rates(self):
        rates = seed_wht_rates(self.company)
        by_name = {r.name: r.rate for r in rates}
        self.assertEqual(by_name["توريدات"], Decimal("1"))
        self.assertEqual(by_name["خدمات"], Decimal("3"))
        self.assertEqual(by_name["مهن حرة واستشارات"], Decimal("5"))
        # البذر مرة ثانية لا يكرر.
        seed_wht_rates(self.company)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=self.company).count(), 3)

    def test_list_seeds_rates_on_first_use(self):
        resp = self.client.get("/api/tax/wht-rates/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 3)


class VatReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # فترة إقرار مكتملة: آخر يوم في الشهر السابق. التقديم مرفوض عن
        # شهر لم ينتهِ، وتواريخ الفواتير/التسوية تتبع الفترة نفسها فيبقى
        # كل شيء داخلها. في يناير تقع الفترة في السنة المالية السابقة
        # فتُنشأ حتى تُفتح فترة ترحيل فواتيرها.
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.month_start = self.today.replace(day=1)
        last_day = 28
        import calendar

        last_day = calendar.monthrange(self.today.year, self.today.month)[1]
        self.month_end = self.today.replace(day=last_day)

    def _post_purchase(self, unit_cost="1000", tax_rate="14", qty="1"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost, "tax_rate": tax_rate}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_preview_from_posted_invoices_only(self):
        # فاتورة مسودة لا تدخل الإقرار.
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(
            "/api/tax/vat-returns/preview/", {"period_start": str(self.month_start), "period_end": str(self.month_end)}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["input_tax"], "0.00")
        # بعد الترحيل: ضريبة مدخلات 140.
        self._post_purchase()
        resp = self.client.get(
            "/api/tax/vat-returns/preview/", {"period_start": str(self.month_start), "period_end": str(self.month_end)}
        )
        self.assertEqual(resp.data["input_tax"], "140.00")
        self.assertEqual(resp.data["net_payable"], "-140.00")

    def test_create_submit_settle_refund(self):
        self._post_purchase()
        resp = self.client.post(
            "/api/tax/vat-returns/",
            {
                "period_start": str(self.month_start),
                "period_end": str(self.month_end),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        vat_id = resp.data["id"]
        self.assertEqual(resp.data["net_payable"], "-140.00")
        self.assertEqual(resp.data["status"], "DRAFT")
        # إقرار ثانٍ عن الفترة نفسها مرفوض.
        resp = self.client.post(
            "/api/tax/vat-returns/",
            {
                "period_start": str(self.month_start),
                "period_end": str(self.month_end),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # تسوية يدوية + سبب قبل التقديم.
        resp = self.client.patch(
            f"/api/tax/vat-returns/{vat_id}/",
            {
                "adjustment": "10",
                "adjustment_reason": "فروق تقريب",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["net_payable"], "-130.00")
        # التقديم.
        resp = self.client.post(f"/api/tax/vat-returns/{vat_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SUBMITTED")
        # التقديم يسجَّل في التقويم الضريبي (يوقف تنبيه الفترة).
        obj = VatReturn.objects.get(pk=vat_id)
        self.assertIsNotNone(obj.filed_record)
        self.assertEqual(obj.filed_record.period_key, obj.period_key)
        # التقديم مسجَّل في سجل التدقيق مع السبب.
        self.assertTrue(AuditLog.objects.filter(resource_type="vat_return", object_id=vat_id, action="submit").exists())
        # التسوية: صافي دائن (رصيد لنا) → مدين الخزينة / دائن 2100.
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat_id}/settle/",
            {
                "treasury_account": self.cash.pk,
                "settlement_date": str(self.month_end),
                # استرداد الرصيد الدائن إجراء صريح — الافتراضي ترحيله للشهر التالي.
                "allow_credit_refund": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        obj.refresh_from_db()
        self.assertIsNotNone(obj.settlement_entry)
        lines = {l.account.code: (l.debit, l.credit) for l in obj.settlement_entry.lines.all()}
        self.assertEqual(lines["1000"], (Decimal("130.00"), Decimal("0")))
        self.assertEqual(lines["2100"], (Decimal("0"), Decimal("130.00")))
        balance_after = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        self.assertEqual(balance_after - balance_before, Decimal("130.00"))
        # تسوية ثانية مرفوضة.
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat_id}/settle/",
            {
                "treasury_account": self.cash.pk,
                "settlement_date": str(self.month_end),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_settle_uses_locked_balance_not_stale_object(self):
        # RISK-001: كائن خزينة قديم (1000) بينما الرصيد الفعلي تغيّر
        # بتسوية متزامنة إلى 5000 — التسوية يجب أن تخصم من 5000.
        from core.confirmations import reset_negative_treasury_confirmed, set_negative_treasury_confirmed

        vat = VatReturn.objects.create(
            company=self.company,
            period_key="2026-01",
            period_start=self.month_start,
            period_end=self.month_end,
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal("100"),
        )
        # رصيد 2100 الدائن الذي يقابل المستحق (المستند هنا مصنوع بلا فواتير).
        from accounting.services import get_or_create_account, post_journal

        post_journal(
            company=self.company,
            entry_date=self.month_end,
            description="رصيد ضريبة مستحق — تجهيز اختبار",
            lines=[
                {
                    "account": get_or_create_account(self.company, "5990"),
                    "debit": Decimal("100"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "2100"),
                    "debit": Decimal("0"),
                    "credit": Decimal("100"),
                },
            ],
            check_filed_vat_period=False,
        )
        stale = TreasuryAccount.objects.get(pk=self.cash.pk)
        stale.current_balance = Decimal("1000")
        TreasuryAccount.objects.filter(pk=self.cash.pk).update(current_balance=Decimal("5000"))
        token = set_negative_treasury_confirmed(True)
        try:
            settle_vat_return(vat, treasury_account=stale, settlement_date=self.month_end, user=self.user)
        finally:
            reset_negative_treasury_confirmed(token)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("4900"))

    def test_settle_before_submit_refused(self):
        self._post_purchase()
        resp = self.client.post(
            "/api/tax/vat-returns/",
            {
                "period_start": str(self.month_start),
                "period_end": str(self.month_end),
            },
            format="json",
        )
        vat_id = resp.data["id"]
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat_id}/settle/",
            {
                "treasury_account": self.cash.pk,
                "settlement_date": str(self.month_end),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_wht_report(self):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "wht_rate": "3",
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "1000", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["wht_amount"], "60.00")
        self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        report = withholding_tax_report(self.company, self.month_start, self.month_end)
        self.assertEqual(len(report["suppliers"]), 1)
        self.assertEqual(report["suppliers"][0]["wht_amount"], "60.00")
        self.assertEqual(report["totals"]["supplier_wht"], "60.00")
        resp = self.client.get(
            "/api/tax/wht-report/", {"date_from": str(self.month_start), "date_to": str(self.month_end)}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["supplier_wht"], "60.00")


class TaxCodeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )

    def test_seed_default_tax_codes(self):
        codes = seed_tax_codes(self.company)
        by_code = {c.code: c for c in codes}
        self.assertEqual(len(by_code), 4)
        self.assertEqual(by_code["VAT-14"].rate, Decimal("14"))
        self.assertEqual(by_code["VAT-14"].category, TaxCode.Category.GENERAL)
        self.assertTrue(by_code["VAT-14"].is_recoverable)
        self.assertEqual(by_code["VAT-0-EXPORT"].rate, Decimal("0"))
        self.assertTrue(by_code["VAT-0-EXPORT"].is_recoverable)
        self.assertEqual(by_code["VAT-0-EXEMPT"].rate, Decimal("0"))
        self.assertFalse(by_code["VAT-0-EXEMPT"].is_recoverable)
        self.assertEqual(by_code["VAT-5-SCHEDULE"].rate, Decimal("5"))
        self.assertFalse(by_code["VAT-5-SCHEDULE"].is_recoverable)
        # البذر مرة ثانية لا يكرر.
        seed_tax_codes(self.company)
        self.assertEqual(TaxCode.objects.filter(company=self.company).count(), 4)

    def test_list_seeds_codes_on_first_use(self):
        resp = self.client.get("/api/tax/tax-codes/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 4)

    def test_create_and_effective_filter(self):
        future = self.today + datetime.timedelta(days=30)
        resp = self.client.post(
            "/api/tax/tax-codes/",
            {
                "code": "VAT-10",
                "name": "ضريبة جدول 10%",
                "rate": "10",
                "category": "SCHEDULE",
                "is_recoverable": False,
                "valid_from": str(future),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # الكود المستقبلي لا يظهر في سريان اليوم.
        resp = self.client.get("/api/tax/tax-codes/", {"effective_on": str(self.today)})
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = [r["code"] for r in resp.data]
        self.assertNotIn("VAT-10", codes)
        self.assertIn("VAT-14", codes)
        # ويظهر في سريان تاريخ بدايته.
        resp = self.client.get("/api/tax/tax-codes/", {"effective_on": str(future)})
        codes = [r["code"] for r in resp.data]
        self.assertIn("VAT-10", codes)

    def test_invalid_valid_range_rejected(self):
        resp = self.client.post(
            "/api/tax/tax-codes/",
            {
                "code": "BAD",
                "name": "كود خاطئ",
                "rate": "14",
                "category": "GENERAL",
                "valid_from": "2026-02-01",
                "valid_to": "2026-01-01",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_duplicate_code_rejected(self):
        seed_tax_codes(self.company)
        resp = self.client.post(
            "/api/tax/tax-codes/",
            {
                "code": "VAT-14",
                "name": "تكرار",
                "rate": "14",
                "category": "GENERAL",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_purchase_line_tax_code_fills_rate(self):
        codes = seed_tax_codes(self.company)
        code_14 = next(c for c in codes if c.code == "VAT-14")
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_code": code_14.pk}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # الكود ملأ النسبة المخزنة على البند (14%) بلا نسبة صريحة.
        line = resp.data["lines"][0]
        self.assertEqual(line["tax_code"], code_14.pk)
        self.assertEqual(line["tax_rate"], "14.00")
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["tax_total"], "140.00")

    def test_explicit_rate_contradicting_code_is_rejected(self):
        # بند ٦: النسبة الصريحة كانت تتغلب على الكود بلا فحص، فسطر بكود
        # 14% ونسبة 5% يُرحّل ضريبة 5% ويُصنَّف في الإقرار تحت فئة 14% —
        # رقم لا يطابق تصنيفه. النسبة تُؤخذ من الكود، أو يُحذف الكود إن
        # أُريدت نسبة حرة.
        codes = seed_tax_codes(self.company)
        code_14 = next(c for c in codes if c.code == "VAT-14")
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "1",
                    "unit_cost": "1000",
                    "tax_code": code_14.pk,
                    "tax_rate": "5",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class VatByCodeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        import calendar

        self.month_start = self.today.replace(day=1)
        self.month_end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        codes = seed_tax_codes(self.company)
        self.code_14 = next(c for c in codes if c.code == "VAT-14")
        # معتمِد ثانٍ لاعتماد فواتير البيع (اعتماد الذات مرفوض).
        roles = seed_default_roles(self.company)
        self.approver = User.objects.create_user(
            username="approver",
            password="<redacted>",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)

    def _post_purchase(self, qty="1", unit_cost="1000", tax_code=None, tax_rate=None):
        line = {"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost}
        if tax_code is not None:
            line["tax_code"] = tax_code
        if tax_rate is not None:
            line["tax_rate"] = tax_rate
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [line],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _post_sale(self, qty="1", unit_price="100", tax_code=None):
        from partners.services import create_customer_with_opening

        customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        line = {"product": self.product.pk, "quantity": qty, "price": unit_price}
        if tax_code is not None:
            line["tax_code"] = tax_code
        body = {
            "branch": self.branch.pk,
            "customer": customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(self.today),
            "lines": [line],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _preview(self):
        resp = self.client.get(
            "/api/tax/vat-returns/preview/", {"period_start": str(self.month_start), "period_end": str(self.month_end)}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_by_code_matches_preview_totals(self):
        self._post_purchase(qty="10", unit_cost="100", tax_code=self.code_14.pk)
        self._post_sale(qty="1", unit_price="100", tax_code=self.code_14.pk)
        preview = self._preview()
        by_code = preview["by_code"]
        self.assertEqual(preview["output_tax"], "14.00")
        self.assertEqual(preview["input_tax"], "140.00")
        self.assertEqual(preview["net_payable"], "-126.00")
        # تفصيلة المخرجات: كود واحد 14% بأساس 100 وضريبة 14.
        out_rows = by_code["output"]["rows"]
        self.assertEqual(len(out_rows), 1)
        self.assertEqual(out_rows[0]["code"], "VAT-14")
        self.assertEqual(out_rows[0]["base"], "100.00")
        self.assertEqual(out_rows[0]["tax"], "14.00")
        self.assertEqual(by_code["output"]["net_tax"], "14.00")
        # تفصيلة المدخلات: الكود نفسه بأساس 1000 وضريبة 140.
        in_rows = by_code["input"]["rows"]
        self.assertEqual(len(in_rows), 1)
        self.assertEqual(in_rows[0]["code"], "VAT-14")
        self.assertEqual(in_rows[0]["base"], "1000.00")
        self.assertEqual(in_rows[0]["tax"], "140.00")
        self.assertEqual(by_code["input"]["net_tax"], "140.00")
        self.assertEqual(by_code["net_payable"], "-126.00")
        # خدمة التجميع مباشرة تطابق المعاينة.
        direct = vat_by_code(self.company, self.month_start, self.month_end)
        self.assertEqual(direct["net_payable"], "-126.00")

    def test_lines_without_code_grouped_separately(self):
        self._post_purchase(qty="1", unit_cost="1000", tax_rate="14")
        preview = self._preview()
        rows = preview["by_code"]["input"]["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["tax_code_id"])
        self.assertIsNone(rows[0]["code"])
        self.assertEqual(rows[0]["name"], "بدون كود ضريبي")
        self.assertEqual(rows[0]["tax"], "140.00")
        self.assertEqual(preview["input_tax"], "140.00")


class NonRecoverableTaxTests(TestCase):
    """ضريبة غير قابلة للاسترداد (ضريبة جدول) تكلفة لا ضريبة مدخلات."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.product_a = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.product_b = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        codes = seed_tax_codes(self.company)
        self.code_14 = next(c for c in codes if c.code == "VAT-14")
        self.code_schedule = next(c for c in codes if c.code == "VAT-5-SCHEDULE")

    def _journal_lines(self, entry_id):
        from accounting.models import JournalEntry
        from accounting.services import effective_journal_lines

        entry = JournalEntry.objects.get(pk=entry_id)
        out = {}
        for line in effective_journal_lines(self.company).filter(entry=entry):
            debit, credit = out.get(line.account.code, (Decimal("0"), Decimal("0")))
            out[line.account.code] = (debit + line.debit, credit + line.credit)
        return out

    def test_non_recoverable_tax_capitalized_to_inventory(self):
        # بضاعة 1000 (10×100) بضريبة 14% قابلة للاسترداد = 140،
        # وبضاعة 1000 (1×1000) بضريبة جدول 5% غير قابلة = 50.
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [
                {"product": self.product_a.pk, "quantity": "10", "unit_cost": "100", "tax_code": self.code_14.pk},
                {
                    "product": self.product_b.pk,
                    "quantity": "1",
                    "unit_cost": "1000",
                    "tax_code": self.code_schedule.pk,
                },
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["tax_total"], "190.00")
        lines = self._journal_lines(resp.data["journal_entry"])
        # 2100 تحمّل 140 فقط (القابلة للاسترداد)؛ والـ50 غير القابلة
        # رُسملت على المخزون: 1200 = 2000 + 50.
        self.assertEqual(lines["2100"], (Decimal("140"), Decimal("0")))
        self.assertEqual(lines["1200"], (Decimal("2050"), Decimal("0")))
        self.assertEqual(lines["2000"], (Decimal("0"), Decimal("2190")))

    def test_return_reverses_non_recoverable_from_inventory(self):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [
                {"product": self.product_a.pk, "quantity": "10", "unit_cost": "100", "tax_code": self.code_14.pk},
                {
                    "product": self.product_b.pk,
                    "quantity": "1",
                    "unit_cost": "1000",
                    "tax_code": self.code_schedule.pk,
                },
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # السطر بالصنف لا برقمه في القائمة: ترتيب سطور الاستجابة ليس عقدًا،
        # والاعتماد عليه كان يُفشل التست بلا تغيير في الكود.
        invoice_line_b = next(line for line in resp.data["lines"] if line["product"] == self.product_b.pk)
        ret = self.client.post(
            "/api/purchasing/returns/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_invoice": invoice_id,
                "return_date": str(self.today),
                "lines": [
                    {
                        "product": self.product_b.pk,
                        "quantity": "1",
                        "unit_cost": "1000",
                        "tax_rate": "5",
                        "invoice_line": invoice_line_b["id"],
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(ret.status_code, 201, ret.content)
        resp = self.client.post(f"/api/purchasing/returns/{ret.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        lines = self._journal_lines(resp.data["journal_entry"])
        # المرتجع يعكس الـ50 غير القابلة من 1200 لا من 2100،
        # و2100 لا تظهر أصلًا في قيد هذا المرتجع.
        self.assertEqual(lines["1200"], (Decimal("0"), Decimal("1050")))
        self.assertNotIn("2100", lines)
