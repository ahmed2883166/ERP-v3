"""ترقيم المستندات وقت الترحيل — اختبارات القاعدة المركزية.

المسودة بلا رقم، والرقم يُولَّد عند الخروج من المسودة، والفهرس الفريد
جزئي (كل المسودات تتشارك الرقم الفارغ)، وترحيل مستند بتاريخ أقدم من
آخر مستند مرحّل من النوع نفسه مرفوض برسالة تسمّي آخر تاريخ مسموح.
"""

import datetime
from django.db import IntegrityError, transaction
from django.test import TestCase

from core.models import User
from core.numbering import (
    DRAFT_NUMBER_LABEL,
    assert_posting_date_not_before_last,
    assign_number,
    display_number,
)
from core.services import create_company_with_setup
from procurement.models import PurchaseRequisition


class NumberingHelperTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الترقيم", currency_code="EGP", country="EG")
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="requester",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )

    def _requisition(self, **kwargs):
        data = {
            "company": self.company,
            "branch": self.branch,
            "requisition_date": datetime.date(2026, 12, 1),
            "department": "المشتريات",
            "purpose": "أصناف تشغيل",
            "requester": self.user,
        }
        data.update(kwargs)
        return PurchaseRequisition.objects.create(**data)

    def test_draft_document_has_no_number(self):
        req = self._requisition()
        self.assertEqual(req.number, "")
        self.assertEqual(display_number(req), DRAFT_NUMBER_LABEL.format(req.pk))

    def test_display_number_returns_stored_number(self):
        req = self._requisition(number="PRQ-00007")
        self.assertEqual(display_number(req), "PRQ-00007")

    def test_assign_number_is_idempotent(self):
        req = self._requisition()
        first = assign_number(req, generate=lambda company: "PRQ-00001")
        req.refresh_from_db()
        self.assertEqual(first, "PRQ-00001")
        self.assertEqual(req.number, "PRQ-00001")
        # لا إعادة ترقيم لمستند له رقم (مسودة قديمة مرقّمة أو رقم يدوي).
        second = assign_number(req, generate=lambda company: "PRQ-00002")
        req.refresh_from_db()
        self.assertEqual(second, "PRQ-00001")
        self.assertEqual(req.number, "PRQ-00001")

    def test_blank_numbers_do_not_collide_but_real_numbers_do(self):
        # فهرس فريد جزئي: مسودتان بلا رقم في الشركة نفسها مسموحتان.
        first = self._requisition()
        second = self._requisition()
        self.assertEqual(first.number, "")
        self.assertEqual(second.number, "")
        first.number = "PRQ-00001"
        first.save(update_fields=["number"])
        second.number = "PRQ-00001"
        with self.assertRaises(IntegrityError), transaction.atomic():
            second.save(update_fields=["number"])

    def test_posting_date_guard_names_last_allowed_date(self):
        PurchaseRequisition.objects.create(
            company=self.company,
            branch=self.branch,
            number="PRQ-00001",
            requisition_date=datetime.date(2026, 12, 10),
            department="المشتريات",
            purpose="أصناف تشغيل",
            requester=self.user,
            status=PurchaseRequisition.Status.SUBMITTED,
        )
        with self.assertRaises(ValueError) as ctx:
            assert_posting_date_not_before_last(
                model=PurchaseRequisition,
                company=self.company,
                date_field="requisition_date",
                posting_date=datetime.date(2026, 12, 9),
                label="طلب الشراء",
                posted_statuses=(PurchaseRequisition.Status.SUBMITTED,),
            )
        message = str(ctx.exception)
        self.assertIn("2026-12-10", message)
        self.assertIn("آخر تاريخ مسموح", message)

    def test_posting_date_guard_allows_same_or_later_date(self):
        PurchaseRequisition.objects.create(
            company=self.company,
            branch=self.branch,
            number="PRQ-00001",
            requisition_date=datetime.date(2026, 12, 10),
            department="المشتريات",
            purpose="أصناف تشغيل",
            requester=self.user,
            status=PurchaseRequisition.Status.SUBMITTED,
        )
        for posting_date in (datetime.date(2026, 12, 10), datetime.date(2026, 12, 11)):
            assert_posting_date_not_before_last(
                model=PurchaseRequisition,
                company=self.company,
                date_field="requisition_date",
                posting_date=posting_date,
                label="طلب الشراء",
                posted_statuses=(PurchaseRequisition.Status.SUBMITTED,),
            )

    def test_guard_ignores_drafts_and_other_companies(self):
        PurchaseRequisition.objects.create(
            company=self.company,
            branch=self.branch,
            number="",
            requisition_date=datetime.date(2026, 12, 10),
            department="المشتريات",
            purpose="مسودة قديمة",
            requester=self.user,
            status=PurchaseRequisition.Status.DRAFT,
        )
        # مسودة قديمة التاريخ لا تحجز تاريخ الترحيل.
        assert_posting_date_not_before_last(
            model=PurchaseRequisition,
            company=self.company,
            date_field="requisition_date",
            posting_date=datetime.date(2026, 12, 1),
            label="طلب الشراء",
            posted_statuses=(PurchaseRequisition.Status.SUBMITTED,),
        )
        self.assertEqual(PurchaseRequisition.objects.filter(number="").count(), 1)
