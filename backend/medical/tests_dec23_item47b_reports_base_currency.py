"""بند ٤٧ (ب) — تقارير الطبي بالأساسي بعد عملة فاتورة الزيارة.

بعد ما بقت الفاتورة تحمل عملة الوثيقة، تقارير أعمار ذمم المرضى وكشف
حساب المريض لازم تقرأ المبالغ بالأساسي: الحصتان على الفاتورة بعملة
الوثيقة، والقيد والذمم (1100/1120) بالأساسي بسعر صرف الفاتورة. بدون
التحويل كان عمود واحد يجمع عملتين، والرصيد الختامي لا يطابق الدفتر.

شركة بعملة واحدة سعرها 1: كل رقم كما كان بالحرف.
"""

import datetime
from decimal import Decimal

from core.models import Currency
from medical.models import VisitInvoice
from medical.tests import MedicalBase
from reports.services import medical_receivables_aging, patient_statement


class MedicalReportsBaseCurrencyTests(MedicalBase):
    @property
    def as_of(self):
        # self.today نص (تُرسله الاختبارات للـAPI)؛ التقارير تستقبل تاريخًا.
        return datetime.date.fromisoformat(self.today)

    def _invoice(self, fee="300", foreign_rate=None):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee=fee)
        if foreign_rate is not None:
            currency = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
            VisitInvoice.objects.filter(pk=invoice["id"]).update(currency=currency, exchange_rate=Decimal(foreign_rate))
        return self._post_invoice(invoice["id"])

    def test_single_currency_company_numbers_unchanged(self):
        self._invoice(fee="300")
        aging = medical_receivables_aging(self.company, self.as_of)
        # كشف 300 بتغطية 70%: مريض 90، تأمين 210 — نفس أرقام ما قبل التعديل.
        self.assertEqual(Decimal(aging["patient_total"]), Decimal("90.00"))
        self.assertEqual(Decimal(aging["insurance_total"]), Decimal("210.00"))
        self.assertEqual(Decimal(aging["total"]), Decimal("300.00"))

    def test_two_currencies_are_summed_in_base_currency(self):
        self._invoice(fee="300")
        self._invoice(fee="500", foreign_rate="50")
        aging = medical_receivables_aging(self.company, self.as_of)
        # 90 + (150 × 50) = 7,590 مريض، و210 + (350 × 50) = 17,710 تأمين.
        self.assertEqual(Decimal(aging["patient_total"]), Decimal("7590.00"))
        self.assertEqual(Decimal(aging["insurance_total"]), Decimal("17710.00"))
        self.assertEqual(Decimal(aging["total"]), Decimal("25300.00"))

    def test_patient_statement_matches_aging_in_base(self):
        posted = self._invoice(fee="500", foreign_rate="50")
        invoice = VisitInvoice.objects.select_related("visit__patient").get(pk=posted["id"])
        statement = patient_statement(self.company, invoice.visit.patient, self.as_of, self.as_of)
        self.assertEqual(Decimal(statement["total_charged"]), Decimal("7500.00"))
        self.assertEqual(Decimal(statement["insurance_share_total"]), Decimal("17500.00"))
        # الكشف يطابق أعمار الذمم: نفس القاعدة ونفس العملة.
        self.assertEqual(Decimal(statement["reconciliation"]["difference"]), Decimal("0.00"))
