"""تقرير تكلفة المشروع بتاريخ: صرفية عُكست لاحقًا تبقى تكلفة في تاريخها.

`project_cost_report(date_to=...)` يقرأ المستخلصات والشهادات بقاعدة بند ١٨٣
(`_live_at_date`: السارية في التاريخ + ما عُكس **بعده**)، لكن صرفيات المواد
وإتلاف المواد كانت تُقرأ بالحالة الحالية وحدها: صرفية ١٠ يناير عُكست في
٥ مارس تختفي من تقرير «حتى ٣١ يناير»، فتقل تكلفة المشروع ويزيد ربح الفترة
بأثر رجعي.
"""

import datetime
from decimal import Decimal

from contracting.models import MaterialIssue
from contracting.services import post_material_issue, project_cost_report, reverse_material_issue
from core.services import create_fiscal_year
from retail.costing import receive_stock
from retail.models import Product
from treasury.models import TreasuryTransaction

from .tests_dec14_batch4 import MaterialIssueTrackedStockTests


class ProjectCostReportAsOfReversalTests(MaterialIssueTrackedStockTests):
    ISSUE_DATE = datetime.date(2026, 1, 10)
    REVERSAL_DATE = datetime.date(2026, 3, 5)
    AS_OF = datetime.date(2026, 1, 31)

    def setUp(self):
        super().setUp()
        # سنة ٢٠٢٦ مالية مفتوحة: تواريخ المستند في الماضي بالنسبة لتاريخ التشغيل.
        create_fiscal_year(self.company, 2026)
        self.product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM-ASOF",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="recv-asof",
        )

    def _posted_then_reversed_issue(self):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal("10"),
            issue_date=self.ISSUE_DATE,
        )
        post_material_issue(issue.pk, company=self.company, actor=self.user)
        issue.refresh_from_db()
        self.assertEqual(issue.total_cost, Decimal("1000.00"))
        reverse_material_issue(issue.pk, company=self.company, actor=self.user, entry_date=self.REVERSAL_DATE)
        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssue.Status.REVERSED)
        return issue

    def test_report_before_the_reversal_keeps_the_issue_cost(self):
        self._posted_then_reversed_issue()
        report = project_cost_report(self.project, date_to=self.AS_OF)
        self.assertEqual(Decimal(report["materials_cost"]), Decimal("1000.00"))

    def test_report_after_the_reversal_drops_the_issue_cost(self):
        self._posted_then_reversed_issue()
        report = project_cost_report(self.project, date_to=datetime.date(2026, 3, 31))
        self.assertEqual(Decimal(report["materials_cost"]), Decimal("0.00"))


class ProjectCostAsOfOtherCostsTests(ProjectCostReportAsOfReversalTests):
    """نفس القاعدة على المصروف المباشر وتكاليف العمالة/المعدات ودفعات مقاولي الباطن.

    المستند يُحسب في تاريخ `date_to` لو كان مرحّلًا فيه ولسه ما اتعكسش في أو
    قبله؛ فلتر الحالة الحالية كان يستبعده من كل تاريخ فيقلّ ربح فترة سابقة.
    """

    def _treasury(self):
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        from treasury.services import post_treasury_transaction

        account = get_account(self.company, "1000")
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=account,
            current_balance=Decimal("0"),
        )
        # رصيد افتتاحي قبل تاريخ المصروف: الصرف بلا رصيد يرفع تحذير الخزينة
        # السالبة بدل أن يمضي، والاختبار عن التاريخ لا عن الرصيد.
        post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 5),
            description="رصيد افتتاحي للاختبار",
            created_by=self.user,
        )
        return treasury

    def _direct_expense(self, amount="100000"):
        from contracting.services import create_direct_expense, reverse_direct_expense

        expense = create_direct_expense(
            company=self.company,
            branch=self.branch,
            project=self.project,
            expense_date=self.ISSUE_DATE,
            amount=Decimal(amount),
            description="مصروف مباشر",
            treasury_account=self._treasury(),
            user=self.user,
        )
        reverse_direct_expense(expense.pk, company=self.company, actor=self.user)
        expense.refresh_from_db()
        self.assertEqual(expense.status, "REVERSED")
        return expense

    def test_direct_expense_reversed_later_stays_in_the_earlier_report(self):
        self._direct_expense()
        report = project_cost_report(self.project, date_to=self.AS_OF)
        self.assertEqual(Decimal(report["direct_expenses"]), Decimal("100000.00"))

    def test_direct_expense_leaves_the_report_after_the_reversal(self):
        from core.clock import today as clock_today

        self._direct_expense()
        # تاريخ العكس = اليوم (العكس لا يُؤرَّخ في الماضي)، فالتقرير حتى اليوم
        # يرى العكس ويسقط المصروف.
        report = project_cost_report(self.project, date_to=clock_today())
        self.assertEqual(Decimal(report["direct_expenses"]), Decimal("0.00"))

    def test_resource_cost_reversed_later_stays_in_the_earlier_report(self):
        from contracting.services import post_project_resource_cost, reverse_project_resource_cost
        from contracting.models import ProjectResourceCost

        cost = ProjectResourceCost.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            kind=ProjectResourceCost.Kind.LABOR,
            cost_date=self.ISSUE_DATE,
            description="عمالة المشروع",
            hours=Decimal("100"),
            rate=Decimal("50"),
            amount=Decimal("5000"),
            treasury_account=self._treasury(),
        )
        post_project_resource_cost(cost.pk, company=self.company, actor=self.user)
        reverse_project_resource_cost(cost.pk, company=self.company, actor=self.user)
        cost.refresh_from_db()
        self.assertEqual(cost.status, "REVERSED")

        earlier = project_cost_report(self.project, date_to=self.AS_OF)
        self.assertEqual(Decimal(earlier["labor_cost"]), Decimal("5000.00"))
        from core.clock import today as clock_today

        later = project_cost_report(self.project, date_to=clock_today())
        self.assertEqual(Decimal(later["labor_cost"]), Decimal("0.00"))

    def test_unlinked_subcontractor_payment_reversed_later_stays_in_the_earlier_report(self):
        from contracting.models import Subcontractor, SubcontractorContract, SubcontractorPayment

        subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        contract = SubcontractorContract.objects.create(
            company=self.company,
            project=self.project,
            subcontractor=subcontractor,
            number="SC-ASOF",
            title="عقد باطن",
            amount=Decimal("50000"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        treasury = self._treasury()
        from treasury.services import post_treasury_transaction

        reversal = post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("7000"),
            transaction_date=self.REVERSAL_DATE,
            description="عكس دفعة مقاول",
            created_by=self.user,
        )
        SubcontractorPayment.objects.create(
            company=self.company,
            branch=self.branch,
            contract=contract,
            treasury_account=treasury,
            payment_date=self.ISSUE_DATE,
            amount=Decimal("7000"),
            status=SubcontractorPayment.Status.REVERSED,
            reversal_transaction=reversal,
            number="SP-ASOF",
        )

        earlier = project_cost_report(self.project, date_to=self.AS_OF)
        self.assertEqual(Decimal(earlier["subcontractor_cost"]), Decimal("7000.00"))
        later = project_cost_report(self.project, date_to=datetime.date(2026, 3, 31))
        self.assertEqual(Decimal(later["subcontractor_cost"]), Decimal("0.00"))
