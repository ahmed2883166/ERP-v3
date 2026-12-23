"""ضريبة القيمة المضافة والخصم من المنبع على شهادة مقاول الباطن (بند ٧٠).

قبل هذا: الاعتماد كان يرحّل 6300 / 2000 + 2300 فقط، فمستحق المقاول أقل من
الواقع بمقدار الضريبة، وأساس الخصم من المنبع غير مسجّل. النسبتان
اختياريتان: صفر = السلوك القديم حرفيًا، فلا تتغير شهادة قائمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import get_account
from contracting.models import Project, Subcontractor, SubcontractorCertificate, SubcontractorContract
from contracting.services import approve_subcontractor_certificate, create_subcontractor_certificate
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year

D = Decimal
YEAR = 2026


def gl(company, code):
    from accounting.services import effective_journal_lines

    rows = effective_journal_lines(company).filter(account__code=code)
    debit = sum((row.debit for row in rows), D("0"))
    credit = sum((row.credit for row in rows), D("0"))
    return (debit - credit).quantize(D("0.01"))


class CertificateVatWithholdingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع ضريبة الباطن")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=D("1000000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        # seed_default_chart ينشئ صف الإعدادات فارغًا (وربط 1125)، فالتست
        # يحدّث الربط بدل ما ينشئ صفًا ثانيًا فيقع على قيد الشركة الفريد.
        self.settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        self.settings.input_vat_account = get_account(self.company, "1200")
        self.settings.withholding_tax_account = get_account(self.company, "2100")
        self.settings.save(update_fields=["input_vat_account", "withholding_tax_account"])

    def _certificate(self, **rates):
        return create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 5, 10),
            amount=D("100000"),
            user=self.user,
            **rates,
        )

    def test_vat_and_withholding_are_posted(self):
        certificate = self._certificate(tax_rate=D("14"), withholding_rate=D("1"))
        approved = approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        approved.refresh_from_db()
        self.assertEqual(approved.tax_amount, D("14000.00"))
        self.assertEqual(approved.withholding_amount, D("1000.00"))
        # مستحق المقاول = 100,000 − محجوز 10,000 − خصم منبع 1,000 + ضريبة 14,000
        self.assertEqual(gl(self.company, "2000"), D("-103000.00"))
        self.assertEqual(gl(self.company, "2300"), D("-10000.00"))
        self.assertEqual(gl(self.company, "6300"), D("100000.00"))
        self.assertEqual(gl(self.company, "1200"), D("14000.00"))
        self.assertEqual(gl(self.company, "2100"), D("-1000.00"))

    def test_zero_rates_keep_the_old_behaviour(self):
        certificate = self._certificate()
        approved = approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        approved.refresh_from_db()
        self.assertEqual(approved.tax_amount, D("0.00"))
        self.assertEqual(approved.withholding_amount, D("0.00"))
        self.assertEqual(gl(self.company, "2000"), D("-90000.00"))
        self.assertEqual(gl(self.company, "2300"), D("-10000.00"))
        self.assertEqual(gl(self.company, "1200"), D("0.00"))

    def test_missing_mapping_refuses_with_the_mapping_name(self):
        self.settings.input_vat_account = None
        self.settings.save(update_fields=["input_vat_account"])
        certificate = self._certificate(tax_rate=D("14"))
        with self.assertRaisesMessage(ValueError, "ضريبة القيمة المضافة على المدخلات"):
            approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        self.assertFalse(SubcontractorCertificate.objects.get(pk=certificate.pk).journal_entry_id)
