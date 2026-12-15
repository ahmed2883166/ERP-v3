"""fixes26c: أربعة ضوابط في إقرار القيمة المضافة.

1) الحذف للمسودة وحدها: إقرار مقدَّم/مسوّى لا يُحذف فيترك سجل تقديمه
   وقيد تسويته بلا مستند.
2) لا تقديم عن فترة لم تنتهِ — الشهر الجاري قد تدخله فواتير بعد التقديم.
3) تأكيد الرصيد السالب يُمرَّر من جسم الطلب نفسه لا من الوسيط وحده.
4) تسوية بمبلغ بلا سبب مرفوضة، ومسح سبب تسوية قائمة مرفوض.

وإقفال الحذف نفسه في Django admin (has_delete_permission).
"""

import calendar
import datetime
from decimal import Decimal

from django.contrib import admin
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from alerts.models import TaxFilingRecord
from core.models import User
from permissions.services import assign_role, seed_default_roles
from tax import tests as tax_tests
from tax.admin import VatReturnAdmin
from tax.models import VatReturn
from tax.services import create_vat_return, settle_vat_return, submit_vat_return
from treasury.models import TreasuryAccount


class VatReturnGuardTests(TestCase):
    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)

    _post_purchase = tax_tests.VatReturnTests._post_purchase

    def _draft(self):
        return create_vat_return(self.company, self.month_start, self.month_end, user=self.user)

    def _submitted(self, adjustment="0"):
        """إقرار مقدَّم عن الشهر المكتمل: ضريبة مدخلات 140، صافي = التسوية − 140."""
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        if Decimal(adjustment) != 0:
            VatReturn.objects.filter(pk=vat.pk).update(
                adjustment=Decimal(adjustment),
                adjustment_reason="تسوية اختبار",
            )
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        return vat

    # -- 1) الحذف للمسودة وحدها ---------------------------------------------
    def test_draft_return_can_be_deleted(self):
        vat = self._draft()
        resp = self.client.delete(f"/api/tax/vat-returns/{vat.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(VatReturn.objects.filter(pk=vat.pk).exists())

    def test_submitted_return_cannot_be_deleted(self):
        vat = self._submitted()
        record_id = vat.filed_record_id
        self.assertIsNotNone(record_id)
        resp = self.client.delete(f"/api/tax/vat-returns/{vat.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مقدَّم", str(resp.data))
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        # سجل التقديم في التقويم الضريبي باقٍ مربوطًا بالإقرار.
        self.assertEqual(vat.filed_record_id, record_id)
        self.assertTrue(TaxFilingRecord.objects.filter(pk=record_id).exists())

    def test_settled_return_cannot_be_deleted(self):
        vat = self._submitted()
        settle_vat_return(
            vat, treasury_account=self.cash, settlement_date=self.month_end, user=self.user, allow_credit_refund=True
        )
        vat.refresh_from_db()
        entry_id = vat.settlement_entry_id
        self.assertIsNotNone(entry_id)
        resp = self.client.delete(f"/api/tax/vat-returns/{vat.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(VatReturn.objects.filter(pk=vat.pk).exists())
        self.assertTrue(JournalEntry.objects.filter(pk=entry_id).exists())

    # -- 2) لا تقديم عن فترة لم تنتهِ ---------------------------------------
    def test_submit_rejects_current_month(self):
        today = datetime.date.today()
        start = today.replace(day=1)
        end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        vat = create_vat_return(self.company, start, end, user=self.user)
        with self.assertRaisesMessage(ValueError, "لم تنتهِ"):
            submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.DRAFT)
        self.assertIsNone(vat.filed_record_id)
        self.assertFalse(TaxFilingRecord.objects.filter(company=self.company).exists())

    def test_submit_api_rejects_current_month(self):
        today = datetime.date.today()
        start = today.replace(day=1)
        end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        vat = create_vat_return(self.company, start, end, user=self.user)
        resp = self.client.post(f"/api/tax/vat-returns/{vat.pk}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لم تنتهِ", str(resp.data))
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.DRAFT)

    def test_submit_rejects_period_ending_today(self):
        # آخر يوم في الفترة هو اليوم نفسه: الفترة لم تكتمل بعد.
        today = datetime.date.today()
        vat = VatReturn.objects.create(
            company=self.company,
            period_key=today.strftime("%Y-%m"),
            period_start=today.replace(day=1),
            period_end=today,
            status=VatReturn.Status.DRAFT,
        )
        with self.assertRaisesMessage(ValueError, "لم تنتهِ"):
            submit_vat_return(vat, user=self.user)

    def test_submit_accepts_finished_period(self):
        vat = self._submitted()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertIsNotNone(vat.filed_record_id)

    # -- 3) تأكيد الرصيد السالب من الطلب ------------------------------------
    def test_settle_reads_negative_treasury_confirmation_from_form_body(self):
        vat = self._submitted(adjustment="5000")  # مستحق 4860 على رصيد 1000
        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        url = f"/api/tax/vat-returns/{vat.pk}/settle/"
        body = {"treasury_account": bank.pk, "settlement_date": str(self.month_end)}
        # بلا تأكيد: 409 ولا قيد.
        resp = self.client.post(url, body, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        # التأكيد في جسم form-encoded (لا يقرأه وسيط الترويسة/JSON) يمر.
        resp = self.client.post(url, {**body, "confirm_negative_treasury": "true"}, format="multipart")
        self.assertEqual(resp.status_code, 200, resp.content)
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)
        self.assertEqual(TreasuryAccount.objects.get(pk=bank.pk).current_balance, Decimal("-3860.00"))

    def test_settle_ignores_false_confirmation(self):
        vat = self._submitted(adjustment="5000")
        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat.pk}/settle/",
            {"treasury_account": bank.pk, "settlement_date": str(self.month_end), "confirm_negative_treasury": "false"},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)

    # -- 4) سبب التسوية إلزامي ----------------------------------------------
    def test_adjustment_without_reason_rejected(self):
        vat = self._draft()
        resp = self.client.patch(f"/api/tax/vat-returns/{vat.pk}/", {"adjustment": "10"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سبب التسوية", str(resp.data))
        vat.refresh_from_db()
        self.assertEqual(vat.adjustment, Decimal("0.00"))
        self.assertEqual(vat.net_payable, Decimal("0.00"))

    def test_blank_reason_rejected(self):
        vat = self._draft()
        resp = self.client.patch(
            f"/api/tax/vat-returns/{vat.pk}/",
            {"adjustment": "10", "adjustment_reason": "   "},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        vat.refresh_from_db()
        self.assertEqual(vat.adjustment, Decimal("0.00"))

    def test_clearing_reason_of_existing_adjustment_rejected(self):
        vat = self._draft()
        VatReturn.objects.filter(pk=vat.pk).update(adjustment=Decimal("10"), adjustment_reason="فروق")
        resp = self.client.patch(f"/api/tax/vat-returns/{vat.pk}/", {"adjustment_reason": ""}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        vat.refresh_from_db()
        self.assertEqual(vat.adjustment_reason, "فروق")

    def test_adjustment_with_reason_saved(self):
        vat = self._draft()
        resp = self.client.patch(
            f"/api/tax/vat-returns/{vat.pk}/",
            {"adjustment": "10", "adjustment_reason": "فروق تقريب"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["adjustment_reason"], "فروق تقريب")
        self.assertEqual(resp.data["net_payable"], "10.00")

    def test_zero_adjustment_needs_no_reason(self):
        vat = self._draft()
        resp = self.client.patch(f"/api/tax/vat-returns/{vat.pk}/", {"adjustment": "0"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["net_payable"], "0.00")


class VatReturnAdminDeleteGuardTests(TestCase):
    """نفس ضابط الحذف من باب Django admin: المسودة وحدها، وبلا حذف جماعي."""

    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)
        self.root = User.objects.create_superuser(
            username="root-26c",
            password="Root26cPass",
            email="root26c@example.com",
        )
        self.client.force_login(self.root)
        self.model_admin = VatReturnAdmin(VatReturn, admin.site)
        self.request = RequestFactory().get("/admin/tax/vatreturn/")
        self.request.user = self.root

    _post_purchase = tax_tests.VatReturnTests._post_purchase

    def _draft(self):
        return create_vat_return(self.company, self.month_start, self.month_end, user=self.user)

    def _submitted(self):
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        return vat

    def test_admin_permission_follows_status(self):
        vat = self._draft()
        self.assertTrue(self.model_admin.has_delete_permission(self.request, vat))
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        self.assertFalse(self.model_admin.has_delete_permission(self.request, vat))

    def test_admin_bulk_delete_permission_refused(self):
        # obj=None = «حذف المحدد» من القائمة: قد يشمل إقرارًا مقدَّمًا.
        self.assertFalse(self.model_admin.has_delete_permission(self.request))

    def test_admin_refuses_deleting_submitted_return(self):
        vat = self._submitted()
        record_id = vat.filed_record_id
        resp = self.client.post(f"/admin/tax/vatreturn/{vat.pk}/delete/", {"post": "yes"})
        self.assertEqual(resp.status_code, 403)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(vat.filed_record_id, record_id)

    def test_admin_deletes_draft_return(self):
        vat = self._draft()
        resp = self.client.post(f"/admin/tax/vatreturn/{vat.pk}/delete/", {"post": "yes"})
        self.assertEqual(resp.status_code, 302, resp.content)
        self.assertFalse(VatReturn.objects.filter(pk=vat.pk).exists())


class VatReturnCompanyWideWriteTests(TestCase):
    """إقرار القيمة المضافة على مستوى الشركة كلها: كتابته لصاحب نطاق كل
    الفروع (أو مدير الشركة) لا لمحاسب فرع واحد يملك tax:manage."""

    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)
        roles = seed_default_roles(self.company)
        self.accountant = User.objects.create_user(
            username="acc-26c",
            password="Acc26cPass",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch)
        self.acc_client = APIClient()
        self.acc_client.force_authenticate(user=self.accountant)

    _post_purchase = tax_tests.VatReturnTests._post_purchase

    def _draft(self):
        return create_vat_return(self.company, self.month_start, self.month_end, user=self.user)

    def test_branch_accountant_cannot_create(self):
        resp = self.acc_client.post(
            "/api/tax/vat-returns/",
            {"period_start": str(self.month_start), "period_end": str(self.month_end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(VatReturn.objects.filter(company=self.company).exists())

    def test_branch_accountant_cannot_update_or_delete(self):
        vat = self._draft()
        resp = self.acc_client.patch(
            f"/api/tax/vat-returns/{vat.pk}/",
            {"adjustment": "10", "adjustment_reason": "تسوية"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.acc_client.delete(f"/api/tax/vat-returns/{vat.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(VatReturn.objects.filter(pk=vat.pk).exists())

    def test_branch_accountant_cannot_refresh_or_submit(self):
        vat = self._draft()
        for path in ("refresh", "submit"):
            resp = self.acc_client.post(f"/api/tax/vat-returns/{vat.pk}/{path}/", {}, format="json")
            self.assertEqual(resp.status_code, 403, (path, resp.content))
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.DRAFT)
        self.assertIsNone(vat.filed_record_id)

    def test_branch_accountant_cannot_settle(self):
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        resp = self.acc_client.post(
            f"/api/tax/vat-returns/{vat.pk}/settle/",
            {"treasury_account": self.cash.pk, "settlement_date": str(self.month_end), "allow_credit_refund": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)

    def test_branch_accountant_has_no_read_access(self):
        """قرار صاحب النظام (wave6): الإقرار مستند على مستوى الشركة كلها،
        فمستخدم مربوط بفرع لا يقرأه ولا يمعاينه — كانت القراءة متاحة
        بـtax:view وحدها، وصار الحارس على مستوى الشركة (لا دور فرع)."""
        vat = self._draft()
        self.assertEqual(self.acc_client.get("/api/tax/vat-returns/").status_code, 403)
        self.assertEqual(self.acc_client.get(f"/api/tax/vat-returns/{vat.pk}/").status_code, 403)
        resp = self.acc_client.get(
            "/api/tax/vat-returns/preview/",
            {"period_start": str(self.month_start), "period_end": str(self.month_end)},
        )
        self.assertEqual(resp.status_code, 403, resp.content)
