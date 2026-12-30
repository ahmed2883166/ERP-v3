"""API جدول إطفاء إيراد مقدم (بند ٢٦) — نقطة العرض وترحيل السطر.

الشاشة تُبنى على هاتين النقطتين: قراءة السطور بحالتها، وترحيل سطر
شهره انتهى. الترحيل يعترف بإيراد شهره فقط، والشهر الجاري أو المستقبلي
مرفوض، والسطر المرحّل لا يُرحَّل مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from core.clock import today as clock_today
from core.models import FiscalYear, Period
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvanceScheduleLine
from retail.services import create_customer_advance, generate_advance_schedule
from retail.tests import make_company
from treasury.models import TreasuryAccount


@override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
class AdvanceScheduleApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل API", opening_balance=0)
        cls.today = clock_today()
        year = cls.today.year
        fiscal_year = FiscalYear.objects.filter(
            company=cls.company, start_date__lte=cls.today, end_date__gte=cls.today
        ).first()
        if fiscal_year is None:
            fiscal_year = FiscalYear.objects.create(
                company=cls.company,
                name=str(year),
                start_date=datetime.date(year, 1, 1),
                end_date=datetime.date(year, 12, 31),
            )
        for month in range(1, 13):
            start = datetime.date(year, month, 1)
            end = datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
            Period.objects.get_or_create(
                fiscal_year=fiscal_year, name=f"{year}-{month:02d}", defaults={"start_date": start, "end_date": end}
            )
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق API",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        post_journal(
            company=cls.company,
            entry_date=cls.today - datetime.timedelta(days=10),
            description="رصيد نقدي افتتاحي",
            lines=[
                {"account": get_account(cls.company, "1000"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            branch=cls.branch,
        )
        cls.advance = create_customer_advance(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            treasury_account=cls.treasury,
            amount=Decimal("1200"),
            advance_date=datetime.date(year, 1, 1),
            created_by=cls.user,
        )
        cls.advance.service_start_date = datetime.date(year, 1, 1)
        cls.advance.service_months = 12
        cls.advance.save(update_fields=["service_start_date", "service_months"])
        generate_advance_schedule(cls.advance, created_by=cls.user)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_schedule_endpoint_returns_lines_and_totals(self):
        response = self.client.get(f"/api/retail/customer-advances/{self.advance.pk}/schedule/")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["service_months"], 12)
        self.assertEqual(len(body["lines"]), 12)
        self.assertEqual(body["totals"]["pending_lines"], 12)
        self.assertEqual(Decimal(body["totals"]["pending_amount"]), Decimal("1200.00"))
        self.assertEqual(body["lines"][0]["status"], CustomerAdvanceScheduleLine.Status.PENDING)

    def test_post_line_endpoint_recognizes_one_month(self):
        response = self.client.post(
            f"/api/retail/customer-advances/{self.advance.pk}/post-line/",
            {"period_year": self.today.year, "period_month": 1},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = self.client.get(f"/api/retail/customer-advances/{self.advance.pk}/schedule/").json()
        self.assertEqual(body["totals"]["posted_lines"], 1)
        self.assertEqual(Decimal(body["totals"]["posted_amount"]), Decimal("100.00"))
        self.advance.refresh_from_db()
        self.assertEqual(self.advance.recognized_amount, Decimal("100.00"))

    def test_post_line_refuses_current_or_future_month(self):
        # الشهر الجاري لم ينتهِ بعد (نهايته بعد اليوم)، فلا يُعترف بإيراده.
        response = self.client.post(
            f"/api/retail/customer-advances/{self.advance.pk}/post-line/",
            {"period_year": self.today.year, "period_month": self.today.month},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("لم ينتهِ", response.json()["detail"])

    def test_post_line_refuses_unknown_line(self):
        response = self.client.post(
            f"/api/retail/customer-advances/{self.advance.pk}/post-line/",
            {"line_id": 999999},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_post_line_refuses_double_posting(self):
        payload = {"period_year": self.today.year, "period_month": 1}
        first = self.client.post(f"/api/retail/customer-advances/{self.advance.pk}/post-line/", payload, format="json")
        self.assertEqual(first.status_code, 200, first.content)
        second = self.client.post(f"/api/retail/customer-advances/{self.advance.pk}/post-line/", payload, format="json")
        self.assertEqual(second.status_code, 400)
        self.assertIn("مرحّل بالفعل", second.json()["detail"])

    def _create_payload(self, **overrides):
        payload = {
            "customer": self.customer.pk,
            "branch": self.branch.pk,
            "treasury_account": self.treasury.pk,
            "amount": "1200",
            "advance_date": str(self.today),
        }
        payload.update(overrides)
        return payload

    def test_create_with_service_period_generates_the_schedule(self):
        """مدة الخدمة من شاشة الإنشاء تصل وتُولّد الجدول — كانت تُسقَط في المسلسل."""
        response = self.client.post(
            "/api/retail/customer-advances/",
            self._create_payload(
                service_start_date=f"{self.today.year}-01-01",
                service_months=12,
                idempotency_key="adv-schedule-1",
            ),
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["service_months"], 12)
        self.assertEqual(response.json()["service_start_date"], f"{self.today.year}-01-01")
        body = self.client.get(f"/api/retail/customer-advances/{response.json()['id']}/schedule/").json()
        self.assertEqual(len(body["lines"]), 12)
        self.assertEqual(Decimal(body["totals"]["pending_amount"]), Decimal("1200.00"))

    def test_create_with_half_a_service_period_is_refused(self):
        from retail.models import CustomerAdvance

        before = CustomerAdvance.objects.filter(company=self.company).count()
        response = self.client.post(
            "/api/retail/customer-advances/",
            self._create_payload(service_months=12),
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), before)
