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
        reverse_material_issue(
            issue.pk, company=self.company, actor=self.user, entry_date=self.REVERSAL_DATE
        )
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
