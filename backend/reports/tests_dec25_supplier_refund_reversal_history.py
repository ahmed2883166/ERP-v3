"""استرداد نقدي عُكس في فبراير كان يمحو أثره من كشف يناير بأثر رجعي.

العيب: كشف المورّد كان يقرأ الاستردادات بشرط `status=POSTED` وقيدٍ مرحّل،
فعكس استرداد يناير في فبراير يُخرج المستند من الكشف في كل الفترات — يناير
نفسه يفقد الاسترداد الذي كان حركة صحيحة وقتها، بينما رصيد 2000 في الأستاذ
يحتفظ به (قيد يناير قائم، وقيد العكس مؤرخ فبراير). بقية المسارات (فاتورة
شراء، دفعة، مرتجع، استهلاك سلفة) تعرض الأصل بتاريخه والعكس بتاريخه.

الإصلاح: الاسترداد يدخل بنفس نمط `_moves` — الأصل في تاريخه وكل قلبة عكس
بتاريخها — فلا يختفي أثر من شهره، ويظهر العكس في شهره.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import SupplierRefund
from procurement.services import post_supplier_refund, reverse_supplier_refund
from purchasing.models import PurchaseInvoice, PurchaseReturn
from reports.services import _ledger_balance_as_of, partner_statement
from retail.models import Product
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

JAN5 = datetime.date(2026, 1, 5)
JAN10 = datetime.date(2026, 1, 10)
JAN15 = datetime.date(2026, 1, 15)
JAN20 = datetime.date(2026, 1, 20)
JAN31 = datetime.date(2026, 1, 31)
FEB1 = datetime.date(2026, 2, 1)
FEB10 = datetime.date(2026, 2, 10)
FEB28 = datetime.date(2026, 2, 28)


def make_company():
    company = create_company_with_setup(name="شركة عكس الاسترداد النقدي")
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


class SupplierRefundReversalHistoryTests(TestCase):
    """فاتورة 1,140 في يناير ← سداد ← مرتجع ← استرداد نقدي 600 ← عكس في فبراير."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="RF-1", purchase_price=Decimal("1000"), sale_price=Decimal("1500")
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
        self.invoice = self._post_invoice()
        self._pay_invoice()
        self.purchase_return = self._post_return()
        self.refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=self.purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=JAN20,
            amount=Decimal("600"),
        )
        post_supplier_refund(self.refund, user=self.user)

    # -- مساعدات -------------------------------------------------------
    def _post_invoice(self):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(JAN5),
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        resp = self.client.post(f"/api/purchasing/invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return invoice

    def _pay_invoice(self):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(JAN10),
                "amount": "1140",
                "allocations_input": [{"invoice": self.invoice.pk, "amount": "1140"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _post_return(self):
        resp = self.client.post(
            "/api/purchasing/returns/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_invoice": self.invoice.pk,
                "return_date": str(JAN15),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": self.invoice.lines.first().pk,
                        "quantity": "1",
                        "unit_cost": "1000",
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        purchase_return = PurchaseReturn.objects.get(pk=resp.data["id"])
        resp = self.client.post(f"/api/purchasing/returns/{purchase_return.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return purchase_return

    def _reverse_refund_in_february(self):
        # عكس الاسترداد يقع في فبراير: التاريخ الافتراضي لقيد العكس هو يوم
        # العكس الفعلي، فيُثبَّت هنا على 2026-02-10 بدل تاريخ تشغيل التست.
        with patch("accounting.services.clock_today", return_value=FEB10):
            reverse_supplier_refund(self.refund, user=self.user)
        self.refund.refresh_from_db()
        self.assertEqual(self.refund.status, SupplierRefund.Status.REVERSED)

    def _gl_2000(self, as_of):
        """رصيد 2000 في الدفتر (دائن موجب) حتى تاريخ — نطاق الشركة."""
        return (-_ledger_balance_as_of(self.company, "2000", as_of)).quantize(Decimal("0.01"))

    def _statement(self, date_from, date_to):
        return partner_statement(self.company, "supplier", self.supplier, date_from, date_to)

    def _refund_lines(self, statement):
        return [line for line in statement["lines"] if "استرداد نقدي" in line["doc_type"]]

    # -- التستات -------------------------------------------------------
    def test_january_statement_keeps_the_refund_after_a_february_reversal(self):
        before = self._statement(JAN5, JAN31)
        self.assertEqual(Decimal(before["closing_balance"]), Decimal("-540.00"))
        self.assertEqual(len(self._refund_lines(before)), 1)
        self.assertEqual(Decimal(self._gl_2000(JAN31)), Decimal("-540.00"))

        self._reverse_refund_in_february()

        after = self._statement(JAN5, JAN31)
        # الاسترداد كان حركة صحيحة في يناير: يبقى في كشف يناير، ورصيد
        # 31 يناير لا يتغيّر بعكس وقع في فبراير.
        self.assertEqual(
            [line["date"] for line in self._refund_lines(after)],
            [str(JAN20)],
            "عكس فبراير محا أثر استرداد يناير من كشف يناير",
        )
        self.assertEqual(Decimal(after["closing_balance"]), Decimal("-540.00"))
        self.assertEqual(Decimal(self._gl_2000(JAN31)), Decimal("-540.00"))
        self.assertEqual(Decimal(after["closing_balance"]), self._gl_2000(JAN31))

    def test_february_statement_shows_the_reversal_on_its_own_date(self):
        self._reverse_refund_in_february()

        february = self._statement(FEB1, FEB28)
        reversal_lines = self._refund_lines(february)
        self.assertEqual(
            [(line["date"], line["doc_type"], line["debit"]) for line in reversal_lines],
            [(str(FEB10), "عكس استرداد نقدي من المورّد", "600.00")],
        )
        # الافتتاحي في فبراير هو رصيد ما قبل الفترة كما كان في 31 يناير.
        self.assertEqual(Decimal(february["opening_balance"]), Decimal("-540.00"))
        self.assertEqual(Decimal(february["closing_balance"]), Decimal("-1140.00"))
        self.assertEqual(Decimal(february["closing_balance"]), self._gl_2000(FEB28))

    def test_statement_matches_ledger_2000_at_both_month_ends(self):
        self._reverse_refund_in_february()

        for date_from, date_to in ((JAN5, JAN31), (FEB1, FEB28)):
            statement = self._statement(date_from, date_to)
            self.assertEqual(
                Decimal(statement["closing_balance"]),
                self._gl_2000(date_to),
                f"كشف {date_from} — {date_to} لا يطابق رصيد 2000 في نفس التاريخ",
            )
        # الترابط بين الشهرين: ختام يناير = افتتاح فبراير.
        self.assertEqual(
            Decimal(self._statement(JAN5, JAN31)["closing_balance"]),
            Decimal(self._statement(FEB1, FEB28)["opening_balance"]),
        )

    def test_refund_without_reversal_keeps_its_behaviour(self):
        january = self._statement(JAN5, JAN31)
        self.assertEqual(Decimal(january["closing_balance"]), Decimal("-540.00"))
        self.assertEqual(Decimal(january["closing_balance"]), self._gl_2000(JAN31))
        february = self._statement(FEB1, FEB28)
        self.assertEqual(self._refund_lines(february), [])
        self.assertEqual(Decimal(february["closing_balance"]), Decimal("-540.00"))
        self.assertEqual(Decimal(february["closing_balance"]), self._gl_2000(FEB28))
