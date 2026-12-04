"""اختبارات الضرائب: نسب خصم المنبع، تقريرها، وإقرار القيمة المضافة
(ملء تلقائي + تسوية يدوية + تقديم + تسوية بقيد)."""
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice
from retail.models import Product
from tax.models import VatReturn, WithholdingTaxRate
from tax.services import seed_wht_rates, withholding_tax_report
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة الاختبار")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234",
        role=User.Role.ADMIN, company=company, branch=branch,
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
        self.assertEqual(
            WithholdingTaxRate.objects.filter(company=self.company).count(), 3)

    def test_list_seeds_rates_on_first_use(self):
        resp = self.client.get("/api/tax/wht-rates/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 3)


class VatReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورّد اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف أ", sku="A1",
            purchase_price=Decimal("50"), sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company, name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.month_start = self.today.replace(day=1)
        last_day = 28
        import calendar

        last_day = calendar.monthrange(
            self.today.year, self.today.month)[1]
        self.month_end = self.today.replace(day=last_day)

    def _post_purchase(self, unit_cost="1000", tax_rate="14", qty="1"):
        body = {
            "branch": self.branch.pk, "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": qty,
                       "unit_cost": unit_cost, "tax_rate": tax_rate}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/purchasing/invoices/{resp.data['id']}/post/", {},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_preview_from_posted_invoices_only(self):
        # فاتورة مسودة لا تدخل الإقرار.
        body = {
            "branch": self.branch.pk, "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "1",
                       "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get("/api/tax/vat-returns/preview/", {
            "period_start": str(self.month_start),
            "period_end": str(self.month_end)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["input_tax"], "0.00")
        # بعد الترحيل: ضريبة مدخلات 140.
        self._post_purchase()
        resp = self.client.get("/api/tax/vat-returns/preview/", {
            "period_start": str(self.month_start),
            "period_end": str(self.month_end)})
        self.assertEqual(resp.data["input_tax"], "140.00")
        self.assertEqual(resp.data["net_payable"], "-140.00")

    def test_create_submit_settle_refund(self):
        self._post_purchase()
        resp = self.client.post("/api/tax/vat-returns/", {
            "period_start": str(self.month_start),
            "period_end": str(self.month_end),
        }, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        vat_id = resp.data["id"]
        self.assertEqual(resp.data["net_payable"], "-140.00")
        self.assertEqual(resp.data["status"], "DRAFT")
        # إقرار ثانٍ عن الفترة نفسها مرفوض.
        resp = self.client.post("/api/tax/vat-returns/", {
            "period_start": str(self.month_start),
            "period_end": str(self.month_end),
        }, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # تسوية يدوية + سبب قبل التقديم.
        resp = self.client.patch(f"/api/tax/vat-returns/{vat_id}/", {
            "adjustment": "10", "adjustment_reason": "فروق تقريب",
        }, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["net_payable"], "-130.00")
        # التقديم.
        resp = self.client.post(f"/api/tax/vat-returns/{vat_id}/submit/", {},
                                format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SUBMITTED")
        # التقديم يسجَّل في التقويم الضريبي (يوقف تنبيه الفترة).
        obj = VatReturn.objects.get(pk=vat_id)
        self.assertIsNotNone(obj.filed_record)
        self.assertEqual(obj.filed_record.period_key, obj.period_key)
        # التقديم مسجَّل في سجل التدقيق مع السبب.
        self.assertTrue(AuditLog.objects.filter(
            resource_type="vat_return", object_id=vat_id,
            action="submit").exists())
        # التسوية: صافي دائن (رصيد لنا) → مدين الخزينة / دائن 2100.
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self.client.post(f"/api/tax/vat-returns/{vat_id}/settle/", {
            "treasury_account": self.cash.pk,
        }, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        obj.refresh_from_db()
        self.assertIsNotNone(obj.settlement_entry)
        lines = {l.account.code: (l.debit, l.credit)
                 for l in obj.settlement_entry.lines.all()}
        self.assertEqual(lines["1000"], (Decimal("130.00"), Decimal("0")))
        self.assertEqual(lines["2100"], (Decimal("0"), Decimal("130.00")))
        balance_after = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        self.assertEqual(balance_after - balance_before, Decimal("130.00"))
        # تسوية ثانية مرفوضة.
        resp = self.client.post(f"/api/tax/vat-returns/{vat_id}/settle/", {
            "treasury_account": self.cash.pk,
        }, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_settle_before_submit_refused(self):
        self._post_purchase()
        resp = self.client.post("/api/tax/vat-returns/", {
            "period_start": str(self.month_start),
            "period_end": str(self.month_end),
        }, format="json")
        vat_id = resp.data["id"]
        resp = self.client.post(f"/api/tax/vat-returns/{vat_id}/settle/", {
            "treasury_account": self.cash.pk,
        }, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_wht_report(self):
        body = {
            "branch": self.branch.pk, "supplier": self.supplier.pk,
            "invoice_date": str(self.today), "wht_rate": "3",
            "lines": [{"product": self.product.pk, "quantity": "2",
                       "unit_cost": "1000", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["wht_amount"], "60.00")
        self.client.post(
            f"/api/purchasing/invoices/{resp.data['id']}/post/", {},
            format="json")
        report = withholding_tax_report(
            self.company, self.month_start, self.month_end)
        self.assertEqual(len(report["suppliers"]), 1)
        self.assertEqual(report["suppliers"][0]["wht_amount"], "60.00")
        self.assertEqual(report["totals"]["supplier_wht"], "60.00")
        resp = self.client.get("/api/tax/wht-report/", {
            "date_from": str(self.month_start),
            "date_to": str(self.month_end)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["supplier_wht"], "60.00")
