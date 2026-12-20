"""فتح إقرار قيمة مضافة أُقفل مقابل رصيد دائن (OFFSET) — ٢٠ ديسمبر ٢٠٢٦.

التصميم: `docs/design-vat-offset-2026-12-18.md` §٦. المقاصة لا تمسّ الدفتر،
ففتحها **إلغاء قرار** لا عكس قيد: لا قيد عكسي، ولا أثر في ٢١٠٠، والدفعة التي
أنشأتها المقاصة تُلغى (لا تُحذف) فتعود الحالة مشتقة من الدفعات الحيّة.

الأخطر في التصميم (§٥): الإقرارات اللاحقة قرأت أرقامها على أساس الإقفال،
فلا يُفتح سابق عليه لاحق مقدَّم أو مسدَّد.
"""

import datetime
from decimal import Decimal

from audit.models import AuditLog
from accounting.services import get_account
from core.models import User
from core.services import create_fiscal_year
from django.test import TestCase
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.models import RolePermission
from permissions.services import assign_role, seed_default_roles
from rest_framework.test import APIClient
from retail.models import Product
from tax.models import VatReturn, VatReturnPayment
from tax.services import (
    create_vat_return,
    reopen_vat_return_by_offset,
    reverse_vat_settlement,
    settle_vat_return,
    settle_vat_return_by_offset,
    submit_vat_return,
    vat_account_balance,
    vat_return_paid_amount,
)
from tax.tests import make_company
from treasury.models import TreasuryAccount

REASON = "الفاتورة عُكست بعد التقديم والرصيد صفر — الإقفال مقابل الرصيد الدائن"


