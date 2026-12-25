"""M-018: الشيك البديل للشيك المرتد ورسوم الارتداد.

اللي كان على main: تاريخ الارتداد وسببه، وإلغاء الشيك المرتد، وإعادة
استخدام رقم الملغى. اللي كان ناقصًا: لا شيك بديل مرتبط بالمرتد (فيبقى
للعميل ورقتان بلا صلة وتضيع المتابعة)، ولا مسار لتسجيل رسوم البنك على
الارتداد.

(تقرير أعمار الشيكات M-017 ليس هنا: نسخة وكيل الخزينة هي الأصل.)
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import accounting_settings, get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, charge_bounce_fee, create_cheque, replace_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeReplaceBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل أعمار", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد أعمار", opening_balance=0)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        # بند ٣٢: استلام الشيك الوارد المؤجل يُرحّل «مدين أوراق قبض / دائن
        # العميل»، فالحساب لازم يكون مربوطًا قبل إنشاء أي شيك وارد. التستات
        # هنا عن رسوم الارتداد، فلا تُفشل بسبب ربط لا يخصها.
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self, number="CH-A1", due_in_days=30, amount="1000", kind=Cheque.Kind.RECEIVED):
        # الإصدار دائمًا قبل الاستحقاق: شيك فات استحقاقه يُسجَّل بإصدار أقدم.
        issue = self.today - datetime.timedelta(days=abs(due_in_days) + 30)
        return create_cheque(
            company=self.company,
            kind=kind,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=issue,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )


class ChequeReplacementTests(ChequeReplaceBase):
    def test_replacement_links_both_cheques(self):
        bounced = self._cheque("CH-OLD", due_in_days=-10, amount="1500")
        bounce_cheque(bounced, user=self.user, reason="رصيد غير كافٍ")

        replacement = replace_cheque(
            bounced,
            cheque_number="CH-NEW",
            due_date=self.today + datetime.timedelta(days=20),
            user=self.user,
        )

        bounced.refresh_from_db()
        self.assertIn("CH-NEW", bounced.notes)
        self.assertIn("CH-OLD", replacement.notes)
        # الربط الحقيقي بالأصل (كان نصًّا في الملاحظات فقط).
        self.assertEqual(replacement.replaces_id, bounced.pk)
        self.assertEqual(bounced.replaced_by.first().pk, replacement.pk)
        # الورقة الجديدة مستند كامل: نفس الطرف والمبلغ والنوع وحساب البنك.
        self.assertEqual(replacement.amount, Decimal("1500"))
        self.assertEqual(replacement.kind, bounced.kind)
        self.assertEqual(replacement.customer_id, bounced.customer_id)
        self.assertEqual(replacement.treasury_account_id, bounced.treasury_account_id)
        self.assertEqual(replacement.status, Cheque.Status.PENDING)

    def test_replacement_refused_for_cheque_that_did_not_bounce(self):
        pending = self._cheque("CH-P1", due_in_days=10)
        with self.assertRaises(ValueError):
            replace_cheque(pending, cheque_number="CH-P2", user=self.user)

    def test_replacement_endpoint_creates_the_new_cheque(self):
        bounced = self._cheque("CH-E1", due_in_days=-10)
        bounce_cheque(bounced, user=self.user, reason="محجوز")
        response = self.client.post(
            f"/api/cheques/cheques/{bounced.pk}/replace/",
            {"cheque_number": "CH-E2", "due_date": (self.today + datetime.timedelta(days=15)).isoformat()},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["cheque_number"], "CH-E2")
        self.assertEqual(Cheque.objects.filter(company=self.company, cheque_number="CH-E2").count(), 1)

    def test_bounce_fee_posts_a_treasury_payment_on_the_chosen_expense(self):
        """الرسوم مصروف بنكي على حساب يختاره المحاسب — صرف من الخزينة."""
        bounced = self._cheque("CH-F1", due_in_days=-10, amount="2000")
        bounce_cheque(bounced, user=self.user, reason="رصيد غير كافٍ")
        expense = get_account(self.company, "6000")
        # رصيد افتتاحي في البنك حتى يتحمل الصرف.
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=self.today - datetime.timedelta(days=30),
            description="إيداع",
            created_by=self.user,
        )

        movement = charge_bounce_fee(bounced, amount="150", expense_account=expense, user=self.user)

        self.assertEqual(movement.amount, Decimal("150"))
        self.assertEqual(movement.journal_entry.source_type, "cheque_bounce_fee")
        self.assertEqual(movement.journal_entry.source_id, str(bounced.pk))
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("850.00"))

    def test_bounce_fee_refused_on_a_cheque_that_did_not_bounce(self):
        pending = self._cheque("CH-F2", due_in_days=10)
        with self.assertRaises(ValueError):
            charge_bounce_fee(pending, amount="100", expense_account=get_account(self.company, "6000"), user=self.user)
