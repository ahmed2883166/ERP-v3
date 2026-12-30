"""٣٠ ديسمبر — دفعة ٢١٠٠: الترحيل والإقرار يقرآن حساب الضريبة نفسه.

العيب (تقرير مراجعة ٢٩/١٢): ٢٢ موضعًا تُقيّد أو تقرأ ٢١٠٠ بالكود المحفور
رغم وجود `input_vat_account` في إعدادات المحاسبة. تصحيح الترحيل وحده كان
يجعل المشكلة أكبر: شركة تربط ضريبتها على حساب آخر تُرحّل عليه، ويبقى
الإقرار يقرأ ٢١٠٠ فيرى صفرًا ويُعلن ضريبة غير مستحقة.

الدفعة تغيّر الطرفين معًا — الترحيل (retail، restaurant، accruals،
foreigntrade، medical، contracting) والقراءة (tax، reports) — عبر دالة
واحدة `vat_account(company)`: الربط أولًا، و٢١٠٠ سقوط أخير.

هذا الملف يثبت عقد الدفعة: ما يُرحَّل على الحساب المربوط يراه الإقرار،
وما لا يُربط يبقى على ٢١٠٠ كما كان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import get_account, post_journal
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from accounting.services import seed_default_chart
from permissions.services import assign_role, seed_default_roles
from tax.services import vat_account_balance, vat_opening_balance, wht_account_balance


class VatLinkBatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company = create_company_with_setup(name="شركة دفعة الضريبة")
        seed_default_chart(company)
        cls.company = company
        cls.branch = company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="vat-admin", password="x", role=User.Role.ADMIN, company=company, branch=cls.branch
        )
        roles = seed_default_roles(company)
        assign_role(cls.user, roles["admin"], company, cls.branch)
        create_fiscal_year(company, 2026)
        cls.vat_link = ChartOfAccount.objects.create(
            company=company, code="2195", name_ar="ضريبة قيمة مضافة مربوطة", kind=ChartOfAccount.Kind.LIABILITY
        )
        cls.wht_link = ChartOfAccount.objects.create(
            company=company, code="2135", name_ar="خصم منبع مربوط", kind=ChartOfAccount.Kind.LIABILITY
        )

    def _link(self, vat=True, wht=False):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        if vat:
            settings_row.input_vat_account = self.vat_link
        if wht:
            settings_row.withholding_tax_account = self.wht_link
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])

    def _post_vat(self, amount, date=None):
        post_journal(
            company=self.company,
            entry_date=date or datetime.date(2026, 1, 15),
            description="ضريبة مخرجات مرحّلة",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": amount, "credit": Decimal("0")},
                {"account": self.vat_link, "debit": Decimal("0"), "credit": amount},
            ],
            source_type="test_vat",
        )

    def test_account_balance_follows_the_link(self):
        self._link(vat=True)
        self._post_vat(Decimal("140"))

        self.assertEqual(vat_account_balance(self.company), Decimal("140"))

    def test_opening_balance_of_the_next_period_sees_the_linked_account(self):
        """الإقرار يقرأ الافتتاحي من الحساب المربوط — وهو نفس ما رُحّل عليه."""
        self._link(vat=True)
        self._post_vat(Decimal("140"))

        opening = vat_opening_balance(self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))

        self.assertEqual(Decimal(str(opening)), Decimal("140"))

    def test_withholding_balance_follows_the_link(self):
        self._link(vat=True, wht=True)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="خصم منبع مرحّل",
            lines=[
                {"account": get_account(self.company, "2000"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal("990")},
                {"account": self.wht_link, "debit": Decimal("0"), "credit": Decimal("10")},
            ],
            source_type="test_wht",
        )

        self.assertEqual(wht_account_balance(self.company), Decimal("10"))

    def test_without_links_the_standard_accounts_still_work(self):
        """شركة بلا ربط: ٢١٠٠/٢١٣٠ كما كان — لا تغيير سلوك."""
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="ضريبة على الحساب القياسي",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("114"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": Decimal("14")},
            ],
            source_type="test_vat_plain",
        )

        self.assertEqual(vat_account_balance(self.company), Decimal("14"))
        self.assertEqual(vat_opening_balance(self.company, datetime.date(2026, 2, 1)), Decimal("14"))
