"""L-012 (جزء إصدارات ضريبة المرتبات) — إصدار شركة أخرى يرد 404 لا 403.

كان تعديل إصدار ضريبة يخص شركة أخرى يرد 403 برسالة «الإصدار يخص شركة
أخرى»: الردّ يؤكد وجود المعرّف، فيعرف مدير شركة أي معرّفات إصدارات موجودة
عند غيره من فرق 403/404. الآن معرّف شركة أخرى ومعرّف غير موجود ردّ واحد
(404 بنفس الرسالة). الإصدار العام (بلا شركة) يبقى 400 برسالته: وجوده
معلوم لكل الشركات، والرسالة تشرح ما يفعله المستخدم.
"""

import datetime
from decimal import Decimal

from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import TaxTable, TaxTableVersion
from hr.tests import HrTestBase

BRACKETS_10 = [{"income_max": None, "brackets": [{"up_to": None, "rate": "10"}]}]


class TaxVersionCompanyScopeTests(HrTestBase):
    def _foreign_version(self):
        other_company = create_company_with_setup(name=unique_company_name("شركة ضرائب أخرى"))
        table = TaxTable.objects.get(code="EG_INCOME_TAX")
        return TaxTableVersion.objects.create(
            tax_table=table,
            company=other_company,
            valid_from=datetime.date(2027, 1, 1),
            annual_personal_exemption=Decimal("0"),
            bracket_groups=BRACKETS_10,
        )

    def test_another_companys_version_is_not_found(self):
        version = self._foreign_version()
        resp = self.client.patch(
            f"/api/hr/tax-settings/{version.pk}/",
            {"annual_personal_exemption": "5000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        version.refresh_from_db()
        self.assertEqual(version.annual_personal_exemption, Decimal("0"))

    def test_missing_version_gives_the_same_answer(self):
        foreign = self.client.patch(
            f"/api/hr/tax-settings/{self._foreign_version().pk}/",
            {"annual_personal_exemption": "5000"},
            format="json",
        )
        missing = self.client.patch(
            "/api/hr/tax-settings/999999/",
            {"annual_personal_exemption": "5000"},
            format="json",
        )
        self.assertEqual(missing.status_code, foreign.status_code, foreign.content)
        self.assertEqual(missing.json()["detail"], foreign.json()["detail"])
