"""بند ١٨٠: أعمار الذمم الطبية تحترم تاريخ التحصيل."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from hr.models import Employee
from medical.models import Patient, Visit, VisitInvoice, VisitInvoiceLine, VisitPayment
from medical.services import post_visit_invoice
from medical.tests import make_company
from treasury.models import TreasuryAccount

from .services import medical_receivables_aging

JAN = datetime.date(2026, 1, 5)
FEB = datetime.date(2026, 2, 10)


class MedicalAgingPaymentDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _ = make_company()
        self.patient = Patient.objects.create(company=self.company, name="مريض بند ١٨٠")
        self.doctor = Employee.objects.create(
            company=self.company,
            code="DOC-180",
            full_name_ar="طبيب بند ١٨٠",
            branch=self.branch,
            hire_date=JAN,
        )
        self.visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=self.patient,
            doctor=self.doctor,
            visit_date=JAN,
        )
        self.invoice = VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=self.visit,
            invoice_date=JAN,
            total_amount=Decimal("10000"),
            patient_share=Decimal("10000"),
            insurance_share=Decimal("0"),
        )
        VisitInvoiceLine.objects.create(
            invoice=self.invoice,
            kind=VisitInvoiceLine.Kind.EXAMINATION,
            description="كشف",
            amount=Decimal("10000"),
        )
        post_visit_invoice(self.invoice.pk, company=self.company, actor=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق طبي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("50000"),
        )

    def test_payment_in_february_does_not_clear_january_aging(self):
        VisitPayment.objects.create(
            company=self.company,
            branch=self.branch,
            invoice=self.invoice,
            treasury_account=self.cash,
            payment_date=FEB,
            amount=Decimal("10000"),
            kind=VisitPayment.Kind.PATIENT,
        )
        january = medical_receivables_aging(self.company, datetime.date(2026, 1, 31))
        self.assertEqual(Decimal(january["total"]), Decimal("10000.00"))
        february = medical_receivables_aging(self.company, datetime.date(2026, 2, 28))
        self.assertEqual(Decimal(february["total"]), Decimal("0.00"))
