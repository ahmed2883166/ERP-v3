"""لوجو الشركة في ترويسة أوراقها: قسيمة الراتب، دفعة العلاوات، دورة حياة الموظف.

الشعار كان بيطبع في تقارير الشاشة (ورقة القوائم) وفي أوراق المستندات
(PrintPreview) والخادم (printing.documents)، لكن أوراق الرواتب الثلاثة كانت
تبني قاموس شركتها بنفسها بلا شعار، فكانت تطلع بلا لوجو الشركة اللي رفعه
المستخدم. الاختبار بيقفل المسار كامل: من الملف المرفوع لحد `<img>` في الورقة.
"""

import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import TestCase

from hr.lifecycle import employee_lifecycle_sheet
from hr.models import Employee
from hr.tests import make_company
from printing.documents import logo_data_uri
from printing.tests_logo import PNG_1PX

HR_PRINT_TEMPLATES = (
    "hr/payslip_print.html",
    "hr/bonus_run_print.html",
    "hr/employee_lifecycle_print.html",
)


class CompanyLogoOnHrPrintsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(username="logo_hr_prints")

    def setUp(self):
        self.company.logo.save(
            "logo.png",
            SimpleUploadedFile("logo.png", PNG_1PX, content_type="image/png"),
            save=True,
        )

    def test_logo_data_uri_is_the_uploaded_file(self):
        uri = logo_data_uri(self.company)
        self.assertTrue(uri.startswith("data:image/png;base64,"), uri[:40])

    def test_lifecycle_sheet_carries_the_company_logo(self):
        employee = Employee.objects.create(
            company=self.company,
            code="E-LOGO",
            full_name_ar="موظف شعار",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=False,
        )

        sheet = employee_lifecycle_sheet(employee)

        self.assertTrue(sheet["company"]["logo"].startswith("data:image/png;base64,"))
        html = render_to_string("hr/employee_lifecycle_print.html", sheet)
        self.assertIn('class="company-logo"', html)

    def test_every_hr_print_template_renders_the_logo(self):
        company = {
            "name": self.company.name,
            "name_en": self.company.name_en or "",
            "tax_number": self.company.tax_number or "",
            "phone": self.company.phone or "",
            "address": self.company.address or "",
            "currency": self.company.currency.code,
            "currency_symbol": self.company.currency.symbol or "",
            "logo": logo_data_uri(self.company),
        }
        context = {
            "company": company,
            "cycle": {"label": "يناير 2027", "period_start": "01/01/2027", "period_end": "31/01/2027"},
            "payslips": [],
            "totals": {},
            "printed_at": "01/01/2027 18:00",
        }
        for template in HR_PRINT_TEMPLATES:
            with self.subTest(template=template):
                html = render_to_string(template, context)
                self.assertIn('class="company-logo"', html)
                self.assertIn(company["logo"], html)

    def test_no_logo_means_no_image_tag(self):
        """شركة بلا شعار تطبع بلا صورة — ولا مربع صورة مكسور."""
        html = render_to_string(
            "hr/employee_lifecycle_print.html",
            {"company": {"name": self.company.name, "logo": ""}, "employee": {}},
        )
        self.assertNotIn('class="company-logo"', html)
