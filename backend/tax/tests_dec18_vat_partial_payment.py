"""سداد إقرار القيمة المضافة على دفعات + إلغاء دفعة (١٨ ديسمبر ٢٠٢٦).

السيناريوهات المطلوبة: سداد كامل · سداد جزئي مرة · سدادان جزئيان ·
سداد جزئي ثم إلغاء · رصيد دائن مرحّل — والميزان مدين = دائن في كل حالة.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import User
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from tax.models import VatReturn, VatReturnPayment
from tax.services import (
    cancel_vat_payment,
    reverse_vat_settlement,
    create_vat_return,
    pay_vat_return,
    seed_tax_codes,
    settle_vat_return,
    settle_vat_return_by_offset,
    submit_vat_return,
    vat_account_balance,
)
from tax.tests import make_company
from treasury.models import TreasuryAccount


class VatPartialPaymentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # فترة مكتملة (الشهر السابق) — التقديم مرفوض عن شهر لم ينتهِ.
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.month_start = self.today.replace(day=1)
        self.month_end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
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
        codes = seed_tax_codes(self.company)
        self.code_14 = next(c for c in codes if c.code == "VAT-14")
        roles = seed_default_roles(self.company)
        self.approver = User.objects.create_user(
            username="approver",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)

    # ————— أدوات —————
    def _post_sale(self, qty="10", unit_price="1000"):
        customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        body = {
            "branch": self.branch.pk,
            "customer": customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": qty, "price": unit_price, "tax_code": self.code_14.pk}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.assertEqual(
            self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json").status_code, 200
        )
        self.client.force_authenticate(user=self.approver)
        self.assertEqual(
            self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json").status_code, 200
        )
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _stock_product(self, qty="10"):
        """مخزون للصنف بضريبة صفر — لا يغيّر صافي الإقرار."""
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(
            self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json").status_code, 200
        )

    def _filed_return(self):
        """إقرار مقدَّم مستحق = 1,400 (مبيعات 10,000 × 14%)."""
        self._stock_product()
        self._post_sale()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("1400.00"))
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        return vat

    def _assert_balanced(self):
        """الميزان بعد كل سيناريو: مجموع المدين = مجموع الدائن في كل قيد."""
        from accounting.models import JournalEntry, JournalLine

        for entry in JournalEntry.objects.filter(company=self.company):
            totals = JournalLine.objects.filter(entry=entry).aggregate(
                debit=__import__("django").db.models.Sum("debit"),
                credit=__import__("django").db.models.Sum("credit"),
            )
            self.assertEqual(totals["debit"] or Decimal("0"), totals["credit"] or Decimal("0"), entry.number)

    # ————— السيناريوهات —————
    def test_full_payment_through_pay(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="1400",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self.assertEqual(vat.remaining_amount, Decimal("0.00"))
        self.assertEqual(vat.payment_status, "PAID")
        # الحالة مشتقة من الدفعات: تمام السداد = SETTLED.
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        self.assertIsNotNone(vat.settlement_entry_id)
        self.assertIsNotNone(vat.settled_at)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("98600.00"))
        self._assert_balanced()

    def test_one_partial_payment_keeps_return_open(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("500.00"))
        self.assertEqual(vat.remaining_amount, Decimal("900.00"))
        self.assertEqual(vat.payment_status, "PARTIAL")
        # الحالة تبقى مقدَّمًا ما دام هناك باقٍ، والإقفال لا يقع قبل تمامه.
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertIsNone(vat.settlement_entry_id)
        self.assertIsNone(vat.settled_at)
        self.assertEqual(vat_account_balance(self.company), Decimal("900.00"))
        self._assert_balanced()

    def test_two_partial_payments_close_the_return(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        pay_vat_return(
            vat,
            amount="900",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self.assertEqual(vat.remaining_amount, Decimal("0.00"))
        self.assertEqual(vat.payment_status, "PAID")
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        self.assertIsNotNone(vat.settlement_entry_id)
        self.assertEqual(VatReturnPayment.objects.filter(vat_return=vat, cancelled_at__isnull=True).count(), 2)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("98600.00"))
        self._assert_balanced()

    def test_partial_payment_then_cancel_restores_balance(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        payment = vat.payments.get()
        cancel_vat_payment(payment, reason="خطأ في المبلغ", user=self.user)
        vat.refresh_from_db()
        payment.refresh_from_db()
        self.assertIsNotNone(payment.cancelled_at)
        self.assertEqual(payment.cancel_reason, "خطأ في المبلغ")
        self.assertEqual(vat.paid_amount, Decimal("0.00"))
        self.assertEqual(vat.remaining_amount, Decimal("1400.00"))
        self.assertEqual(vat.payment_status, "UNPAID")
        self.assertEqual(vat_account_balance(self.company), Decimal("1400.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        self._assert_balanced()
        # بعد الإلغاء يصح السداد من جديد.
        pay_vat_return(
            vat,
            amount="1400",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.payment_status, "PAID")

    def test_cancel_requires_reason(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        with self.assertRaises(ValueError):
            cancel_vat_payment(vat.payments.get(), reason="  ", user=self.user)

    def test_overpayment_rejected(self):
        vat = self._filed_return()
        with self.assertRaises(ValueError):
            pay_vat_return(
                vat,
                amount="1400.01",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))

    def test_payment_after_full_payment_rejected(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="1400",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        with self.assertRaises(ValueError):
            pay_vat_return(
                vat,
                amount="100",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )

    def test_payment_on_draft_rejected(self):
        self._stock_product()
        self._post_sale()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        with self.assertRaises(ValueError):
            pay_vat_return(
                vat,
                amount="100",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )

    def test_settle_after_partial_pays_only_the_remainder(self):
        """نداء التسوية بعد سداد جزء يسجّل الفرق فقط — لا المبلغ كله تاني."""
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self.assertEqual(vat.payment_status, "PAID")
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        self.assertEqual(VatReturnPayment.objects.filter(vat_return=vat, cancelled_at__isnull=True).count(), 2)
        self.cash.refresh_from_db()
        # 500 + 900 فقط — لا 500 + 1400.
        self.assertEqual(self.cash.current_balance, Decimal("98600.00"))
        self._assert_balanced()

    def test_offset_blocked_after_partial_payment(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        with self.assertRaises(ValueError):
            settle_vat_return_by_offset(vat, reason="عكس مستند", user=self.user)

    def test_full_settle_records_a_payment(self):
        """مسار التسوية الكاملة القديم يسجّل دفعةً أيضًا (سجل واحد للحقيقة)."""
        vat = self._filed_return()
        settle_vat_return(
            vat, treasury_account=self.cash, settlement_date=self.today, user=self.user, confirm_negative_treasury=True
        )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self.assertEqual(vat.payment_status, "PAID")
        self.assertEqual(vat.payments.count(), 1)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self._assert_balanced()

    def test_credit_balance_return_takes_no_payment(self):
        """رصيد دائن مرحّل: لا سداد نقدي — يُرحّل افتتاحيًا للشهر التالي."""
        # مشتريات فقط ⇒ ضريبة مدخلات 140 ⇒ صافي -140 (رصيد دائن).
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(
            self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json").status_code, 200
        )
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
        with self.assertRaises(ValueError):
            pay_vat_return(
                vat,
                amount="100",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )
        self.assertEqual(vat.payment_status, "NONE")
        self.assertEqual(vat.remaining_amount, Decimal("0.00"))
        self._assert_balanced()

    def test_duplicate_settlement_call_adds_no_payment(self):
        """نداء التسوية مرتين: التاني لا يضيف صف دفعة ولا يضاعف المسدَّد."""
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="1400",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        with self.assertRaises(ValueError):
            pay_vat_return(
                vat,
                amount="1400",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )
        vat.refresh_from_db()
        self.assertEqual(VatReturnPayment.objects.filter(vat_return=vat).count(), 1)
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("98600.00"))

    def test_sixty_forty_partial_settlements_close_the_return(self):
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="840",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.payment_status, "PARTIAL")
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        pay_vat_return(
            vat,
            amount="560",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self.assertEqual(vat.remaining_amount, Decimal("0.00"))
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self._assert_balanced()

    def test_reversal_clears_the_payment_and_allows_settling_again(self):
        """عكس التسوية يلغي دفعةً واحدة: المسدَّد صفر · SUBMITTED · الباقي = الصافي."""
        vat = self._filed_return()
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))

        reverse_vat_settlement(vat, user=self.user)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        self.assertEqual(vat.paid_amount, Decimal("0.00"))
        self.assertEqual(vat.remaining_amount, Decimal("1400.00"))
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        payment = VatReturnPayment.objects.get(vat_return=vat)
        self.assertIsNotNone(payment.cancelled_at)
        self.assertEqual(payment.cancel_reason, "عكس تسوية الإقرار")
        # الأثر باقٍ: الصف موجود ومربوط بقيد العكس، مش محذوف.
        self.assertIsNotNone(payment.reversal_entry_id)
        self.assertEqual(vat_account_balance(self.company), Decimal("1400.00"))

        # والتسوية تنجح تاني بعد العكس.
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        self.assertEqual(vat.paid_amount, Decimal("1400.00"))
        self._assert_balanced()

    def test_reversal_keeps_earlier_partial_payment(self):
        """عكس التسوية الخاتمة يرجّع الباقي للجزء السابق، لا للصفر."""
        vat = self._filed_return()
        pay_vat_return(
            vat,
            amount="500",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        pay_vat_return(
            vat,
            amount="900",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)

        reverse_vat_settlement(vat, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.paid_amount, Decimal("500.00"))
        self.assertEqual(vat.remaining_amount, Decimal("900.00"))
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(VatReturnPayment.objects.filter(vat_return=vat, cancelled_at__isnull=True).count(), 1)
        self._assert_balanced()

    # ————— الواجهة —————
    def test_api_pay_and_cancel_payment(self):
        vat = self._filed_return()
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat.pk}/pay/",
            {
                "amount": "600",
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "confirm_negative_treasury": True,
                "note": "دفعة أولى",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["payment_status"], "PARTIAL")
        self.assertEqual(resp.data["remaining_amount"], "800.00")
        payment_id = resp.data["payments"][0]["id"]

        resp = self.client.post(
            f"/api/tax/vat-returns/{vat.pk}/cancel-payment/",
            {"payment_id": payment_id, "reason": "خطأ إدخال"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["payment_status"], "UNPAID")
        self.assertEqual(resp.data["remaining_amount"], "1400.00")
        self.assertEqual(resp.data["payments"][0]["cancel_reason"], "خطأ إدخال")

    def test_api_pay_rejects_bad_date_and_account(self):
        vat = self._filed_return()
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat.pk}/pay/",
            {"amount": "100", "treasury_account": self.cash.pk, "payment_date": "not-a-date"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat.pk}/pay/",
            {"amount": "100", "treasury_account": 999999, "payment_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
