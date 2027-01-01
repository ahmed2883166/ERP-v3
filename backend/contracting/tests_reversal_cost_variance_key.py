"""عكس صرفية المواد: فروق التكلفة (5100) تُعكس بمفتاح الترحيل نفسه وبتاريخ العكس.

الترحيل يكتب قيد الفرق بمفتاح ``material_issue:{issue.pk}:{product.pk}``
(retail/costing يبني ``f"{source_type}:{source_id}:{product.pk}"``)، بينما
العكس كان يبحث بـ``material_issue:{issue.number}:`` — ورقم المستند نص
(مثل MIS-0001) لا الـpk، فالبحث لا يطابق أي قيد أبدًا وترجع الدالة [] بصمت:
يُعكس قيد الصرفية ويبقى فرق التكلفة قائمًا في 5100/1200.

وكذلك كان عكس الفرق يؤرَّخ بتاريخ الصرفية بينما قيد العكس الأساسي بتاريخ
العكس، فينفصل أثر العكس بين شهرين.
"""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import get_or_create_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product
from warehouses.models import Warehouse

from .models import Contract, MaterialIssue, Project
from .services import post_material_issue, reverse_material_issue


class MaterialIssueCostVarianceReversalTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة صرفية بفرق تكلفة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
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
            number="C-CV-1",
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        self.warehouse = Warehouse.objects.create(
            company=company, branch=branch, code="CWV1", name="مخزن الصرف", is_default=True
        )
        self.product = Product.objects.create(
            company=company,
            name="حديد",
            sku="MI-CV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="mi-cv-recv",
            warehouse=self.warehouse,
        )
        self.issue_date = timezone.localdate() - timedelta(days=10)

    def _posted_issue(self):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal("5"),
            issue_date=self.issue_date,
        )
        return post_material_issue(issue.pk, company=self.company, actor=self.user)

    def _variance_entry(self, issue):
        """قيد فرق تكلفة بالمفتاح الذي يكتبه محرك التكلفة فعلًا."""
        return post_journal(
            company=self.company,
            entry_date=issue.issue_date,
            description="فرق تكلفة صرف صرفية مواد",
            source_type="stock_cost_variance",
            source_id=f"material_issue:{issue.pk}:{self.product.pk}",
            lines=[
                {
                    "account": get_or_create_account(self.company, "1200"),
                    "debit": Decimal("25"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "5100"),
                    "debit": Decimal("0"),
                    "credit": Decimal("25"),
                },
            ],
            created_by=self.user,
            branch=self.branch,
        )

    def _variance_reversal(self, issue):
        return JournalEntry.objects.get(
            source_type="stock_cost_variance_reversal",
            source_id=f"material_issue:{issue.pk}:{self.product.pk}",
        )

    def test_cost_variance_entry_is_reversed_by_the_posting_key(self):
        """فرق التكلفة المكتوب بمفتاح الـpk يُعكس مع الصرفية."""
        issue = self._posted_issue()
        self._variance_entry(issue)

        reverse_material_issue(issue.pk, company=self.company, actor=self.user)

        self.assertEqual(self._variance_reversal(issue).status, JournalEntry.Status.POSTED)

    def test_cost_variance_reversal_lands_on_the_reversal_day(self):
        """عكس الفرق بتاريخ العكس لا بتاريخ الصرفية (صرفية قبل ١٠ أيام)."""
        issue = self._posted_issue()
        self._variance_entry(issue)

        reverse_material_issue(issue.pk, company=self.company, actor=self.user)

        self.assertEqual(self._variance_reversal(issue).entry_date, timezone.localdate())

    def test_explicit_reversal_date_applies_to_both_entries(self):
        """تاريخ عكس صريح واحد لقيد العكس وقيد الفرق معًا."""
        issue = self._posted_issue()
        self._variance_entry(issue)
        chosen = self.issue_date + timedelta(days=3)

        reverse_material_issue(issue.pk, company=self.company, actor=self.user, entry_date=chosen)

        issue.refresh_from_db()
        self.assertEqual(self._variance_reversal(issue).entry_date, chosen)
        self.assertEqual(issue.journal_entry.reversals.get().entry_date, chosen)

    def test_reversal_date_cannot_precede_the_issue(self):
        """عكس الصرفية بتاريخ قبل الصرفية مرفوض بلا أي أثر."""
        issue = self._posted_issue()
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ المستند"):
            reverse_material_issue(
                issue.pk,
                company=self.company,
                actor=self.user,
                entry_date=self.issue_date - timedelta(days=1),
            )
        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssue.Status.POSTED)
