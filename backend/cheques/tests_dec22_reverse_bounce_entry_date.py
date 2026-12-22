"""تاريخ إعادة ترحيل إصدار الشيك الصادر المؤجل عند عكس الارتداد — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #١٢: في `reverse_bounce` كان فرع الشيك الوارد يمرّر
`entry_date=action_date` لـ`ensure_receipt_entry`، وفرع الشيك الصادر المؤجل
ينادي `post_dated.post_issue` **بلا تاريخ**، فيرحّل زوج الإصدار بتاريخ إصدار
الشيك الأصلي — قيد في الماضي (قد تكون فترته مقفلة) بدل تاريخ الإجراء.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from cheques.models import Cheque
from cheques.services import create_cheque
from modules.tests import make_company
from partners.models import Supplier
from purchasing.models import SupplierPayment
from treasury.models import TreasuryAccount


class ReverseBounceEntryDateTests(TestCase):
    def setUp(self):
        from core.services import create_fiscal_year

        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        create_fiscal_year(self.company, self.today.year + 1)
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.supplier = Supplier.objects.create(
            company=self.company, name="مورّد الشيك المؤجل", opening_balance=Decimal("0")
        )
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="فاتورة شراء اختبار",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            created_by=self.user,
        )
        from purchasing.models import PurchaseInvoice

        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-PD-9",
            status=PurchaseInvoice.Status.POSTED,
            invoice_date=self.today,
            total=Decimal("5000"),
            subtotal=Decimal("5000"),
        )

    def test_reissue_can_be_dated_on_the_action_date(self):
        """post_issue يقبل تاريخًا صريحًا — وهو ما يمرّره reverse_bounce.

        قبل الإصلاح لم يكن للمعامل وجود أصلًا (TypeError)، فكان إعادة ترحيل
        الإصدار بعد عكس الارتداد تقع دائمًا بتاريخ إصدار الشيك الأصلي.
        """
        from cheques import post_dated

        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="PD-12",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=10),
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )
        # إلغاء أثر الإصدار كما يقع عند الارتداد، ثم إعادة الترحيل بتاريخ الإجراء.
        post_dated.undo_issue(cheque)
        cheque.refresh_from_db()
        self.assertIsNone(cheque.post_dated_issue_payment_id)

        action_date = self.today - datetime.timedelta(days=5)
        post_dated.post_issue(cheque, user=self.user, branch=self.branch, entry_date=action_date)
        cheque.refresh_from_db()

        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        payment = SupplierPayment.objects.get(pk=cheque.post_dated_issue_payment_id)
        self.assertEqual(payment.payment_date, action_date)
        self.assertEqual(cheque.post_dated_interim_entry.entry_date, action_date)
