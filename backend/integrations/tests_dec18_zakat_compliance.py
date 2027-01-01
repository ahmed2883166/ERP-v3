"""زكاة مطابقة للائحة 1445هـ — الخمسة الحرجة (تقرير ١٨ ديسمبر).

١) النسبة: (2.5 ÷ 354) × أيام السنة المالية (المادة 15/2)، وتُثبَّت لحظة
   الإنشاء فلا يتغيّر مبلغ إقرار قائم بتغيّر التواريخ.
٢) الحد الأدنى للوعاء (المادة 27).
٣) سطور تعديل نتيجة النشاط (المادة 23/3 والفصل السادس).
٤) خريطة حسابات زكوية لكل شركة بدل أكواد مثبتة في الكود.
٥) 2300 و2320 التزامان متداولان لا يُضافان كأنهما طويلا الأجل (المادة 29/2).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from permissions.services import assign_role, seed_default_roles
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from integrations.models import ZakatAccountRole, ZakatReturn
from integrations.services import (
    ZakatMappingMissing,
    approve_zakat,
    compute_zakat,
    confirm_zakat_mapping,
    zakat_components_from_books,
)

ZAKAT_URL = "/api/integrations/zakat-returns/"
MAPPING_URL = "/api/integrations/zakat-returns/mapping/"
FROM_BOOKS_URL = "/api/integrations/zakat-returns/from-books/"


class ZakatBase:
    """شركة سعودية بدليل جاهز وصلاحيات ممنوحة."""

    _seq = 0

    def _new_company(self, seed_chart=True):
        ZakatBase._seq += 1
        company = create_company_with_setup(name=unique_company_name(), currency_code="SAR", country="SA")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        if seed_chart:
            seed_default_chart(company)
        branch = company.branches.filter(is_main=True).first()
        roles = seed_default_roles(company)
        user = User.objects.create_user(
            username=f"admin{ZakatBase._seq}", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        return company, branch, user

    def setUp(self):
        self.company, self.branch, self.user = self._new_company()
        self.approver = User.objects.create_user(
            username="approver", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.approver, seed_default_roles(self.company)["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def components(self, as_of, period_start):
        """مكوّنات الدفاتر بلا الحقول المشتقة غير المخزَّنة."""
        data = zakat_components_from_books(self.company, as_of, period_start)
        data.pop("unclosed_profit", None)
        return data

    def post(self, entry_date, lines):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد اختبار زكاة",
            lines=[
                {"account": get_account(self.company, code), "debit": Decimal(d), "credit": Decimal(c)}
                for code, d, c in lines
            ],
            created_by=self.user,
        )


class ZakatRateTests(ZakatBase, TestCase):
    """المادة 15/2: النسبة من أيام السنة الفعلية."""

    def test_365_days_matches_agency_example(self):
        """دليل الهيئة، مثال 19: سنة ميلادية 365 يومًا ← 2.577684%."""
        resp = self.client.post(
            ZAKAT_URL,
            {"period_start": "2026-01-01", "period_end": "2026-12-31", "equity": "10000000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        self.assertEqual(obj.rate_days, 365)
        self.assertEqual(obj.rate, Decimal("2.577684"))
        # المبلغ من الكسر مباشرة: 10,000,000 × 2.5 × 365 ÷ (354 × 100)
        self.assertEqual(obj.amount, Decimal("257768.36"))
        # وليس الوعاء × النسبة المعروضة: 10,000,000 × 2.577684% = 257,768.40
        self.assertNotEqual(obj.amount, Decimal("257768.40"))

    def test_426_days_matches_agency_example(self):
        """دليل الهيئة، مثال 20: فترة أولى 426 يومًا ← 3.008475%."""
        resp = self.client.post(
            ZAKAT_URL,
            {"period_start": "2024-11-01", "period_end": "2025-12-31", "equity": "1000000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        self.assertEqual(obj.rate_days, 426)
        self.assertEqual(obj.rate, Decimal("3.008475"))
        self.assertEqual(obj.amount, Decimal("30084.75"))

    def test_amount_is_frozen_when_period_changes_later(self):
        """إقرار أُنشئ ثم عُدّلت تواريخه: المبلغ لا يتغيّر."""
        resp = self.client.post(
            ZAKAT_URL,
            {"period_start": "2026-01-01", "period_end": "2026-12-31", "equity": "1000000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        amount_before = obj.amount
        rate_before = obj.rate
        patch = self.client.patch(
            f"{ZAKAT_URL}{obj.pk}/",
            {"period_start": "2026-03-01", "period_end": "2026-06-30"},
            format="json",
        )
        self.assertEqual(patch.status_code, 200, patch.content)
        obj.refresh_from_db()
        self.assertEqual(obj.amount, amount_before)
        self.assertEqual(obj.rate, rate_before)
        self.assertEqual(obj.rate_days, 365)


class ZakatMinimumBaseTests(ZakatBase, TestCase):
    """المادة 27: الحد الأدنى للوعاء."""

    def _asset_heavy_company(self):
        """أصول 4,400,000 · حقوق ملكية 500,000 · أصول ثابتة 3,200,000 · ربح 400,000."""
        self.post(
            datetime.date(2026, 1, 2),
            [("1400", "3200000", "0"), ("1010", "800000", "0"), ("3000", "0", "500000"), ("2000", "0", "3500000")],
        )
        self.post(datetime.date(2026, 6, 1), [("1100", "600000", "0"), ("4000", "0", "600000")])
        self.post(datetime.date(2026, 6, 2), [("6000", "200000", "0"), ("1010", "0", "200000")])

    def test_minimum_base_used_when_base_below_adjusted_profit(self):
        self._asset_heavy_company()
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        obj = ZakatReturn(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 12, 31),
            **components,
        )
        compute_zakat(obj)
        # الوعاء الخام: 900,000 − 3,200,000 = سالب، والحد الأدنى = الأقل بين
        # (الأصول غير المحسومة 1,200,000 + 0) و(الربح المعدّل 400,000).
        self.assertEqual(obj.raw_base, Decimal("-2300000.00"))
        self.assertTrue(obj.minimum_applied)
        self.assertEqual(obj.base, Decimal("400000.00"))
        self.assertEqual(obj.amount, Decimal("10310.73"))

    def test_minimum_base_not_used_without_adjusted_profit(self):
        """المادة 27/3: وعاء سالب بلا ربح معدّل ← لا وعاء."""
        self.post(
            datetime.date(2026, 1, 2),
            [("1400", "3200000", "0"), ("1010", "800000", "0"), ("3000", "0", "500000"), ("2000", "0", "3500000")],
        )
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        obj = ZakatReturn(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 12, 31),
            **components,
        )
        compute_zakat(obj)
        self.assertFalse(obj.minimum_applied)
        self.assertEqual(obj.base, Decimal("0.00"))
        self.assertEqual(obj.amount, Decimal("0.00"))

    def test_base_above_adjusted_profit_keeps_the_computed_base(self):
        """المادة 27/2: القاعدة لا تُطبّق إلا إذا نقص الوعاء عن الربح المعدّل."""
        self.post(datetime.date(2026, 1, 2), [("1010", "1000000", "0"), ("3000", "0", "1000000")])
        self.post(datetime.date(2026, 6, 1), [("1100", "100000", "0"), ("4000", "0", "100000")])
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        obj = ZakatReturn(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 12, 31),
            **components,
        )
        compute_zakat(obj)
        self.assertEqual(obj.adjusted_profit, Decimal("100000.00"))
        self.assertFalse(obj.minimum_applied)
        self.assertEqual(obj.base, Decimal("1100000.00"))
        self.assertEqual(obj.amount, Decimal("28354.52"))

    def test_adjustment_lines_raise_adjusted_profit(self):
        """المادة 23/3: مصروف غير مقبول يُضاف بسطر وسبب."""
        self.post(datetime.date(2026, 1, 2), [("1010", "1000000", "0"), ("3000", "0", "1000000")])
        self.post(datetime.date(2026, 6, 1), [("6000", "50000", "0"), ("1010", "0", "50000")])
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        resp = self.client.post(
            ZAKAT_URL,
            {
                "period_start": "2026-01-01",
                "period_end": "2026-12-31",
                **{key: str(value) for key, value in components.items()},
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        pk = resp.data["id"]
        before = ZakatReturn.objects.get(pk=pk)
        self.assertEqual(before.book_profit, Decimal("-50000.00"))
        self.assertEqual(before.adjusted_profit, Decimal("-50000.00"))

        add = self.client.post(
            f"{ZAKAT_URL}{pk}/adjustments/",
            {"lines": [{"reason": "غرامة تأخير غير مقبولة زكويًا", "amount": "50000"}]},
            format="json",
        )
        self.assertEqual(add.status_code, 200, add.content)
        after = ZakatReturn.objects.get(pk=pk)
        self.assertEqual(after.book_profit, Decimal("-50000.00"))
        self.assertEqual(after.adjusted_profit, Decimal("0.00"))
        self.assertEqual(after.adjustment_lines.count(), 1)

    def test_adjustment_lines_refused_on_approved_return(self):
        resp = self.client.post(
            ZAKAT_URL,
            {"period_start": "2026-01-01", "period_end": "2026-11-30", "equity": "1000000"},
            format="json",
        )
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        approve_zakat(obj, user=self.approver)
        resp = self.client.post(
            f"{ZAKAT_URL}{obj.pk}/adjustments/",
            {"lines": [{"reason": "محاولة بعد الاعتماد", "amount": "1000"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class ZakatAccountMappingTests(ZakatBase, TestCase):
    """البندان ٤ و٥: خريطة الحسابات، وعدم إضافة الالتزامات المتداولة."""

    def test_default_chart_is_seeded_and_retention_payable_not_added(self):
        """مثال المقاولات: محجوز ضمان مقاولي الباطن لا يدخل الوعاء."""
        self.post(
            datetime.date(2026, 1, 2),
            [("1400", "300000", "0"), ("1010", "900000", "0"), ("3000", "0", "1000000"), ("2300", "0", "200000")],
        )
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        self.assertEqual(components["long_term_liabilities"], Decimal("0.00"))
        self.assertEqual(components["fixed_assets"], Decimal("300000.00"))
        obj = ZakatReturn(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 12, 31),
            **components,
        )
        compute_zakat(obj)
        self.assertEqual(obj.base, Decimal("700000.00"))
        self.assertEqual(obj.amount, Decimal("18043.79"))

    def test_2300_can_be_mapped_explicitly_by_the_accountant(self):
        """لو الشركة رأت غير ذلك تربطه بنفسها — الخريطة قرارها لا قرار الكود."""
        self.post(
            datetime.date(2026, 1, 2),
            [("1400", "300000", "0"), ("1010", "900000", "0"), ("3000", "0", "1000000"), ("2300", "0", "200000")],
        )
        account = get_account(self.company, "2300")
        resp = self.client.post(MAPPING_URL, {"roles": {str(account.pk): "long_term_liability"}}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        self.assertEqual(components["long_term_liabilities"], Decimal("200000.00"))

    def test_current_liability_excess_is_reported_not_added(self):
        """المادة 29/2/ب: تُحسب الزيادة وتُعرض، ولا تُضاف للوعاء (تفسير معلَّق)."""
        self.post(datetime.date(2026, 1, 2), [("1010", "100000", "0"), ("3000", "0", "100000")])
        self.post(datetime.date(2026, 6, 1), [("6000", "400000", "0"), ("2000", "0", "400000")])
        components = self.components(datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        self.assertEqual(components["current_liability_excess"], Decimal("300000.00"))
        obj = ZakatReturn(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 12, 31),
            **components,
        )
        compute_zakat(obj)
        self.assertEqual(obj.base, Decimal("0.00"))
        self.assertEqual(obj.current_liability_excess, Decimal("300000.00"))

    def test_custom_chart_refuses_with_role_names(self):
        """دليل مخصص بلا خريطة: رسالة تسمّي الناقص، لا مكوّنات صفرية."""
        other, _branch, _user = self._new_company(seed_chart=False)
        ChartOfAccount.objects.create(company=other, code="A-01", name_ar="نقدية", kind=ChartOfAccount.Kind.ASSET)
        ChartOfAccount.objects.create(company=other, code="L-01", name_ar="موردون", kind=ChartOfAccount.Kind.LIABILITY)
        with self.assertRaises(ZakatMappingMissing) as ctx:
            zakat_components_from_books(other, datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        message = str(ctx.exception)
        self.assertIn("أصول ثابتة تُحسم", message)
        self.assertIn("التزامات غير متداولة", message)

    def test_custom_chart_api_returns_400_with_missing_roles(self):
        other, _branch, other_user = self._new_company(seed_chart=False)
        ChartOfAccount.objects.create(company=other, code="A-01", name_ar="نقدية", kind=ChartOfAccount.Kind.ASSET)
        client = APIClient()
        client.force_authenticate(user=other_user)
        resp = client.get(f"{FROM_BOOKS_URL}?company={other.pk}&as_of=2026-12-31&period_start=2026-01-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("missing_roles", resp.data)
        self.assertTrue(resp.data["missing_roles"])

    def test_confirmed_mapping_with_no_roles_is_allowed(self):
        """شركة بلا أصول ثابتة ولا التزامات طويلة الأجل: التأكيد مخرجها."""
        other, _branch, _user = self._new_company(seed_chart=False)
        ChartOfAccount.objects.create(company=other, code="A-01", name_ar="نقدية", kind=ChartOfAccount.Kind.ASSET)
        confirm_zakat_mapping(other)
        components = zakat_components_from_books(other, datetime.date(2026, 12, 31), datetime.date(2026, 1, 1))
        self.assertEqual(components["fixed_assets"], Decimal("0.00"))
        self.assertEqual(components["long_term_liabilities"], Decimal("0.00"))

    def test_mapping_endpoint_lists_accounts_and_roles(self):
        resp = self.client.get(f"{MAPPING_URL}?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["confirmed"])
        self.assertTrue(any(row["role"] == ZakatAccountRole.Role.FIXED_ASSET for row in resp.data["accounts"]))
        codes = {row["code"] for row in resp.data["accounts"]}
        self.assertIn("1400", codes)
        self.assertNotIn("4000", codes)
