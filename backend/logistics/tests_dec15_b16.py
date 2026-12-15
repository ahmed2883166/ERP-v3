"""دفعة 16 — اتفاقيات احتجاز أصحاب العربيات بفترة سريان.

اتفاقان نشطان لفترتين متداخلتين لنفس صاحب العربية ممنوعان: البوليصة
الواحدة تقع في اتفاقين فلا يُعرف أي نسبة احتجاز تُخصم. والاتفاق التاريخي
يبقى: احتجاز البوليصة يُقرأ من الاتفاق الساري في تاريخ البوليصة نفسه.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from logistics.models import OwnerAgreement
from logistics.services import assert_no_overlapping_owner_agreement, effective_owner_agreement
from modules.services import activate_activity
from modules.tests import make_company
from partners.models import Supplier
from permissions.services import seed_default_roles


class OwnerAgreementPeriodTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        # نشاط النقل يُفعّل موديول اللوجستيات، وبذره للصلاحيات يمنح دور
        # المدير صلاحية الشاشة (وإلا رُفض الطلب 403 قبل أي تحقق).
        activate_activity(self.company, "logistics")
        seed_default_roles(self.company)
        self.owner = Supplier.objects.create(company=self.company, name="صاحب عربية اختبار")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, start, end, rate="5"):
        return self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": rate,
                "valid_from": str(start) if start else None,
                "valid_to": str(end) if end else None,
            },
            format="json",
        )

    def test_overlapping_active_agreement_rejected(self):
        first = self._create(datetime.date(2026, 1, 1), datetime.date(2026, 6, 30))
        self.assertEqual(first.status_code, 201, first.content)
        overlapping = self._create(datetime.date(2026, 6, 1), datetime.date(2026, 12, 31))
        self.assertEqual(overlapping.status_code, 400, overlapping.content)
        self.assertEqual(OwnerAgreement.objects.filter(owner=self.owner).count(), 1)

    def test_sequential_agreements_allowed_and_effective_by_date(self):
        first = self._create(datetime.date(2026, 1, 1), datetime.date(2026, 6, 30), rate="5")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._create(datetime.date(2026, 7, 1), datetime.date(2026, 12, 31), rate="7")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(OwnerAgreement.objects.filter(owner=self.owner).count(), 2)
        march = effective_owner_agreement(self.company, self.owner, datetime.date(2026, 3, 15))
        august = effective_owner_agreement(self.company, self.owner, datetime.date(2026, 8, 15))
        self.assertEqual(march.withholding_rate, 5)
        self.assertEqual(august.withholding_rate, 7)

    def test_end_before_start_rejected(self):
        resp = self._create(datetime.date(2026, 5, 1), datetime.date(2026, 4, 1))
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_service_guard_refuses_overlap_directly(self):
        OwnerAgreement.objects.create(
            company=self.company,
            owner=self.owner,
            valid_from=datetime.date(2026, 1, 1),
            valid_to=datetime.date(2026, 6, 30),
            is_active=True,
        )
        with self.assertRaisesMessage(ValueError, "متداخلة"):
            assert_no_overlapping_owner_agreement(
                self.company,
                self.owner,
                valid_from=datetime.date(2026, 6, 15),
                valid_to=None,
            )
