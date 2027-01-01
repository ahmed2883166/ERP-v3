"""ه١ — القيود المتكررة: توليد مسودة في تاريخها، بلا تكرار، وبترحيل اختياري.

القاعدة التي تحمي الدفاتر: التوليد الافتراضي مسودة، فلا قيد يدخل الأستاذ
بلا مراجعة بشر — والقالب الذي يختار «ترحيل تلقائي» هو وحده ما يُرحَّل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, RecurringJournalTemplate, RecurringJournalTemplateLine
from accounting.services import generate_recurring_journals, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class RecurringJournalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        create_fiscal_year(self.company, 2027)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="rec-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.rent = ChartOfAccount.objects.get(company=self.company, code="6300")
        # الطرف الدائن التزام لا خزينة: القيد المتكرر لا يمسّ النقد، وإلا
        # صادف حارس الرصيد السالب في التست بلا علاقة بالميزة.
        self.cash = ChartOfAccount.objects.filter(
            company=self.company, kind=ChartOfAccount.Kind.LIABILITY
        ).first()

    def _template(self, **kwargs):
        template = RecurringJournalTemplate.objects.create(
            company=self.company,
            branch=self.branch,
            name=kwargs.pop("name", "إيجار شهري"),
            description="إيجار",
            frequency=RecurringJournalTemplate.Frequency.MONTHLY,
            start_date=datetime.date(2027, 1, 1),
            day_of_month=1,
            created_by=self.user,
            **kwargs,
        )
        RecurringJournalTemplateLine.objects.create(
            template=template, account=self.rent, side="debit", amount=Decimal("5000")
        )
        RecurringJournalTemplateLine.objects.create(
            template=template, account=self.cash, side="credit", amount=Decimal("5000")
        )
        return template

    def test_generation_creates_a_draft_on_the_due_date(self):
        template = self._template()
        result = generate_recurring_journals(today=datetime.date(2027, 2, 15), company=self.company)
        self.assertEqual(len(result["created"]), 2)  # ١ يناير و١ فبراير
        entries = JournalEntry.objects.filter(company=self.company, source_type="recurring_template")
        self.assertEqual(entries.count(), 2)
        self.assertTrue(all(entry.status == JournalEntry.Status.DRAFT for entry in entries))
        self.assertEqual(entries.filter(entry_date=datetime.date(2027, 1, 1)).count(), 1)
        template.refresh_from_db()
        self.assertEqual(template.last_generated_on, datetime.date(2027, 2, 1))

    def test_running_twice_does_not_duplicate(self):
        self._template()
        generate_recurring_journals(today=datetime.date(2027, 2, 15), company=self.company)
        again = generate_recurring_journals(today=datetime.date(2027, 2, 15), company=self.company)
        self.assertEqual(again["created"], [])
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="recurring_template").count(), 2
        )

    def test_auto_post_template_posts_the_entry(self):
        self._template(auto_post=True)
        generate_recurring_journals(today=datetime.date(2027, 1, 5), company=self.company)
        entry = JournalEntry.objects.get(company=self.company, source_type="recurring_template")
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

    def test_unbalanced_template_is_skipped_with_a_reason(self):
        template = self._template()
        template.lines.filter(side="credit").update(amount=Decimal("4000"))
        result = generate_recurring_journals(today=datetime.date(2027, 1, 5), company=self.company)
        self.assertEqual(result["created"], [])
        self.assertIn("غير متوازنة", result["skipped"][0]["reason"])
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="recurring_template").count(), 0)

    def test_api_creates_template_and_generates(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        payload = {
            "company": self.company.pk,
            "branch": self.branch.pk,
            "name": "تأمين شهري",
            "description": "تأمين",
            "frequency": "monthly",
            "start_date": "2027-01-01",
            "day_of_month": 1,
            "lines": [
                {"account": self.rent.pk, "side": "debit", "amount": "1200.00"},
                {"account": self.cash.pk, "side": "credit", "amount": "1200.00"},
            ],
        }
        resp = client.post(f"/api/accounting/recurring-journals/?company={self.company.pk}", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        template_id = resp.json()["id"]
        gen = client.post(
            f"/api/accounting/recurring-journals/{template_id}/generate/?company={self.company.pk}",
            {"date": "2027-01-31"},
            format="json",
        )
        self.assertEqual(gen.status_code, 200, gen.content)
        self.assertEqual(len(gen.json()["created"]), 1)
