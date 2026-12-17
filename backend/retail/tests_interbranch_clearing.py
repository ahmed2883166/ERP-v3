"""تحويل المخزون بين فرعين: قيد جاري بين الفروع (1900) يحفظ توازن كل فرع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from retail.models import Product, Stock
from retail.tests import make_company


class InterBranchTransferClearingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = cls.company.branches.create(name="فرع 2")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def _post_transfer(self, quantity="4"):
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "from_branch": self.branch.pk,
                "to_branch": self.branch2.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": quantity}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/retail/transfers/{resp.data['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        return JournalEntry.objects.get(
            pk=posted.data.get("journal_entry")
            or JournalEntry.objects.filter(company=self.company, source_type="stock_transfer").latest("id").pk
        )

    def test_transfer_posts_interbranch_clearing_and_keeps_each_branch_balanced(self):
        entry = self._post_transfer()
        lines = list(entry.lines.select_related("account").all())
        clearing = [l for l in lines if l.account.code == "1900"]
        inventory = [l for l in lines if l.account.code == "1200"]
        self.assertEqual(len(clearing), 2, "قيد التحويل يجب أن يحمل طرفي 1900")
        self.assertEqual(len(inventory), 2)
        # الشركة كلها: 1900 صفر (مدين الفرع المستلم = دائن الفرع المرسل)
        self.assertEqual(sum(l.debit for l in clearing), sum(l.credit for l in clearing))
        # كل فرع على حدة متوازن داخل القيد: مدينه = دائنه
        for branch in (self.branch, self.branch2):
            branch_lines = [l for l in lines if l.branch_id == branch.pk]
            self.assertEqual(
                sum(l.debit for l in branch_lines),
                sum(l.credit for l in branch_lines),
                f"قيد التحويل يترك فرع {branch.name} غير متوازن",
            )
        # الفرع المرسل: خرج المخزون بقيمته وقابله مستحق على الفرع المستلم
        self.assertEqual(sum(l.debit for l in clearing if l.branch_id == self.branch.pk), Decimal("200.00"))

    def test_same_branch_transfer_posts_no_journal(self):
        before = JournalEntry.objects.filter(company=self.company).count()
        w1 = self.company.warehouses.create(branch=self.branch, code="W1", name="مخزن 1", is_default=True)
        w2 = self.company.warehouses.create(branch=self.branch, code="W2", name="مخزن 2")
        Stock.objects.filter(branch=self.branch, product=self.product).update(warehouse=w1)
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "from_branch": self.branch.pk,
                "to_branch": self.branch.pk,
                "from_warehouse": w1.pk,
                "to_warehouse": w2.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/retail/transfers/{resp.data['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before)


class TransferClearingBackfillTests(TestCase):
    """سكربت ترحيل التحويلات القديمة: يعمل مرة واحدة ولا يكرر."""

    def setUp(self):
        from decimal import Decimal

        from retail.models import Product, Stock
        from retail.tests import make_company

        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.branch2 = self.company.branches.create(name="فرع 2")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "from_branch": self.branch.pk,
                "to_branch": self.branch2.pk,
                "transfer_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": "4"}],
            },
            format="json",
        )
        self.client.post(f"/api/retail/transfers/{resp.data['id']}/post/")
        # محاكاة قيد قديم (قبل الإصلاح): نحذف طرفي 1900 من قيد التحويل
        entry = JournalEntry.objects.filter(company=self.company, source_type="stock_transfer").latest("id")
        entry.lines.filter(account__code="1900").delete()
        self.legacy = entry

    def _run(self):
        from django.core.management import call_command
        from io import StringIO

        call_command("backfill_transfer_clearing", company=self.company.pk, stdout=StringIO())

    def test_backfill_adds_clearing_once(self):
        from accounting.models import JournalLine

        self.assertFalse(JournalLine.objects.filter(entry=self.legacy, account__code="1900").exists())
        self._run()
        self._run()  # إعادة التشغيل لا تُنشئ تكرارًا
        fixes = JournalEntry.objects.filter(company=self.company, source_type="stock_transfer_clearing")
        self.assertEqual(fixes.count(), 1)
        lines = list(fixes.first().lines.select_related("account").all())
        self.assertEqual({l.account.code for l in lines}, {"1900"})
        self.assertEqual(sum(l.debit for l in lines), sum(l.credit for l in lines))
        # كل فرع توازن بعد التصحيح: صافي 1200 الأصلي + صافي 1900 = صفر.
        # (طرفا 1900 نفسيهما متعاكسان بالتصميم — كل فرع يحمل طرفًا واحدًا.)
        for branch in (self.branch, self.branch2):
            original = [l for l in self.legacy.lines.filter(account__code="1200", branch=branch).all()]
            fix_lines = [l for l in lines if l.branch_id == branch.pk]
            net = sum(l.debit - l.credit for l in original) + sum(l.debit - l.credit for l in fix_lines)
            self.assertEqual(net, Decimal("0"), f"الفرع {branch.pk} غير متوازن")
