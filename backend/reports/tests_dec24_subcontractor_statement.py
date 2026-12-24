"""كشف حساب مقاول باطن — الإجمالي = مجموع الصفوف، والرصيد = الدفتر.

المستندات نفسها هي مصدر الأرقام: شهادة معتمدة بمحجوز وخصم منبع وضريبة،
ودفعة مرحّلة. الكشف يعرض حركتها على 2000، ورصيده الختامي يجب أن يطابق
رصيد الدفتر على القيود الفعّالة، والمحجوز (2300) يبقى خارج الرصيد في
قسمه الخاص.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import get_account, post_journal
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    create_subcontractor_payment,
)
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from reports.export_specs import REPORT_SPECS
from reports.services import subcontractor_statement
from treasury.models import TreasuryAccount

D = Decimal
YEAR = 2026


class SubcontractorStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("500000"),
        )
        # رصيد افتتاحي دفتري للصندوق: الدفعة تُخصم من حساب 1000، وبلا رصيد
        # دفتري يبقى سالبًا والمنتج يطلب تأكيدًا (سلوك صح، لكنه ليس موضوع
        # هذا التست — التست يقيس مطابقة الكشف بالدفتر).
        post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR, 1, 1),
            description="رصيد افتتاحي للصندوق",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": D("500000"), "credit": D("0")},
                {"account": get_account(self.company, "3000"), "debit": D("0"), "credit": D("500000")},
            ],
            source_type="test",
            source_id="subcon-statement-opening",
            branch=self.branch,
        )
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع كشف باطن")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول الكشف")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد الكشف",
            amount=D("100000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        # اعتماد المستخلص يرحّل ضريبة المدخلات والمحجوز، فيلزم ربط الحسابين
        # في إعدادات المحاسبة (seed_default_chart ينشئ الصف فارغًا).
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = get_account(self.company, "1200")
        settings_row.withholding_tax_account = get_account(self.company, "2100")
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])

    def _approved_certificate(self, amount, day, tax_rate=D("0"), withholding_rate=D("0")):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 3, day),
            amount=amount,
            tax_rate=tax_rate,
            withholding_rate=withholding_rate,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        certificate.refresh_from_db()
        return certificate

    def test_total_equals_sum_of_rows_and_closing_matches_ledger(self):
        certificate = self._approved_certificate(D("30000"), 10)
        create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 3, 20),
            amount=D("9000"),
            certificate=certificate,
        )

        report = subcontractor_statement(
            self.company,
            self.subcontractor,
            datetime.date(YEAR, 3, 1),
            datetime.date(YEAR, 3, 31),
        )

        self.assertTrue(report["read_only"])
        self.assertEqual(report["count"], len(report["rows"]))
        # الإجمالي = مجموع الصفوف (لا رقم محسوب على حدة).
        self.assertEqual(
            D(report["total_certified"]),
            sum((D(row["credit"]) for row in report["rows"]), D("0")),
        )
        self.assertEqual(
            D(report["total_paid"]),
            sum((D(row["debit"]) for row in report["rows"]), D("0")),
        )
        # الاعتماد: 30,000 − محجوز 3,000 = 27,000 دائن، والدفعة 9,000 مدين.
        self.assertEqual(report["total_certified"], "27000.00")
        self.assertEqual(report["total_paid"], "9000.00")
        self.assertEqual(report["closing_balance"], "18000.00")
        # آخر صف يحمل الرصيد الجاري نفسه.
        self.assertEqual(report["rows"][-1]["balance"], report["closing_balance"])
        # الرصيد الختامي = رصيد 2000 على الدفتر (بلا فرق).
        self.assertEqual(report["reconciliation"]["difference"], "0.00")
        # المحجوز خارج الرصيد ويظهر في قسمه.
        self.assertEqual(report["retention"]["withheld_to_date"], "3000.00")
        self.assertEqual(report["retention"]["remaining"], "3000.00")

    def test_period_opening_comes_from_movements_before_the_period(self):
        self._approved_certificate(D("20000"), 5)
        march_certificate = self._approved_certificate(D("10000"), 25)

        report = subcontractor_statement(
            self.company,
            self.subcontractor,
            datetime.date(YEAR, 3, 20),
            datetime.date(YEAR, 3, 31),
        )

        # الرصيد الافتتاحي = حركة ما قبل 20 مارس (18,000 = 20,000 − محجوز 2,000).
        self.assertEqual(report["opening_balance"], "18000.00")
        # داخل الفترة: شهادة واحدة فقط (10,000 − 1,000 محجوز = 9,000).
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["rows"][0]["reference"], march_certificate.number)
        self.assertEqual(report["total_certified"], "9000.00")
        self.assertEqual(report["closing_balance"], "27000.00")
        # الرصيد الختامي يطابق الدفتر حتى تاريخ الكشف.
        self.assertEqual(report["reconciliation"]["difference"], "0.00")

    def test_tax_and_withholding_follow_the_approval_entry(self):
        certificate = self._approved_certificate(D("10000"), 8, tax_rate=D("14"), withholding_rate=D("3"))

        report = subcontractor_statement(
            self.company,
            self.subcontractor,
            datetime.date(YEAR, 3, 1),
            datetime.date(YEAR, 3, 31),
        )

        row = report["rows"][0]
        # القيد: 10,000 − محجوز 1,000 − خصم منبع 300 + ضريبة 1,400 = 10,100.
        expected = (
            certificate.amount - certificate.retention_amount - certificate.withholding_amount + certificate.tax_amount
        )
        self.assertEqual(D(row["credit"]), expected)
        self.assertEqual(report["total_certified"], str(expected.quantize(D("0.01"))))
        self.assertEqual(report["reconciliation"]["difference"], "0.00")

    def test_statement_endpoint_and_export_spec_are_registered(self):
        from django.urls import reverse

        self.assertIn("subcontractor-statement", REPORT_SPECS)
        self.assertIsNotNone(REPORT_SPECS["subcontractor-statement"][1])
        self.assertTrue(reverse("subcontractor-statement").endswith("/subcontractor-statement/"))
