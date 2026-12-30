"""٣٠ ديسمبر — حسابات المقاولات من حساب الصنف وربط الشركة.

العيب (تقرير مراجعة ٢٩/١٢، الصف ٩): `contracting.services._accounts` كانت
تحمل ١٢٠٠/٢١٠٠ محفورة، و`post_material_loss` كانت تُقيّد دائن ١٢٠٠ ثابتًا:
  - ١٢٠٠: صرف المواد ومرتجعها وإتلافها تُقيَّد على ١٢٠٠ مهما كان حساب
    مخزون الصنف أو فئته، فمادة في فئة «مواد مشاريع» بحساب مخصص تخرج من
    الجذر — رصيد الصنف المخصص لا ينقص وقيمة المخزون في الدفتر خاطئة.
  - ٢١٠٠: ضريبة المستخلص كانت تُقيَّد على ٢١٠٠ رغم وجود
    `input_vat_account` في إعدادات المحاسبة.

القاعدة: حساب الصنف (منتج ← فئة ← ١٢٠٠)، والربط قبل الكود القياسي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import get_account
from contracting.models import MaterialIssue, MaterialLoss
from contracting.services import _accounts, post_material_issue, post_material_loss
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product

from .models import Contract, Project


def entry_lines(company, source_type, source_id):
    entry = JournalEntry.objects.get(company=company, source_type=source_type, source_id=str(source_id))
    return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}


class ContractingAccountLinkTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة ربط حسابات المقاولات")
        from accounting.services import seed_default_chart

        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company, self.branch, self.user = company, branch, user
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=company,
            branch=branch,
            name="مشروع",
            client=customer,
            status=Project.Status.ACTIVE,
        )
        Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        self.custom_inventory = ChartOfAccount.objects.create(
            company=self.company,
            code="1291",
            name_ar="مخزون مواد مشاريع",
            kind=ChartOfAccount.Kind.ASSET,
        )
        self.custom_vat = ChartOfAccount.objects.create(
            company=self.company,
            code="2198",
            name_ar="ضريبة مستخلصات مربوطة",
            kind=ChartOfAccount.Kind.LIABILITY,
        )

    def _product(self, sku="CEM-LINK", custom=True):
        product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        if custom:
            product.inventory_account = self.custom_inventory
            product.save(update_fields=["inventory_account"])
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id=f"recv-{sku}",
        )
        return product

    def test_material_issue_credits_the_product_inventory_account(self):
        product = self._product()
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=Decimal("4"),
            issue_date=datetime.date.today(),
        )

        post_material_issue(issue.pk, company=self.company, actor=self.user)

        lines = entry_lines(self.company, "material_issue", issue.pk)
        self.assertEqual(lines.get("1291"), (Decimal("0.00"), Decimal("400.00")))
        self.assertNotIn("1200", lines)

    def test_material_issue_without_product_mapping_keeps_1200(self):
        product = self._product(sku="CEM-PLAIN", custom=False)
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=Decimal("4"),
            issue_date=datetime.date.today(),
        )

        post_material_issue(issue.pk, company=self.company, actor=self.user)

        lines = entry_lines(self.company, "material_issue", issue.pk)
        self.assertEqual(lines.get("1200"), (Decimal("0.00"), Decimal("400.00")))

    def test_material_loss_credits_the_product_inventory_account(self):
        product = self._product(sku="CEM-LOSS")
        loss = MaterialLoss.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=Decimal("2"),
            reason=MaterialLoss.Reason.DAMAGE,
            loss_date=datetime.date.today(),
        )

        post_material_loss(loss.pk, company=self.company)

        lines = entry_lines(self.company, "material_loss", loss.pk)
        self.assertEqual(lines.get("1291"), (Decimal("0.00"), Decimal("200.00")))
        self.assertNotIn("1200", lines)

    def test_accounts_helper_reads_the_vat_link(self):
        self.assertEqual(_accounts(self.company)["tax"].pk, get_account(self.company, "2100").pk)
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = self.custom_vat
        settings_row.save(update_fields=["input_vat_account"])
        self.assertEqual(_accounts(self.company)["tax"].pk, self.custom_vat.pk)
