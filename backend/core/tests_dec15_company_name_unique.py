"""اسم الشركة فريد بلا حساسية للحالة/المسافات، ومحمي من التزامن."""

from __future__ import annotations

import threading

from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from core.models import Company
from core.services import create_company_with_setup, get_or_create_currency


class CompanyNameUniqueTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    def setUp(self):
        self.currency = get_or_create_currency("EGP")

    def test_same_name_after_trim_and_case_is_refused(self):
        create_company_with_setup(name="شركة النور")
        with self.assertRaisesMessage(ValueError, "يوجد شركة بالاسم"):
            create_company_with_setup(name="  شركة النور  ")
        # المسار المباشر يلتقطه قيد قاعدة البيانات.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Company.objects.create(name="شركة النور", currency=self.currency)

    def test_database_constraint_refuses_a_direct_duplicate(self):
        Company.objects.create(name="Alpha", currency=self.currency)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Company.objects.create(name=" alpha ", currency=self.currency)

    def test_concurrent_creation_of_the_same_name_allows_exactly_one(self):
        barrier = threading.Barrier(2)
        results = []

        def attempt(name):
            barrier.wait(timeout=10)
            try:
                with transaction.atomic():
                    company = Company.objects.create(name=name, currency=self.currency)
                results.append(("ok", company.pk))
            except (IntegrityError, ValueError) as exc:
                results.append(("refused", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=attempt, args=("شركة متزامنة",)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(len(results), 2, results)
        self.assertEqual([r[0] for r in results].count("ok"), 1, results)
        self.assertEqual(Company.objects.filter(name="شركة متزامنة").count(), 1)
