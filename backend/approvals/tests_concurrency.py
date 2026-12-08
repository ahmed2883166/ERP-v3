"""اعتماد ورفض متزامنان على طلب الاعتماد نفسه: قرار واحد فقط."""

import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase

from approvals.models import FinancialApprovalRequest
from approvals.services import approve_approval_request, reject_approval_request
from approvals.tests import make_company
from audit.models import AuditLog
from core.models import User
from permissions.services import assign_role, seed_default_roles


class ApprovalDecisionConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.approver, _ = make_company()
        roles = seed_default_roles(self.company)
        self.rejecter = User.objects.create_user(
            username="rejecter",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.rejecter, roles["admin"], self.company, self.branch)
        self.request = FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.PURCHASE_INVOICE,
            document_id=1,
            document_number="PI-1",
            requested_amount=Decimal("100"),
            reason="اعتماد مطلوب",
            status=FinancialApprovalRequest.Status.PENDING,
            requested_by=self.user,
        )

    def test_concurrent_approve_and_reject_only_one_decision(self):
        # نسختان قُرئتا قبل القرار، وكلتاهما ترى PENDING.
        approve_copy = FinancialApprovalRequest.objects.get(pk=self.request.pk)
        reject_copy = FinancialApprovalRequest.objects.get(pk=self.request.pk)
        barrier = threading.Barrier(2)
        results = {}

        def decide(name, fn):
            try:
                barrier.wait(timeout=10)
                results[name] = ("ok", fn().status)
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results[name] = ("err", str(exc))
            finally:
                connection.close()

        threads = [
            threading.Thread(
                target=decide,
                args=("approve", lambda: approve_approval_request(approve_copy, user=self.approver)),
            ),
            threading.Thread(
                target=decide,
                args=(
                    "reject",
                    lambda: reject_approval_request(reject_copy, user=self.rejecter, reason="غير مبرر"),
                ),
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(sorted(kind for kind, _ in results.values()), ["err", "ok"], results)

        final = FinancialApprovalRequest.objects.get(pk=self.request.pk)
        winner = "approve" if results["approve"][0] == "ok" else "reject"
        expected_status = (
            FinancialApprovalRequest.Status.APPROVED
            if winner == "approve"
            else FinancialApprovalRequest.Status.REJECTED
        )
        expected_user = self.approver if winner == "approve" else self.rejecter
        self.assertEqual(final.status, expected_status)
        self.assertEqual(final.approved_by_id, expected_user.pk)
        self.assertIsNotNone(final.approved_at)
        if winner == "approve":
            self.assertEqual(final.rejection_reason, "")
        else:
            self.assertEqual(final.rejection_reason, "غير مبرر")

        decisions = list(
            AuditLog.objects.filter(
                resource_type="financial_approval_request",
                object_id=self.request.pk,
                action__in=["approve", "reject"],
            )
        )
        self.assertEqual(len(decisions), 1, decisions)
        self.assertEqual(decisions[0].action, winner)
        self.assertEqual(decisions[0].user_id, expected_user.pk)
