"""fixes29 batch3: بنود المستخلص تحت قفل، وفرع قيد التحصيل صريح.

1) `apply_billing_adjustments` كان بلا @transaction.atomic وبلا قفل صف
   المستخلص: تعديلان متزامنان يحذفان بنود بعضهما. التست يمرّر كائنًا
   قديمًا (حالته DRAFT) لمستخلص صار معتمدًا في القاعدة — بلا قفل كان
   يمر ويحذف البنود.
2) `collect_billing` كان ينادي post_treasury_transaction بلا branch،
   فقيد التحصيل ياخد فرع حساب الخزينة؛ خزينة على مستوى الشركة (بلا
   فرع) كانت تطلّع قيدًا بلا فرع لمستخلص له فرع.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from contracting.models import BillingLine, ProgressBilling
from contracting.services import apply_billing_adjustments, collect_billing
from contracting.tests_collect_branch import CollectBillingBranchTests
from treasury.models import TreasuryAccount


class BillingAdjustmentsLockTests(CollectBillingBranchTests):
    def test_stale_draft_billing_cannot_be_adjusted_after_approval(self):
        # مستخلص مسودة قُرئ قبل الاعتماد — يمثّل طلبًا متزامنًا.
        project = self.billing.project
        draft = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=self.billing.contract,
            number="PB-STALE",
            billing_date=datetime.date.today(),
            retention_rate=Decimal("10"),
        )
        boq = project.boq_items.first()
        BillingLine.objects.create(
            billing=draft, boq_item=boq, executed_quantity=Decimal("1"), unit_price=Decimal("1000")
        )
        stale = ProgressBilling.objects.get(pk=draft.pk)
        self.assertEqual(stale.status, ProgressBilling.Status.DRAFT)

        # اعتماد في "طلب آخر" ثم تعديل بالكائن القديم.
        ProgressBilling.objects.filter(pk=draft.pk).update(status=ProgressBilling.Status.APPROVED)

        with self.assertRaises(ValueError):
            apply_billing_adjustments(stale, adjustments=[])

        draft.refresh_from_db()
        self.assertEqual(draft.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(draft.lines.count(), 1)


class CollectionJournalBranchTests(CollectBillingBranchTests):
    def test_company_level_treasury_collection_uses_document_branch(self):
        # خزينة بلا فرع (مستوى الشركة) — القيد يجب أن يحمل فرع المستند.
        branchless = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة الشركة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        collection = collect_billing(
            company=self.company,
            branch=self.branch,
            billing=self.billing,
            treasury_account=branchless,
            collection_date=datetime.date.today(),
            amount=Decimal("5000"),
            user=self.user,
        )
        entry = collection.treasury_transaction.journal_entry
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.assertEqual({line.branch_id for line in entry.lines.all()}, {self.branch.pk})
