"""مشتريات: فائض وهمي في أعمار الموردين بعد استرداد مرتجع + تاريخ قيد العكس.

بندان من مراجعة ٢٦ ديسمبر (موديول المشتريات):
١) متوسط: فاتورة 200 سُددت نقدًا، ثم مرتجع كلي 200، ثم استرداد نقدي 200.
   المستحق الفرعي والدفتر 2000 صفر، لكن أعمار الموردين كانت تعرض «فائض
   سداد 200» وصافي −200 لأن خريطة السداد تحسب الفائض = التخصيص الصريح −
   (الإجمالي − المرتجعات) ولا تخصم الاسترداد المرحّل.
٢) منخفض: `entry_date` في عكس فاتورة الشراء كان يُقبل ويُتجاهل، فيُؤرَّخ
   قيد العكس بيوم التنفيذ لا بالتاريخ المرسل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import SupplierRefund
from procurement.services import post_supplier_refund
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import purchase_invoice_payment_map, reverse_purchase_invoice
from reports.services import ap_aging
from retail.models import Product
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة مشتريات")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class PurchasingFollowupTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="PUR-1",
            purchase_price=Decimal("200"),
            sale_price=Decimal("300"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.today = datetime.date(2026, 3, 10)

    def _posted_invoice(self, unit_cost="200", invoice_date=None, post=True):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(invoice_date or self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": unit_cost, "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        if post:
            resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def _pay_supplier(self, invoice, amount):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "amount": amount,
                "allocations_input": [{"invoice": invoice.pk, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _posted_return(self, invoice):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": invoice.pk,
            "return_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": "1",
                    "unit_cost": "200",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=return_id)

    def _refund(self, purchase_return, amount):
        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=self.today,
            amount=Decimal(amount),
        )
        return post_supplier_refund(refund, user=self.user)

    def test_refunded_return_leaves_no_phantom_excess_in_aging(self):
        invoice = self._posted_invoice()
        self._pay_supplier(invoice, "200")
        purchase_return = self._posted_return(invoice)
        self._refund(purchase_return, "200")

        # الدفتر صفر والفاتورة مسددة ومرتجعة.
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))
        invoice.refresh_from_db()
        payment = purchase_invoice_payment_map(self.company, [invoice], as_of_date=self.today)[invoice.pk]
        self.assertEqual(Decimal(payment["excess_amount"]), Decimal("0.00"), "الاسترداد يعكس فائض المرتجع")

        payload = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(payload["advances"]), Decimal("0.00"), "لا فائض سداد وهمي")
        self.assertEqual(Decimal(payload["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["net_total"]), Decimal("0.00"), "صافي 2000 صفر")

    def test_reversal_honours_entry_date(self):
        invoice = self._posted_invoice(invoice_date=datetime.date(2026, 2, 1))
        reversal_date = datetime.date(2026, 2, 5)
        resp = self.client.post(
            f"/api/purchasing/invoices/{invoice.pk}/reverse/", {"entry_date": str(reversal_date)}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        reversal = invoice.journal_entry.reversals.first()
        self.assertIsNotNone(reversal)
        self.assertEqual(reversal.entry_date, reversal_date, "قيد العكس يأخذ التاريخ المرسل")

    def test_reversal_rejects_bad_entry_date(self):
        invoice = self._posted_invoice(invoice_date=datetime.date(2026, 2, 1))
        resp = self.client.post(
            f"/api/purchasing/invoices/{invoice.pk}/reverse/", {"entry_date": "2026-13-45"}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED, "لا عكس بتاريخ غير صالح")

    def test_reversal_without_entry_date_uses_today(self):
        invoice = self._posted_invoice(invoice_date=datetime.date(2026, 2, 1))
        reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        reversal = invoice.journal_entry.reversals.first()
        self.assertEqual(reversal.entry_date, datetime.date.today())
