"""تصدير تقريرَي ضريبة كسب العمل والتأمينات: أعمدة الرد الجديدة (بند ١٧/١٨).

الباتش الجديد في رد التقريرين ضاف وسم الترحيل وضريبة المكافأة ومطابقة الدفتر
(2110/2210). التصدير (Excel/CSV/طباعة) كان لسه بيقرأ الأعمدة القديمة، فالمحاسب
بيطبع تقريرًا ناقصًا بلا مطابقة دفترية. التست يثبت أن الأعمدة/السطور الجديدة
تصل الملف، وأن الرد القديم (بلا المفاتيح) ما يطلعش أعمدة فاضية.
"""

import datetime

from django.test import SimpleTestCase

from reports.export_engine import Header, render_csv
from reports.export_specs import build_document

HEADER = Header(
    company_name="شركة اختبار",
    branch_name="الرئيسي",
    currency="EGP",
    exported_by="محاسب",
    exported_at=datetime.datetime(2026, 12, 20, 12, 0),
)

PAYROLL_NEW = {
    "country_name_ar": "مصر",
    "tax_table": "جدول ٢٠٢٦",
    "tax_law_reference": "قانون ٧/٢٠٢٤",
    "rows": [
        {
            "employee_code": "E100",
            "employee_name": "موظف ١٠٠",
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "gross": "51837.00",
            "taxable_base": "50000.00",
            "tax": "10229.17",
            "bonus_tax": "250.00",
            "posted": False,
            "cycle_status": "APPROVED",
            "tax_settlement": "0.00",
            "net_pay": "39570.83",
        }
    ],
    "totals": {
        "gross": "51837.00",
        "taxable_base": "50000.00",
        "tax": "10229.17",
        "net_pay": "39570.83",
        "tax_posted": "0.00",
        "tax_unposted": "10229.17",
        "ledger_tax": "0.00",
        "ledger_tax_difference": "-10229.17",
        "employee_count": 1,
        "cycle_count": 1,
    },
}

PAYROLL_OLD = {
    "country_name_ar": "مصر",
    "rows": [
        {
            "employee_code": "E100",
            "employee_name": "موظف ١٠٠",
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "gross": "51837.00",
            "taxable_base": "50000.00",
            "tax": "9979.17",
            "tax_settlement": "0.00",
            "net_pay": "39570.83",
        }
    ],
    "totals": {"gross": "51837.00", "taxable_base": "50000.00", "tax": "9979.17", "net_pay": "39570.83"},
}

INSURANCE_NEW = {
    "country": "EG",
    "country_name_ar": "مصر",
    "system_name_ar": "التأمينات الاجتماعية",
    "rows": [
        {
            "employee_code": "E100",
            "employee_name": "موظف ١٠٠",
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "insurance_base": "16700.00",
            "insurance_wage": "16700.00",
            "employee_rate": "11.00",
            "employer_rate": "18.75",
            "employee_share": "1837.00",
            "employer_share": "3131.25",
            "insurance_receivable": "300.00",
        }
    ],
    "totals": {
        "employee_share": "1837.00",
        "employer_share": "3131.25",
        "insurance_receivable": "300.00",
        "total": "4968.25",
        "total_liability": "5268.25",
        "posted_liability": "0.00",
        "unposted_liability": "5268.25",
        "ledger_insurance": "0.00",
        "ledger_insurance_difference": "-5268.25",
        "employee_count": 1,
        "cycle_count": 1,
    },
}

INSURANCE_OLD = {
    "country": "EG",
    "rows": [
        {
            "employee_code": "E100",
            "employee_name": "موظف ١٠٠",
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "insurance_base": "16700.00",
            "insurance_wage": "16700.00",
            "employee_rate": "11.00",
            "employer_rate": "18.75",
            "employee_share": "1837.00",
            "employer_share": "3131.25",
        }
    ],
    "totals": {"employee_share": "1837.00", "employer_share": "3131.25", "total": "4968.25"},
}


def _column_keys(document, section_index=0):
    return [column.key for column in document.sections[section_index].columns]


def _summary_labels(document):
    return [row["label"] for row in document.sections[1].rows]


def _csv_text(document):
    return render_csv(document, HEADER).decode("utf-8-sig")


class PayrollTaxExportColumnsTests(SimpleTestCase):
    def test_bonus_tax_and_posting_flag_are_exported(self):
        document = build_document("payroll-tax", PAYROLL_NEW)
        keys = _column_keys(document)
        self.assertIn("bonus_tax", keys)
        self.assertIn("posted", keys)
        # العمود يصل الملف فعلًا (لا مجرد تعريفه في الـspec).
        text = _csv_text(document)
        self.assertIn("منها ضريبة مكافأة", text)
        self.assertIn("مرحّل للدفتر", text)
        self.assertIn("250.00", text)
        self.assertIn("لا", text)

    def test_ledger_reconciliation_is_exported(self):
        document = build_document("payroll-tax", PAYROLL_NEW)
        labels = _summary_labels(document)
        self.assertIn("الضريبة المرحّلة", labels)
        self.assertIn("الضريبة غير المرحّلة", labels)
        self.assertIn("ضريبة كسب العمل في الدفتر (2110)", labels)
        self.assertIn("فرق التقرير عن الدفتر", labels)
        text = _csv_text(document)
        self.assertIn("10229.17", text)
        self.assertIn("-10229.17", text)

    def test_old_payload_exports_no_empty_new_columns(self):
        document = build_document("payroll-tax", PAYROLL_OLD)
        keys = _column_keys(document)
        self.assertNotIn("bonus_tax", keys)
        self.assertNotIn("posted", keys)
        labels = _summary_labels(document)
        self.assertNotIn("الضريبة المرحّلة", labels)


class SocialInsuranceExportColumnsTests(SimpleTestCase):
    def test_employee_insurance_receivable_column_is_exported(self):
        document = build_document("social-insurance", INSURANCE_NEW)
        keys = _column_keys(document)
        self.assertIn("insurance_receivable", keys)
        text = _csv_text(document)
        self.assertIn("تأمينات يتحملها الموظف", text)
        self.assertIn("300.00", text)

    def test_liability_reconciliation_is_exported(self):
        document = build_document("social-insurance", INSURANCE_NEW)
        labels = _summary_labels(document)
        self.assertIn("إجمالي الالتزام (2210)", labels)
        self.assertIn("المرحّل من الالتزام", labels)
        self.assertIn("غير المرحّل من الالتزام", labels)
        self.assertIn("التأمينات في الدفتر (2210)", labels)
        self.assertIn("فرق التقرير عن الدفتر", labels)

    def test_old_payload_exports_no_empty_new_columns(self):
        document = build_document("social-insurance", INSURANCE_OLD)
        self.assertNotIn("insurance_receivable", _column_keys(document))
        self.assertNotIn("إجمالي الالتزام (2210)", _summary_labels(document))
