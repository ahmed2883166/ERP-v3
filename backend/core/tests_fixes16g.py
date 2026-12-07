"""T3/T4: عدّاد Sequence لكل (شركة، نوع) + حذف توكنات إعادة التعيين."""

import threading

from django.db import connection
from django.test import TestCase, TransactionTestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import Company, Sequence, User
from core.services import create_company_with_setup, next_number

from core.tests_branch_scoping import make_company


class SequenceConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company = create_company_with_setup(name="شركة الترقيم", currency_code="EGP", country="EG")

    def test_concurrent_next_number_unique(self):
        barrier = threading.Barrier(8)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=30)
                company = Company.objects.get(pk=self.company.pk)
                results.append(next_number(company, "invoice_counter", "INV"))
            except Exception as exc:  # noqa: BLE001 - تُفحص في الأسفل
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [f"INV-{value:05d}" for value in range(1, 9)])
        sequence = Sequence.objects.get(company=self.company, doc_type="invoice_counter")
        self.assertEqual(sequence.value, 8)
        # صف الشركة نفسه لم يُلمس: العدّاد القديم ثابت.
        self.company.refresh_from_db()
        self.assertEqual(self.company.invoice_counter, 0)

    def test_doc_types_and_companies_are_independent(self):
        other = create_company_with_setup(name="شركة ثانية", currency_code="EGP", country="EG")
        self.assertEqual(next_number(self.company, "invoice_counter", "INV"), "INV-00001")
        self.assertEqual(next_number(self.company, "journal_counter", "JE"), "JE-00001")
        self.assertEqual(next_number(other, "invoice_counter", "INV"), "INV-00001")
        self.assertEqual(next_number(self.company, "invoice_counter", "INV"), "INV-00002")

    def test_lazy_seed_from_legacy_company_counter(self):
        Company.objects.filter(pk=self.company.pk).update(invoice_counter=41)
        self.assertEqual(next_number(self.company, "invoice_counter", "INV"), "INV-00042")


class AdminResetPasswordTokenTests(TestCase):
    def test_admin_reset_password_deletes_user_tokens(self):
        company, branch, admin = make_company()
        target = User.objects.create_user(
            username="emp1", password="oldpass123", role=User.Role.SALES, company=company, branch=branch
        )
        token = Token.objects.create(user=target)
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(
            f"/api/core/users/{target.pk}/reset-password/",
            {"password": "newpass123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(Token.objects.filter(pk=token.pk).exists())
        self.assertFalse(Token.objects.filter(user=target).exists())
        target.refresh_from_db()
        self.assertTrue(target.check_password("newpass123"))
