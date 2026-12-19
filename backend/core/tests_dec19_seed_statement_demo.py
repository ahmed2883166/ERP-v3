"""أمر بيانات العرض يعمل من أول مرة: يبني السيناريو كاملًا ويعطي النتيجة المتوقعة."""

import datetime

from django.core.management import call_command
from django.test import TestCase

from partners.models import Customer
from reconciliation.services import compute_summary, statement_line_invoices
from reports.services import partner_statement


class SeedStatementDemoTests(TestCase):
    def test_command_builds_the_demo_scenario(self):
        call_command("seed_statement_demo", verbosity=0)
        # التشغيل الثاني لا يصطدم ولا يكرر (idempotent).
        call_command("seed_statement_demo", verbosity=0)
        from retail.models import SalesInvoice

        self.assertEqual(SalesInvoice.objects.filter(number="S-DEMO-1").count(), 1)
        customer = Customer.objects.get(name="عميل العرض")
        today = datetime.date.today()
        statement = partner_statement(customer.company, "customer", customer, today, today, branch=None)
        self.assertEqual(len(statement["lines"]), 3)
        self.assertEqual(statement["closing_balance"], "60.00")
        self.assertEqual(statement["advance_closing_balance"], "60.00")
        self.assertEqual(statement["summary"]["net"], "0.00")
        # بند كشف البنك يشير إلى فاتورة البيع.
        from reconciliation.models import BankReconciliation

        recon = BankReconciliation.objects.get(company=customer.company)
        summary = compute_summary(recon)
        line = summary["statement_lines"][0]
        rows = statement_line_invoices(recon.statement_lines.all()).get(line["matched_entry"], [])
        self.assertEqual([row["invoice_number"] for row in rows], ["S-DEMO-1"])
