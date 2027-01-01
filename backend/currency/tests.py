"""اختبارات العملات الأجنبية: أسعار الصرف، القيود الأجنبية، إعادة التقييم،
وفواتير الشراء/البيع بعملة أجنبية مع خصم المنبع."""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from core.clock import today as clock_today
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import (
    get_account,
    post_journal,
    seed_default_chart,
    trial_balance,
)
from core.models import User
from core.services import create_company_with_setup, get_or_create_currency
from core.testing import unique_company_name
from currency.models import ExchangeRate
from currency.services import (
    get_rate_for_date,
    revaluation_preview,
    revalue_currency,
)
from modules.services import activate_activity, activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice
from retail.models import Product, SalesInvoice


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


class ExchangeRateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.today = clock_today()

    def test_create_rate_and_lookup(self):
        resp = self.client.post(
            "/api/currency/rates/",
            {
                "currency": self.usd.pk,
                "rate_date": str(self.today),
                "rate": "48.50",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(get_rate_for_date(self.company, self.usd, self.today), Decimal("48.50"))
        # أحدث سعر بتاريخ ≤ التاريخ المطلوب.
        self.assertEqual(
            get_rate_for_date(self.company, self.usd, self.today + datetime.timedelta(days=5)), Decimal("48.50")
        )
        self.assertIsNone(get_rate_for_date(self.company, self.usd, self.today - datetime.timedelta(days=1)))

    def test_base_currency_needs_no_rate(self):
        resp = self.client.post(
            "/api/currency/rates/",
            {
                "currency": self.company.currency_id,
                "rate_date": str(self.today),
                "rate": "1",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_rate_for_date_endpoint(self):
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("48.50")
        )
        resp = self.client.get("/api/currency/rates/rate-for-date/", {"currency": "USD", "date": str(self.today)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["rate"], "48.500000")


class ForeignJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.today = clock_today()
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")

    def test_fc_journal_without_rate_refused(self):
        with self.assertRaises(ValueError):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="قيد دولاري بلا سعر",
                currency=self.usd,
                lines=[
                    {"account": self.bank, "debit_fc": Decimal("100"), "credit_fc": Decimal("0")},
                    {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("100")},
                ],
            )
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_fc_journal_converts_to_base(self):
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("48.50")
        )
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد دولاري",
            currency=self.usd,
            lines=[
                {"account": self.bank, "debit_fc": Decimal("100"), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("100")},
            ],
        )
        self.assertEqual(entry.currency, self.usd)
        self.assertEqual(entry.exchange_rate, Decimal("48.500000"))
        bank_line = JournalLine.objects.get(entry=entry, account=self.bank)
        self.assertEqual(bank_line.debit_fc, Decimal("100.00"))
        self.assertEqual(bank_line.debit, Decimal("4850.00"))
        # ميزان المراجعة بالأساسي.
        tb = trial_balance(self.company)
        row = next(r for r in tb["rows"] if r["code"] == "1010")
        self.assertEqual(row["debit"], Decimal("4850.00"))


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class RevaluationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.today = clock_today()
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("48.50")
        )
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيداع دولاري",
            currency=self.usd,
            lines=[
                {"account": self.bank, "debit_fc": Decimal("100"), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("100")},
            ],
        )

    def test_revaluation_preview_and_post(self):
        # السعر يرتفع إلى 50: البنك 100$ يجب أن يساوي 5000 لا 4850.
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=self.today + datetime.timedelta(days=1),
            rate=Decimal("50"),
        )
        as_of = self.today + datetime.timedelta(days=1)
        preview = revaluation_preview(self.company, self.usd, as_of)
        self.assertEqual(preview["total_difference"], "150.00")
        self.assertEqual(preview["details"][0]["account_code"], "1010")
        entry, _ = revalue_currency(self.company, self.usd, as_of, user=self.user)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.source_type, "fx_revaluation")
        lines = {l.account.code: (l.debit, l.credit) for l in entry.lines.all()}
        self.assertEqual(lines["1010"], (Decimal("150.00"), Decimal("0")))
        self.assertEqual(lines["4720"], (Decimal("0"), Decimal("150.00")))
        # إعادة التشغيل بالسعر نفسه: لا فرق ولا قيد جديد.
        entry2, preview2 = revalue_currency(self.company, self.usd, as_of, user=self.user)
        self.assertIsNone(entry2)
        self.assertEqual(preview2["total_difference"], "0.00")

    def test_revaluation_without_rate_refused(self):
        # عملة بلا أي سعر مسجَّل: المعاينة مرفوضة.
        eur = get_or_create_currency("EUR")
        with self.assertRaises(ValueError):
            revaluation_preview(self.company, eur, self.today)


class ForeignInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.today = str(datetime.date.today())
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date.today(), rate=Decimal("48.50")
        )

    def _purchase_body(self, **extra):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "10", "unit_cost": "100", "tax_rate": "10"}],
        }
        body.update(extra)
        return body

    def test_fc_purchase_invoice_without_rate_refused(self):
        eur = get_or_create_currency("EUR")
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(currency=eur.pk), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PurchaseInvoice.objects.count(), 0)

    def test_fc_purchase_invoice_totals_and_journal(self):
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(currency=self.usd.pk), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # 10 × 100$ = 1000$ صافي + 100$ ضريبة = 1100$؛ بالأساسي ×48.5.
        self.assertEqual(resp.data["total_fc"], "1100.00")
        self.assertEqual(resp.data["total"], "53350.00")
        self.assertEqual(resp.data["subtotal"], "48500.00")
        self.assertEqual(resp.data["tax_total"], "4850.00")
        inv_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{inv_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        inv = PurchaseInvoice.objects.get(pk=inv_id)
        entry = inv.journal_entry
        self.assertEqual(entry.currency, self.usd)
        lines = {l.account.code: l for l in entry.lines.all()}
        self.assertEqual(lines["2000"].credit, Decimal("53350.00"))
        self.assertEqual(lines["2000"].credit_fc, Decimal("1100.00"))
        self.assertEqual(lines["1200"].debit, Decimal("48500.00"))
        # المخزون مقيَّم بالأساسي (10 × 4850)، لا بالدولار كأنه جنيه.
        from retail.models import Stock

        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("10"))

    def test_purchase_wht_posts_to_2130(self):
        resp = self.client.post(
            "/api/purchasing/invoices/", self._purchase_body(currency=self.usd.pk, wht_rate="1"), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # خصم المنبع 1% من الصافي 1000$ = 10$ = 485 جنيه.
        self.assertEqual(resp.data["wht_amount_fc"], "10.00")
        self.assertEqual(resp.data["wht_amount"], "485.00")
        inv_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{inv_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        inv = PurchaseInvoice.objects.get(pk=inv_id)
        lines = {l.account.code: l for l in inv.journal_entry.lines.all()}
        self.assertEqual(lines["2130"].credit, Decimal("485.00"))
        self.assertEqual(lines["2000"].credit, Decimal("52865.00"))
        from purchasing.services import supplier_outstanding

        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("52865.00"))

    def test_fc_purchase_return_supported(self):
        # مرتجع فاتورة دولارية مدعوم: يُرحَّل بقيمته الدفترية مع فرق العملة.
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(currency=self.usd.pk), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        inv_id = resp.data["id"]
        self.client.post(f"/api/purchasing/invoices/{inv_id}/post/", {}, format="json")
        pi = PurchaseInvoice.objects.get(pk=inv_id)
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": pi.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": pi.lines.first().pk,
                    "quantity": "1",
                    "unit_cost": "100",
                    "tax_rate": "10",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")

    def test_fc_sales_invoice_totals(self):
        # مخزون أولًا عبر فاتورة شراء بالأساسي.
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # فاتورة بيع دولارية: 2 × 100$ = 200$ + ضريبة 10% = 220$.
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": self.today,
                "payment_method": "CREDIT",
                "currency": self.usd.pk,
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": "2",
                        "unit_price": "100",
                        "tax_rate": "10",
                        "discount_amount": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["total_fc"], "220.00")
        self.assertEqual(resp.data["total"], "10670.00")
        self.assertEqual(resp.data["exchange_rate"], "48.500000")

    def test_sales_wht_reduces_receivable(self):
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": self.today,
                "payment_method": "CREDIT",
                "wht_rate": "1",
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": "2",
                        "unit_price": "100",
                        "tax_rate": "0",
                        "discount_amount": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # صافي 200 جنيه → خصم منبع 2 جنيه.
        self.assertEqual(resp.data["wht_amount"], "2.00")
        inv = SalesInvoice.objects.get(pk=resp.data["id"])
        from retail.services import customer_outstanding

        # المستحق بعد الاعتماد والترحيل = 198 لا 200.
        approver = User.objects.create_user(
            username="approver",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        from permissions.services import assign_role, seed_default_roles

        roles = seed_default_roles(self.company)
        assign_role(approver, roles["admin"], self.company, self.branch)
        client2 = APIClient()
        client2.force_authenticate(user=approver)
        client2.post(f"/api/retail/invoices/{inv.pk}/submit/", {}, format="json")
        client2.post(f"/api/retail/invoices/{inv.pk}/approve/", {}, format="json")
        resp = client2.post(f"/api/retail/invoices/{inv.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        inv.refresh_from_db()
        lines = {l.account.code: l for l in inv.journal_entry.lines.all()}
        self.assertEqual(lines["1100"].debit, Decimal("198.00"))
        self.assertEqual(lines["1140"].debit, Decimal("2.00"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("198.00"))
