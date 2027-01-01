"""اختبارات التجزئة: ترحيل فاتورة + خصم مخزون + عكس + نقطة بيع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import accounting_settings, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession, Product, SalesInvoice, Stock
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    # الفترة المحاسبية: إنشاء الشركة يفتح سنة اليوم وحدها، وتستات كثيرة
    # تُرحّل مستندات مؤرخة بالسنة السابقة — بمجرد عبور رأس السنة تصير
    # «لا توجد فترة محاسبية مفتوحة تغطي هذا التاريخ». فتح السنة السابقة
    # والقادمة هنا إعداد اختبارات فقط: لا سلوك منتج يتغير، ولا تست يُخفَّف.
    from core.services import create_fiscal_year

    _current_year = timezone.localdate().year
    for _year in (_current_year - 1, _current_year, _current_year + 1):
        create_fiscal_year(company, _year)
    seed_default_chart(company)
    # بند ٣٢: استلام الشيك الوارد المؤجل يُرحّل «مدين أوراق قبض (1120) /
    # دائن العميل» — تربط الشركة الاختبارية الحساب كأن دليل حساباتها اتظبط.
    settings_row = accounting_settings(company)
    settings_row.notes_receivable_account = get_account(company, "1120")
    settings_row.save(update_fields=["notes_receivable_account"])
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


def make_approver(company, branch):
    """مستخدم ثانٍ بدور محاسب يملك retail:approve لاعتماد الفواتير."""
    roles = seed_default_roles(company)
    approver = User.objects.create_user(
        username="approver",
        password="<redacted>",
        role=User.Role.ACCOUNTANT,
        company=company,
        branch=branch,
    )
    assign_role(approver, roles["accountant"], company, branch)
    return approver


def submit_and_approve_invoice(client, invoice_id, approver):
    """إرسال فاتورة للاعتماد ثم اعتمادها بمستخدم ثانٍ (اعتماد الذات مرفوض)."""
    resp = client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
    assert resp.status_code == 200, resp.content
    client.force_authenticate(user=approver)
    resp = client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
    assert resp.status_code == 200, resp.content
    return resp


def invoice_fixtures(cls):
    """تهيئة فاتورة التجزئة على الكلاس — مشتركة بين الأصناف اللي بتعيد استخدامها."""
    cls.company, cls.branch, cls.user = make_company()
    cls.approver = make_approver(cls.company, cls.branch)
    cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
    cls.cash = TreasuryAccount.objects.create(
        company=cls.company,
        name="الصندوق",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(cls.company, "1000"),
    )
    cls.product = Product.objects.create(
        company=cls.company,
        name="صنف أ",
        sku="A1",
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
    )
    Stock.objects.create(
        company=cls.company,
        branch=cls.branch,
        product=cls.product,
        quantity=Decimal("10"),
    )
    cls.today = str(datetime.date.today())


class RetailInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        invoice_fixtures(cls)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.cash.refresh_from_db()
        self.product.refresh_from_db()

    def _create_invoice(self, quantity="2", payment_method="CREDIT"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": payment_method,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        if payment_method != "CREDIT":
            body["treasury_account"] = self.cash.pk
        return self.client.post("/api/retail/invoices/", body, format="json")

    def _stock(self):
        return Stock.objects.get(branch=self.branch, product=self.product).quantity

    def _post_approved(self, invoice_id):
        """اعتماد الفاتورة بمستخدم ثانٍ ثم ترحيلها بمنشئها."""
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")

    def test_create_draft_invoice(self):
        resp = self._create_invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "DRAFT")
        self.assertEqual(Decimal(resp.data["total"]), Decimal("200"))
        self.assertEqual(self._stock(), Decimal("10"))  # المسودة لا تخصم

    def test_post_invoice_decrements_stock_and_journal(self):
        resp = self._create_invoice()
        invoice_id = resp.data["id"]
        resp = self._post_approved(invoice_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(self._stock(), Decimal("8"))

        invoice = SalesInvoice.objects.get(pk=invoice_id)
        entry = invoice.journal_entry
        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = {(l.account.code, l.debit, l.credit) for l in entry.lines.all()}
        # مدين العملاء 200 / دائن مبيعات 200 / تكلفة 100 (مدين 5000، دائن 1200)
        self.assertIn(("1100", Decimal("200"), Decimal("0")), lines)
        self.assertIn(("4000", Decimal("0"), Decimal("200")), lines)
        self.assertIn(("5000", Decimal("100"), Decimal("0")), lines)
        self.assertIn(("1200", Decimal("0"), Decimal("100")), lines)

    def test_cash_invoice_debits_treasury(self):
        resp = self._create_invoice(payment_method="CASH")
        invoice_id = resp.data["id"]
        self._post_approved(invoice_id)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        codes = {l.account.code: l.debit for l in invoice.journal_entry.lines.all()}
        self.assertEqual(codes["1000"], Decimal("200"))

    def test_insufficient_stock_rejected(self):
        resp = self._create_invoice(quantity="99")
        invoice_id = resp.data["id"]
        resp = self._post_approved(invoice_id)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._stock(), Decimal("10"))
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)
        self.assertIsNone(invoice.journal_entry)

    def test_reverse_restores_stock(self):
        resp = self._create_invoice()
        invoice_id = resp.data["id"]
        self._post_approved(invoice_id)
        self.assertEqual(self._stock(), Decimal("8"))
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": "مرتجع كامل بعد الرفض"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self._stock(), Decimal("10"))
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        invoice.journal_entry.refresh_from_db()
        self.assertEqual(invoice.journal_entry.status, JournalEntry.Status.REVERSED)

    def test_pos_sale(self):
        PosSession.objects.create(company=self.company, branch=self.branch, treasury_account=self.cash)
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": self.product.pk, "quantity": 3}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(Decimal(resp.data["total"]), Decimal("300"))
        self.assertEqual(self._stock(), Decimal("7"))

    def test_invoice_number_sequence(self):
        # الرقم يُمنح عند الترحيل: المسودة بلا رقم، والتسلسل يتبع الترحيل.
        r1 = self._create_invoice()
        r2 = self._create_invoice()
        self.assertEqual(r1.data["number"], f"مسودة #{r1.data['id']}")
        self.assertEqual(r2.data["number"], f"مسودة #{r2.data['id']}")
        self._post_approved(r1.data["id"])
        self._post_approved(r2.data["id"])
        self.assertEqual(SalesInvoice.objects.get(pk=r1.data["id"]).number, "INV-00001")
        self.assertEqual(SalesInvoice.objects.get(pk=r2.data["id"]).number, "INV-00002")
        self.assertNotEqual(ChartOfAccount.objects.count(), 0)