class VatReopenOffsetTests(TestCase):
    """`TestCase` مستقل بلا وراثة من `VatReturnTests`.

    الوراثة كانت تعيد تشغيل تستات الأب العشرة فتختلط تستات الميزة بغيرها
    في العدد. هذا الـsetUp يبني نفس الأساس الذي تحتاجه الميزة فقط: شركة
    بدور admin، فرع، صندوق، صنف، ومورّد، وسنة مالية وفترة منتهية.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # فترة منتهية (آخر يوم في الشهر السابق): التقديم مرفوض عن شهر جارٍ.
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.month_start = self.today.replace(day=1)
        self.month_end = self.today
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
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        # فترة الإقفال (OFFSET) أقدم شهرًا من فترة `self.month_start`، حتى تبقى
        # الأخيرة (منتهية) صالحة لإقرار لاحق مقدَّم في اختبار §٦.٤.
        self.older_end = self.month_start - datetime.timedelta(days=1)
        self.older_start = self.older_end.replace(day=1)
        create_fiscal_year(self.company, self.older_start.year)

    # ————— أدوات —————
    def _stock_product(self, qty="10", invoice_date=None):
        """مخزون للصنف بضريبة صفر — لا يغيّر صافي الإقرار."""
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(invoice_date or self.today),
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(
            self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json").status_code,
            200,
        )

    def _sales_invoice(self, invoice_date, unit_price, qty="1"):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": unit_price, "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _reverse(self, invoice_id):
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/",
            {"reason": "عكس فاتورة بعد تقديم الإقرار — اختبار"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def _offset_return(self):
        """إقرار الفترة الأقدم مقدَّم (١٤٠ مستحق) ثم عُكست فاتورته ⇒ رصيد ٢١٠٠ صفر."""
        self._stock_product(invoice_date=self.older_end)
        invoice = self._sales_invoice(self.older_end, "1000.00")
        vat = create_vat_return(self.company, self.older_start, self.older_end, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("140.00"))
        submit_vat_return(vat, user=self.user)
        self._reverse(invoice["id"])
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        vat.refresh_from_db()
        settle_vat_return_by_offset(vat, reason=REASON, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)
        return vat

    def _reopen(self, vat, reason="سبب الفتح — اختبار"):
        return reopen_vat_return_by_offset(vat, reason=reason, user=self.user)

    def _reopen_audit(self, vat):
        return AuditLog.objects.filter(
            resource_type="vat_return",
            object_id=vat.pk,
            details__event="vat_return_offset_reopened",
        )

    # ————— §٦.١ —————
    def test_reopen_returns_to_submitted_with_no_ledger_effect(self):
        vat = self._offset_return()
        offset_payment = VatReturnPayment.objects.get(vat_return=vat, note="مقاصة مقابل رصيد دائن")
        self.assertIsNone(offset_payment.cancelled_at)
        self.assertEqual(vat_return_paid_amount(vat), Decimal("140.00"))

        self._reopen(vat)

        # الحالة والقرار: OFFSET ← SUBMITTED، وحقول القرار مصفّرة.
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(vat.offset_reason, "")
        self.assertIsNone(vat.offset_settled_at)
        self.assertIsNone(vat.offset_settled_by)
        # الدفعة أُلغيت ولم تُحذف (نفس عرف cancel_vat_payment).
        offset_payment.refresh_from_db()
        self.assertIsNotNone(offset_payment.cancelled_at)
        self.assertEqual(offset_payment.cancelled_by, self.user)
        self.assertEqual(offset_payment.cancel_reason, "فتح إقرار مقفل مقابل رصيد دائن")
        self.assertEqual(VatReturnPayment.objects.filter(vat_return=vat).count(), 1)
        # صفر أثر في ٢١٠٠، والمسدَّد يعود صفرًا.
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self.assertEqual(vat_return_paid_amount(vat), Decimal("0.00"))
        # سطر تدقيق واحد للفتح.
        self.assertEqual(self._reopen_audit(vat).count(), 1)
        entry = self._reopen_audit(vat).get()
        self.assertEqual(entry.action, "reopen")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.details["before"]["status"], VatReturn.Status.OFFSET)
        self.assertEqual(entry.details["after"]["status"], VatReturn.Status.SUBMITTED)
        self.assertEqual(entry.details["cancelled_payments"], 1)

    def test_reopen_requires_a_written_reason(self):
        vat = self._offset_return()
        with self.assertRaisesMessage(ValueError, "يحتاج سببًا مكتوبًا"):
            self._reopen(vat, reason="   ")
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)

    # ————— §٦.٢ —————
    def test_reopen_then_normal_cash_settlement_works(self):
        vat = self._offset_return()
        self._reopen(vat)
        # فاتورة جديدة تُعيد الالتزام إلى ٢١٠٠ (بتاريخ اليوم، وفترة الشهر
        # المقدَّم لا تقبل ترحيلًا جديدًا).
        self._sales_invoice(datetime.date.today(), "1000.00")
        self.assertEqual(vat_account_balance(self.company), Decimal("140.00"))

        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=datetime.date.today(),
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SETTLED)
        # الدفعة الملغاة لا تُحتسب: المسدَّد ١٤٠ مرة واحدة فقط.
        self.assertEqual(vat_return_paid_amount(vat), Decimal("140.00"))
        live = VatReturnPayment.objects.filter(vat_return=vat, cancelled_at__isnull=True)
        self.assertEqual(live.count(), 1)
        self.assertEqual(live.get().amount, Decimal("140.00"))
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))

    # ————— §٦.٣ —————
    def test_reopen_then_a_second_offset_is_allowed(self):
        vat = self._offset_return()
        self._reopen(vat)
        second = "السبب الثاني — إقفال بعد مراجعة الرصيد مرة أخرى"
        settle_vat_return_by_offset(vat, reason=second, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)
        self.assertEqual(vat.offset_reason, second)
        # القراران متقابلان في التدقيق: الأول محفوظ، والثاني مسجَّل.
        self.assertEqual(self._reopen_audit(vat).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(
                resource_type="vat_return",
                object_id=vat.pk,
                details__event="vat_return_offset_settled",
            ).count(),
            2,
        )
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self.assertEqual(vat_return_paid_amount(vat), Decimal("140.00"))

    # ————— §٦.٤ —————
    def test_reopen_rejected_when_a_later_return_was_submitted(self):
        vat = self._offset_return()
        # إقرار لاحق مقدَّم (الشهر السابق، منتهٍ): أرقامه صدرت على أساس الإقفال.
        self._sales_invoice(self.month_end, "1000.00")
        later = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(later, user=self.user)

        with self.assertRaisesMessage(ValueError, "لا يُفتح إقرار سُوّي بعده إقرار مقدَّم"):
            self._reopen(vat)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)
        self.assertEqual(vat.offset_reason, REASON)
        self.assertEqual(self._reopen_audit(vat).count(), 0)

    # ————— §٦.٥ —————
    def test_reopen_rejected_inside_a_closed_year(self):
        from core.models import Period

        vat = self._offset_return()
        period = Period.objects.get(
            fiscal_year__company=self.company,
            start_date__lte=self.older_end,
            end_date__gte=self.older_end,
        )
        period.is_closed = True
        period.save(update_fields=["is_closed"])

        with self.assertRaisesMessage(ValueError, "السنة المالية مقفولة"):
            self._reopen(vat)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)

    # ————— §٦.٦ —————
    def test_reopen_rejected_when_the_return_is_not_offset(self):
        self._stock_product()
        self._sales_invoice(self.today, "1000.00")
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "ليس مقفلًا مقابل رصيد دائن"):
            self._reopen(vat)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)

    # ————— §٦.٧ —————
    def test_reverse_settlement_on_offset_return_still_refused_and_points_to_reopen(self):
        vat = self._offset_return()
        with self.assertRaises(ValueError) as caught:
            reverse_vat_settlement(vat, user=self.user)
        message = str(caught.exception)
        # ما زالت مرفوضة (لا قيد تسوية نقدية)، والرسالة ترشد إلى مسار الفتح.
        self.assertIn("مقفل مقابل رصيد دائن", message)
        self.assertIn("reopen", message)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)

    # ————— §٦.٨ —————
    def test_balance_untouched_across_a_full_open_and_close_cycle(self):
        vat = self._offset_return()
        before = vat_account_balance(self.company)
        for _ in range(2):
            self._reopen(vat)
            self.assertEqual(vat_account_balance(self.company), before)
            self.assertEqual(vat_return_paid_amount(vat), Decimal("0.00"))
            settle_vat_return_by_offset(vat, reason=REASON, user=self.user)
            vat.refresh_from_db()
            self.assertEqual(vat_account_balance(self.company), before)

    # ————— الصلاحية (§٤): الأدوار المبذورة — admin و finance_manager وحدهما —————
    def test_seeded_roles_grant_it_to_admin_and_finance_manager_only(self):
        roles = seed_default_roles(self.company)

        def granted(code):
            return RolePermission.objects.filter(
                role=roles[code], permission__module__code="tax", permission__action="vat_reopen_offset"
            ).exists()

        self.assertTrue(granted("admin"))
        self.assertTrue(granted("finance_manager"))
        # المحاسب المبذور عنده tax:manage أصلًا — لو أخذ الفتح معه لصار
        # الفصل شكليًا على مستوى الأدوار (قرار المالك ٢٠/١٢).
        self.assertFalse(granted("accountant"))
        self.assertTrue(
            RolePermission.objects.filter(
                role=roles["accountant"], permission__module__code="tax", permission__action="manage"
            ).exists()
        )

    # ————— الصلاحية (§٤): فتح إقرار قرار مستقل عن tax:manage —————
    def test_reopen_offset_needs_its_own_permission(self):
        vat = self._offset_return()
        roles = seed_default_roles(self.company)
        RolePermission.objects.filter(
            role=roles["admin"], permission__module__code="tax", permission__action="vat_reopen_offset"
        ).delete()
        restricted = User.objects.create_user(
            username="tax_admin_without_reopen",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(restricted, roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=restricted)

        resp = client.post(f"/api/tax/vat-returns/{vat.pk}/reopen_offset/", {"reason": "اختبار"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.OFFSET)

        # نفس المستخدم يملك tax:manage: إجراء المقاصة يمرّ من بوابة الصلاحية
        # (ويُرفض بحارس السبب 400، لا 403).
        resp = client.post(f"/api/tax/vat-returns/{vat.pk}/offset/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
