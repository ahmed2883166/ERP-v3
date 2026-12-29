"""هـ١٣ — إقرار قيمة مضافة معدّل: الفرق وحده يُقيَّد، والأصلي لا يُمسّ.

التصحيح يسجّل الرقم الصحيح للفترة ويقيّد الفرق بينه وبين آخر رقم أُعلن
(الأصلي أو آخر تعديل). تصحيحان بنفس الرقم لا يضاعفان الأثر (الفرق صفر)،
والفرق السالب يعكس القيد. السبب مطلوب، والحساب مربوط من دليل الشركة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import effective_journal_lines
from purchasing.tests import make_company
from tax.models import VatReturn, VatReturnAmendment
from tax.services import amend_vat_return, submit_vat_return


def _account(company, code, name, kind):
    return ChartOfAccount.objects.get_or_create(company=company, code=code, defaults={"name_ar": name, "kind": kind})[0]


class VatAmendmentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        end = datetime.date.today() - datetime.timedelta(days=30)
        self.vat_return = VatReturn.objects.create(
            company=self.company,
            period_key=end.strftime("%Y-%m"),
            period_start=end.replace(day=1),
            period_end=end,
        )
        submit_vat_return(self.vat_return, user=self.user)
        self.vat_return.refresh_from_db()
        # إقرار مقدَّم بضريبة مستحقة ١٠٠٠ (حالة واقعية بدل صفر التوليدي).
        self.vat_return.net_payable = Decimal("1000")
        self.vat_return.save(update_fields=["net_payable"])
        self.diff_account = _account(self.company, "5990", "فروقات تسوية ضريبية", ChartOfAccount.Kind.EXPENSE)

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((row.debit - row.credit for row in lines), Decimal("0"))

    def _amend(self, corrected, reason="تصحيح إقرار"):
        return amend_vat_return(
            self.vat_return,
            corrected_net_payable=corrected,
            reason=reason,
            difference_account=self.diff_account,
            user=self.user,
        )

    def test_amendment_posts_difference_only(self):
        amendment = self._amend("1300")
        self.assertEqual(amendment.declared_net_payable, Decimal("1000.00"))
        self.assertEqual(amendment.corrected_net_payable, Decimal("1300.00"))
        self.assertEqual(amendment.difference, Decimal("300.00"))
        self.assertEqual(self._gl("5990"), Decimal("300.00"))
        self.assertEqual(self._gl("2100"), Decimal("-300.00"))
        # الأصلي لم يُمسّ.
        self.vat_return.refresh_from_db()
        self.assertEqual(self.vat_return.net_payable, Decimal("1000.00"))

    def test_same_figure_twice_is_refused(self):
        self._amend("1300")
        with self.assertRaisesMessage(ValueError, "لا فرق"):
            self._amend("1300")
        self.assertEqual(self._gl("2100"), Decimal("-300.00"))
        self.assertEqual(VatReturnAmendment.objects.filter(original=self.vat_return).count(), 1)

    def test_second_amendment_uses_latest_declared_and_reverses(self):
        self._amend("1300")
        second = self._amend("1100")
        self.assertEqual(second.declared_net_payable, Decimal("1300.00"))
        self.assertEqual(second.difference, Decimal("-200.00"))
        self.assertEqual(self._gl("2100"), Decimal("-100.00"))

    def test_reason_is_required(self):
        with self.assertRaisesMessage(ValueError, "سبب التعديل مطلوب"):
            self._amend("1300", reason="  ")

    def test_draft_return_cannot_be_amended(self):
        end = datetime.date.today() - datetime.timedelta(days=70)
        draft = VatReturn.objects.create(
            company=self.company,
            period_key=end.strftime("%Y-%m"),
            period_start=end.replace(day=1),
            period_end=end,
        )
        with self.assertRaisesMessage(ValueError, "لم يُقدَّم بعد"):
            amend_vat_return(
                draft,
                corrected_net_payable="500",
                reason="محاولة",
                difference_account=self.diff_account,
                user=self.user,
            )

    def test_account_from_other_company_is_refused(self):
        from core.models import Company

        other_company = Company.objects.create(name="شركة تانية للاختبار", currency=self.company.currency)
        foreign = ChartOfAccount.objects.create(
            company=other_company, code="5990", name_ar="فروقات شركة أخرى", kind=ChartOfAccount.Kind.EXPENSE
        )
        with self.assertRaisesMessage(ValueError, "شركة أخرى"):
            amend_vat_return(
                self.vat_return,
                corrected_net_payable="1300",
                reason="محاولة",
                difference_account=foreign,
                user=self.user,
            )


class VatAmendmentApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        end = datetime.date.today() - datetime.timedelta(days=30)
        self.vat_return = VatReturn.objects.create(
            company=self.company,
            period_key=end.strftime("%Y-%m"),
            period_start=end.replace(day=1),
            period_end=end,
        )
        submit_vat_return(self.vat_return, user=self.user)
        self.vat_return.refresh_from_db()
        self.vat_return.net_payable = Decimal("1000")
        self.vat_return.save(update_fields=["net_payable"])
        self.diff_account = _account(self.company, "5990", "فروقات تسوية ضريبية", ChartOfAccount.Kind.EXPENSE)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_amend_endpoint_posts_and_lists(self):
        response = self.client.post(
            f"/api/tax/vat-returns/{self.vat_return.pk}/amend/",
            {"corrected_net_payable": "1300", "reason": "فاتورة ناقصة", "difference_account": self.diff_account.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        listed = self.client.get(f"/api/tax/vat-returns/{self.vat_return.pk}/amendments/")
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["difference"], "300.00")

    def test_amend_endpoint_requires_account(self):
        response = self.client.post(
            f"/api/tax/vat-returns/{self.vat_return.pk}/amend/",
            {"corrected_net_payable": "1300", "reason": "بدون حساب"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
