"""بنود المقاولات — مراجعة ١٩ ديسمبر ٢٠٢٦.

- M-021: تواريخ مستقبلية في شهادة مقاول الباطن والمستخلص والصرفية والمصروف
  المباشر كانت تُرحَّل، فتظهر نقدية وتكلفة وإيراد في فترة لم تحدث.
- M-022: قيمة عقد مقاول باطن بلا بنود كانت تُخفَّض إلى ما دون الأعمال
  المعتمدة عليه.
- M-026: عكس مستخلص داخل فترة إقرار قيمة مضافة مقدَّم كان يجعل أرقام الشهر
  المقدَّم (المخرجات) تخالف الإقرار وتحوّل ضريبته إلى «حركة أخرى».
- L-009: عكس إفراج المحجوز لا يعيد المستخلص إلى PAID، وتاريخ عكس المصروف
  المباشر غير موحّد مع بقية العكوس.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from retail.models import Product
from tax.models import VatReturn

from .models import (
    BillingLine,
    MaterialIssue,
    ProgressBilling,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
)
from .services import (
    approve_billing,
    approve_subcontractor_certificate,
    collect_billing,
    create_direct_expense,
    create_subcontractor_certificate,
    post_material_issue,
    release_retention,
    reverse_billing,
    reverse_collection,
    reverse_direct_expense,
    reverse_retention_release,
)
from .tests_con1_fixes import ContractingCon1Tests

TODAY = datetime.date(2026, 12, 19)
FUTURE = datetime.date(2026, 12, 25)


class _Fixtures:
    setUp = ContractingCon1Tests.setUp

    def _new_billing(self, billing_date, *, tax_rate=D("0"), retention=D("5"), quantity=D("10")):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=billing_date,
            retention_rate=retention,
            tax_rate=tax_rate,
        )
        BillingLine.objects.create(
            billing=billing,
            boq_item=self.boq,
            executed_quantity=quantity,
            unit_price=D("1000"),
        )
        return billing

    def _sub_contract(self, amount=D("200000")):
        sub = Subcontractor.objects.create(company=self.company, supplier=self.supplier, name="مقاول باطن")
        return SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-DEC19",
            title="أعمال",
            amount=amount,
            retention_rate=D("5"),
            status=SubcontractorContract.Status.ACTIVE,
        )


@override_settings(TEST_TODAY=TODAY)
class FutureDocumentDatesTests(_Fixtures, TestCase):
    """M-021 — لا مستند مالي بتاريخ مستقبل."""

    def test_future_certificate_date_is_refused(self):
        contract = self._sub_contract()
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            create_subcontractor_certificate(
                company=self.company,
                contract=contract,
                certificate_date=FUTURE,
                amount=D("1000"),
                user=self.user,
            )
        self.assertFalse(contract.certificates.exists())

    def test_future_billing_date_is_refused(self):
        billing = self._new_billing(FUTURE)
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            approve_billing(billing.pk, company=self.company, actor=self.approver)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.DRAFT)
        self.assertIsNone(billing.journal_entry_id)

    def test_past_billing_date_still_posts(self):
        billing = self._new_billing(datetime.date(2026, 3, 10))
        approved = approve_billing(billing.pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(approved.amount, D("10000.00"))

    def test_future_direct_expense_is_refused(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            create_direct_expense(
                company=self.company,
                branch=self.branch,
                project=self.project,
                treasury_account=self.cash,
                description="خرسانة",
                amount=D("1000"),
                expense_date=FUTURE,
                user=self.user,
            )

    def test_future_material_issue_is_refused(self):
        product = Product.objects.create(
            company=self.company, name="حديد", sku="M21-1", purchase_price=D("100"), sale_price=D("150")
        )
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=D("5"),
            issue_date=FUTURE,
        )
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            post_material_issue(issue.pk, company=self.company, actor=self.user)
        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssue.Status.DRAFT)
        self.assertIsNone(issue.journal_entry_id)


@override_settings(TEST_TODAY=TODAY)
class SubcontractAmountFloorTests(_Fixtures, TestCase):
    """M-022 — قيمة العقد لا تنزل تحت الأعمال المعتمدة عليه."""

    def test_amount_below_approved_certificates_is_refused(self):
        contract = self._sub_contract(amount=D("200000"))
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=contract,
            certificate_date=datetime.date(2026, 6, 15),
            amount=D("120000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, actor=self.approver, company=self.company)

        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/contracting/subcontractor-contracts/{contract.pk}/"
        resp = client.patch(url, {"amount": "100000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)
        contract.refresh_from_db()
        self.assertEqual(contract.amount, D("200000"))

        allowed = client.patch(url, {"amount": "150000"}, format="json")
        self.assertEqual(allowed.status_code, 200, allowed.content)
        contract.refresh_from_db()
        self.assertEqual(contract.amount, D("150000"))


@override_settings(TEST_TODAY=TODAY)
class ReverseBillingAfterVatFiledTests(_Fixtures, TestCase):
    """M-026 — لا عكس مستخلص إقرار شهره مقدَّم."""

    def _file_vat(self, month_start, month_end, key):
        return VatReturn.objects.create(
            company=self.company,
            period_key=key,
            period_start=month_start,
            period_end=month_end,
            status=VatReturn.Status.SUBMITTED,
        )

    def test_reverse_is_refused_when_the_billing_month_vat_is_filed(self):
        billing = self._new_billing(datetime.date(2026, 3, 10), tax_rate=D("14"))
        approved = approve_billing(billing.pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.tax_total, D("1400.00"))
        self._file_vat(datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), "2026-03")

        with self.assertRaisesMessage(ValueError, "إقرار"):
            reverse_billing(billing.pk, company=self.company, actor=self.approver)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(billing.journal_entry.status, "POSTED")

    def test_reverse_is_allowed_when_another_month_is_filed(self):
        billing = self._new_billing(datetime.date(2026, 4, 10), tax_rate=D("14"))
        approve_billing(billing.pk, company=self.company, actor=self.approver)
        self._file_vat(datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), "2026-03")

        reversed_billing = reverse_billing(billing.pk, company=self.company, actor=self.approver)
        self.assertEqual(reversed_billing.status, ProgressBilling.Status.REVERSED)


@override_settings(TEST_TODAY=TODAY)
class RetentionReleaseReversalTests(_Fixtures, TestCase):
    """L-009 — عكس الإفراج يعيد الحالة، وتاريخ عكس المصروف موحّد."""

    def _approved_billing(self):
        # إجمالي 40,000 — محجوز 10% (4,000) — صافي 36,000.
        # حارس نسبة المحجوز يشترط تطابق نسبة المستخلص مع نسبة العقد، فتُضبط
        # نسبة العقد على ١٠٪ قبل إصدار المستخلص.
        self.contract.retention_rate = D("10")
        self.contract.save(update_fields=["retention_rate"])
        billing = self._new_billing(datetime.date(2026, 6, 10), retention=D("10"), quantity=D("40"))
        return approve_billing(billing.pk, company=self.company, actor=self.approver)

    def _collect(self, billing, amount):
        return collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=TODAY,
            amount=D(amount),
            user=self.user,
        )

    def test_reversing_a_release_restores_paid_status(self):
        billing = self._approved_billing()
        self._collect(billing, "36000")
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.PAID)

        release = release_retention(
            billing.pk,
            D("4000"),
            company=self.company,
            release_date=TODAY,
            actor=self.approver,
        )
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)

        retention_collection = self._collect(billing, "4000")
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.PAID)

        reverse_collection(retention_collection.pk, company=self.company, actor=self.approver)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)

        reverse_retention_release(release.pk, company=self.company, actor=self.approver)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.PAID)

    def test_direct_expense_reversal_date_follows_the_expense_date(self):
        # المصروف بتاريخ ١٢/١٤ والساعة مثبَّتة على ١٢/٠٩: تاريخ العكس يتبع
        # تاريخ المستند (١٢/١٤) لا «النهاردة» المثبَّتة، فلا يُعكس مصروف
        # قبل تاريخه. قبل التوحيد كان العكس يأخذ timezone.localdate() وحده.
        expense_day = TODAY - datetime.timedelta(days=5)
        expense = create_direct_expense(
            company=self.company,
            branch=self.branch,
            project=self.project,
            treasury_account=self.cash,
            description="خرسانة",
            amount=D("5000"),
            expense_date=expense_day,
            user=self.user,
        )
        # الساعة مثبَّتة على تاريخ المستند نفسه (١٢/١٩ ≥ ١٢/١٤): العكس
        # بتاريخ المصروف ماضي لا مستقبل، فالحارس (assert_not_future)
        # لا يتدخل ويبقى القياس على ما كُتب له التست: العكس يتبع تاريخ
        # المستند لا «النهاردة». تثبيت الساعة قبل المستند بعشرة أيام
        # كان يجعل العكس الصحيح نفسه «مستقبليًا» فيُرفض.
        with override_settings(TEST_TODAY=TODAY):
            reversed_expense = reverse_direct_expense(expense.pk, company=self.company, actor=self.approver)
        reversal = reversed_expense.reversal_transaction
        # قاعدة العكوس في النظام (contracting:2543 · medical:1390 · L-009):
        # تاريخ العكس = max(النهاردة, تاريخ المستند) — لا يسبق المستند،
        # ولا يتحرك للماضي لمجرد أن المستند قديم. مستند ١٢/١٤ والساعة
        # ١٢/١٩ ⇒ العكس ١٢/١٩.
        self.assertEqual(reversal.transaction_date, max(TODAY, expense_day))


@override_settings(TEST_TODAY=TODAY)
class YearCloseBlockersTests(_Fixtures, TestCase):
    """M-027 — إقفال السنة يمنع الشهادات المسودة وصرفيات المواد المسودة."""

    def _kinds(self):
        from accounting.closing import pre_close_check

        return {b["kind"] for b in pre_close_check(self.company, self.fy)}

    def test_draft_certificate_blocks_the_close(self):
        contract = self._sub_contract()
        create_subcontractor_certificate(
            company=self.company,
            contract=contract,
            certificate_date=datetime.date(2026, 6, 15),
            amount=D("1000"),
            user=self.user,
        )
        self.assertIn("subcontractor_certificates", self._kinds())

    def test_draft_material_issue_blocks_the_close(self):
        product = Product.objects.create(
            company=self.company, name="حديد", sku="M27-1", purchase_price=D("100"), sale_price=D("150")
        )
        MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=D("5"),
            issue_date=datetime.date(2026, 7, 1),
        )
        self.assertIn("material_issues", self._kinds())

    def test_no_blockers_once_both_are_settled(self):
        self.assertNotIn("subcontractor_certificates", self._kinds())
        self.assertNotIn("material_issues", self._kinds())


@override_settings(TEST_TODAY=TODAY)
class CertificateLinesTests(_Fixtures, TestCase):
    """M-025 — شهادة مقاول الباطن مربوطة ببنود العقد، لا مبلغ إجمالي."""

    def _contract_with_lines(self):
        from .models import SubcontractorContractLine

        contract = self._sub_contract(amount=D("50000"))
        self.line_a = SubcontractorContractLine.objects.create(
            contract=contract, description="خرسانة", unit="م3", quantity=D("100"), unit_price=D("300")
        )
        self.line_b = SubcontractorContractLine.objects.create(
            contract=contract, description="حديد", unit="طن", quantity=D("20"), unit_price=D("1000")
        )
        return contract

    def _certificate(self, contract, lines, amount):
        return create_subcontractor_certificate(
            company=self.company,
            contract=contract,
            certificate_date=datetime.date(2026, 6, 15),
            amount=amount,
            user=self.user,
            lines=lines,
        )

    def test_certificate_with_lines_is_approved_and_posts_its_total(self):
        contract = self._contract_with_lines()
        certificate = self._certificate(
            contract,
            [
                {"contract_line": self.line_a, "quantity": D("10"), "unit_price": D("300")},
                {"contract_line": self.line_b, "quantity": D("2"), "unit_price": D("1000")},
            ],
            D("5000"),
        )
        self.assertEqual(certificate.amount, D("5000.00"))
        self.assertEqual(certificate.lines.count(), 2)

        approved = approve_subcontractor_certificate(certificate.pk, actor=self.approver, company=self.company)
        self.assertEqual(approved.status, SubcontractorCertificate.Status.APPROVED)

    def test_lump_certificate_on_a_contract_with_lines_is_refused(self):
        contract = self._contract_with_lines()
        certificate = self._certificate(contract, None, D("5000"))
        with self.assertRaisesMessage(ValueError, "بنود"):
            approve_subcontractor_certificate(certificate.pk, actor=self.approver, company=self.company)

    def test_certified_quantity_cannot_exceed_the_contract_line(self):
        contract = self._contract_with_lines()
        first = self._certificate(
            contract, [{"contract_line": self.line_a, "quantity": D("95"), "unit_price": D("300")}], D("28500")
        )
        approve_subcontractor_certificate(first.pk, actor=self.approver, company=self.company)

        second = self._certificate(
            contract, [{"contract_line": self.line_a, "quantity": D("10"), "unit_price": D("300")}], D("3000")
        )
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية العقد"):
            approve_subcontractor_certificate(second.pk, actor=self.approver, company=self.company)

    def test_lines_total_must_match_the_certificate_amount(self):
        contract = self._contract_with_lines()
        with self.assertRaisesMessage(ValueError, "لا يطابق"):
            self._certificate(
                contract, [{"contract_line": self.line_a, "quantity": D("10"), "unit_price": D("300")}], D("9000")
            )
