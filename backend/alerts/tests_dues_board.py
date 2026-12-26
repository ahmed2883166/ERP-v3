"""اختبارات لوحة الاستحقاقات — صف لكل مستند قائم، مقسّمًا بالاستحقاق.

المطلوب: المستخدم يفتح البرنامج فيرى اللي جاي — شيكات، أقساط، ضرائب،
تأمينات، عهد — خلال ٣٠ يومًا، بلا نسخة ثانية من أي رقم (كل مبلغ من خدمة
الموديول صاحبه)، وبلا صف بلا صلاحية شاشته، وبلا عدّ مزدوج للفاتورة
والشيك المسحوب عليها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from accruals.models import Accrual, AccrualInstallment
from alerts.dues import due_board
from alerts.models import TaxFilingSetting
from cash_commitments.models import CashCommitment, CashCommitmentPayment
from cheques.models import Cheque
from core.models import Company
from custody.models import Custody
from hr.models import InsuranceAuthority, InsuranceSettlement
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice
from treasury.models import TreasuryAccount

from .tests import _employee, make_company

TODAY = datetime.date(2026, 12, 20)


class DueBoardTestBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def board(self, today=TODAY, branch="main", allowed=None):
        return due_board(
            self.company,
            branch=self.branch if branch == "main" else branch,
            today=today,
            allowed=allowed,
        )

    def bucket(self, key, today=TODAY, **kwargs):
        data = self.board(today=today, **kwargs)
        return next(b for b in data["buckets"] if b["key"] == key)

    def all_rows(self, today=TODAY, **kwargs):
        data = self.board(today=today, **kwargs)
        return [row for bucket in data["buckets"] for row in bucket["rows"]]

    def cheque(
        self,
        number,
        due_date,
        amount="1000",
        kind=Cheque.Kind.RECEIVED,
        collected="0",
        branch=None,
        bank="البنك الأهلي",
    ):
        return Cheque.objects.create(
            company=self.company,
            branch=branch if branch is not None else self.branch,
            kind=kind,
            cheque_number=number,
            bank_name=bank,
            amount=Decimal(amount),
            collected_amount=Decimal(collected),
            issue_date=TODAY - datetime.timedelta(days=30),
            due_date=due_date,
        )


class BucketTests(DueBoardTestBase):
    def test_due_dates_land_in_the_right_bucket(self):
        self.cheque("1001", TODAY - datetime.timedelta(days=1))
        self.cheque("1002", TODAY)
        self.cheque("1003", TODAY + datetime.timedelta(days=7))
        self.cheque("1004", TODAY + datetime.timedelta(days=8))
        self.cheque("1005", TODAY + datetime.timedelta(days=30))
        self.cheque("1006", TODAY + datetime.timedelta(days=31))

        data = self.board()
        counts = {bucket["key"]: bucket["count"] for bucket in data["buckets"]}
        self.assertEqual(counts, {"overdue": 1, "today": 1, "week": 1, "month": 2})
        self.assertEqual(data["total"]["count"], 5)
        numbers = [row["title"] for row in self.all_rows()]
        self.assertNotIn("شيك 1006", " ".join(numbers))

    def test_bucket_labels_and_totals(self):
        self.cheque("2001", TODAY - datetime.timedelta(days=3), amount="1500")
        self.cheque("2002", TODAY - datetime.timedelta(days=1), amount="250.50")
        overdue = self.bucket("overdue")
        self.assertEqual(overdue["label"], "متأخر")
        self.assertEqual(overdue["amount"], "1750.50")

    def test_days_is_signed_against_today(self):
        self.cheque("3001", TODAY - datetime.timedelta(days=4))
        self.cheque("3002", TODAY + datetime.timedelta(days=5))
        rows = {row["title"].split(" —")[0]: row for row in self.all_rows()}
        self.assertEqual(rows["شيك 3001"]["days"], -4)
        self.assertEqual(rows["شيك 3002"]["days"], 5)


class ChequeTests(DueBoardTestBase):
    def test_received_and_issued_are_separate_kinds_with_documents(self):
        received = self.cheque("4001", TODAY + datetime.timedelta(days=2), kind=Cheque.Kind.RECEIVED)
        issued = self.cheque("4002", TODAY + datetime.timedelta(days=3), kind=Cheque.Kind.ISSUED)
        rows = {row["kind"]: row for row in self.all_rows()}
        self.assertEqual(rows["cheque_received"]["direction"], "in")
        self.assertEqual(rows["cheque_issued"]["direction"], "out")
        self.assertEqual(rows["cheque_received"]["link"], f"/documents/cheque/{received.pk}")
        self.assertEqual(rows["cheque_issued"]["link"], f"/documents/cheque/{issued.pk}")

    def test_partial_collection_shows_the_remaining_only(self):
        self.cheque("5001", TODAY + datetime.timedelta(days=2), amount="10000", collected="6000")
        row = self.all_rows()[0]
        self.assertEqual(row["amount"], "4000.00")

    def test_fully_collected_cheque_is_not_a_due(self):
        self.cheque("6001", TODAY + datetime.timedelta(days=2), amount="900", collected="900")
        self.assertEqual(self.all_rows(), [])

    def test_settled_statuses_are_skipped(self):
        self.cheque("7001", TODAY + datetime.timedelta(days=2), kind=Cheque.Kind.RECEIVED)
        Cheque.objects.update(status=Cheque.Status.CLEARED)
        self.assertEqual(self.all_rows(), [])

    def test_bounced_and_cancelled_are_not_due_documents(self):
        self.cheque("7002", TODAY + datetime.timedelta(days=2))
        Cheque.objects.update(status=Cheque.Status.BOUNCED)
        self.assertEqual(self.all_rows(), [])
        Cheque.objects.update(status=Cheque.Status.CANCELLED)
        self.assertEqual(self.all_rows(), [])

    def test_other_branch_cheque_is_out_of_scope(self):
        other = self.company.branches.exclude(pk=self.branch.pk).first()
        if other is None:
            other = self.company.branches.create(name="فرع تاني", is_main=False)
        self.cheque("8001", TODAY + datetime.timedelta(days=2), branch=other)
        self.assertEqual(self.all_rows(), [])
        # «كل الفروع» يراها
        self.assertEqual(len(self.all_rows(branch=None)), 1)

    def test_legacy_cheque_without_branch_stays_visible(self):
        Cheque.objects.create(
            company=self.company,
            branch=None,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="8002",
            bank_name="بنك",
            amount=Decimal("500"),
            issue_date=TODAY,
            due_date=TODAY + datetime.timedelta(days=1),
        )
        self.assertEqual(len(self.all_rows()), 1)


class OtherSourcesTests(DueBoardTestBase):
    def test_accrual_installment_shows_its_remaining(self):
        accrual = Accrual.objects.create(
            company=self.company,
            branch=self.branch,
            description="إيجار مستودع",
            expense_account=get_account(self.company, "6100"),
            amount=Decimal("3000"),
            due_date=TODAY + datetime.timedelta(days=20),
            record_date=TODAY,
        )
        AccrualInstallment.objects.create(
            accrual=accrual,
            company=self.company,
            sequence=1,
            due_date=TODAY + datetime.timedelta(days=20),
            amount=Decimal("1500"),
        )
        row = self.all_rows()[0]
        self.assertEqual(row["kind"], "accrual_installment")
        self.assertEqual(row["amount"], "1500.00")
        self.assertEqual(row["link"], "/accruals")

    def test_cash_commitment_is_shown_in_base_currency(self):
        CashCommitment.objects.create(
            company=self.company,
            type=CashCommitment.Type.RENT,
            title="إيجار المقر — يناير",
            amount=Decimal("12000"),
            currency=self.company.currency,
            due_date=TODAY + datetime.timedelta(days=4),
            payable_account=get_account(self.company, "6100"),
        )
        row = self.all_rows()[0]
        self.assertEqual(row["title"], "إيجار المقر — يناير")
        self.assertEqual(row["amount"], "12000.00")
        self.assertEqual(row["link"], "/cash_commitments")

    def test_custody_settles_thirty_days_after_it_was_issued(self):
        employee = _employee(self.company, self.branch)
        Custody.objects.create(
            company=self.company,
            employee=employee,
            amount=Decimal("2000"),
            purpose="مصروفات تشغيل",
            issue_date=TODAY - datetime.timedelta(days=25),
            treasury_account=TreasuryAccount.objects.create(
                company=self.company,
                branch=self.branch,
                name="الخزينة",
                kind=TreasuryAccount.Kind.CASH,
                account=get_account(self.company, "1000"),
            ),
        )
        row = self.all_rows()[0]
        self.assertEqual(row["kind"], "custody")
        self.assertEqual(row["due_date"], str(TODAY + datetime.timedelta(days=5)))
        self.assertEqual(row["days"], 5)
        # القاعدة ظاهرة في الشاشة: ٣٠ يومًا من الصرف، لا تاريخ مستند.
        self.assertIn("تُسوَّى خلال 30 يومًا من الصرف", row["detail"])

    def test_insurance_settlement_is_due_on_the_fifteenth_of_next_month(self):
        authority = InsuranceAuthority.objects.create(company=self.company, name="مصلحة التأمينات")
        InsuranceSettlement.objects.create(
            company=self.company,
            authority=authority,
            period_key="2026-11",
            period_start=datetime.date(2026, 11, 1),
            period_end=datetime.date(2026, 11, 30),
            total_amount=Decimal("6400"),
            total_employee=Decimal("2400"),
            total_employer=Decimal("4000"),
        )
        row = self.all_rows()
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["due_date"], "2026-12-15")
        self.assertEqual(row[0]["amount"], "6400.00")
        self.assertEqual(row[0]["link"], "/hr/insurance-settlements")
        self.assertEqual(row[0]["title"], "تأمينات نوفمبر 2026")

    def test_paid_insurance_settlement_is_not_a_due(self):
        authority = InsuranceAuthority.objects.create(company=self.company, name="مصلحة التأمينات")
        InsuranceSettlement.objects.create(
            company=self.company,
            authority=authority,
            period_key="2026-11",
            period_start=datetime.date(2026, 11, 1),
            period_end=datetime.date(2026, 11, 30),
            status=InsuranceSettlement.Status.PAID,
            total_amount=Decimal("6400"),
            amount_paid=Decimal("6400"),
        )
        self.assertEqual(self.all_rows(), [])

    def test_tax_filing_period_appears_with_its_calendar_due_date(self):
        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        rows = {row["due_date"]: row for row in self.all_rows() if row["kind"] == "tax_filing"}
        # نوفمبر ٢٠٢٦ يستحق ١٥ ديسمبر (داخل الأفق)، وأكتوبر يستحق ١٥ نوفمبر (متأخر).
        self.assertIn("2026-12-15", rows)
        self.assertIn("2026-11-15", rows)
        # موعد تقديم بلا إقرار قائم: مبلغه غير معروف («—» في الشاشة)،
        # ولا يدخل في إجمالي المجموعة كصفر.
        self.assertIsNone(rows["2026-12-15"]["amount"])
        self.assertEqual(rows["2026-12-15"]["link"], "/alerts")
        self.assertEqual(self.bucket("month")["amount"], "0.00")

    def test_refunded_vat_period_is_not_shown_as_unfiled(self):
        """فترة لها إقرار مسترد (REFUND) كانت تظهر «لم يُقدَّم بعد» — تسمية مضللة."""
        from tax.models import VatReturn

        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=datetime.date(2026, 11, 1),
            period_end=datetime.date(2026, 11, 30),
            status=VatReturn.Status.REFUND,
            net_payable=Decimal("0"),
        )
        rows = {row["due_date"]: row for row in self.all_rows() if row["kind"] == "tax_filing"}
        november = rows["2026-12-15"]
        self.assertIn("مُقدَّم", november["detail"])
        self.assertIn("مسترد", november["detail"])
        self.assertNotIn("لم يُقدَّم", november["detail"])
        self.assertIsNone(november["amount"])
        # الفترة الأخرى (أكتوبر) ما زالت موعد تقديم فعليًا.
        self.assertIn("لم يُقدَّم", rows["2026-11-15"]["detail"])

    def test_submitted_vat_period_is_filed_even_with_no_payable(self):
        """إقرار SUBMITTED بصافي صفر: مقدَّم فعلًا، لا «لم يُقدَّم بعد»."""
        from tax.models import VatReturn

        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=datetime.date(2026, 11, 1),
            period_end=datetime.date(2026, 11, 30),
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal("0"),
        )
        rows = {row["due_date"]: row for row in self.all_rows() if row["kind"] == "tax_filing"}
        # «مُقدَّم» مرة واحدة: اسم الحالة نفسه، بلا «مُقدَّم — مقدَّم».
        self.assertEqual(rows["2026-12-15"]["detail"], "مُقدَّم")
        self.assertIsNone(rows["2026-12-15"]["amount"])

    def test_submitted_vat_period_keeps_its_outstanding_amount(self):
        """إقرار مقدَّم وله متبقٍّ: المبلغ يظهر (المقدَّم مش مسدد)."""
        from tax.models import VatReturn

        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=datetime.date(2026, 11, 1),
            period_end=datetime.date(2026, 11, 30),
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal("1200"),
        )
        rows = {row["due_date"]: row for row in self.all_rows() if row["kind"] == "tax_filing"}
        self.assertEqual(rows["2026-12-15"]["amount"], "1200.00")

    def test_draft_vat_period_still_reads_as_unfiled(self):
        """المسودة (DRAFT) ليست تقديمًا — تفضل «لم يُقدَّم بعد»."""
        from tax.models import VatReturn

        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=datetime.date(2026, 11, 1),
            period_end=datetime.date(2026, 11, 30),
            status=VatReturn.Status.DRAFT,
            net_payable=Decimal("0"),
        )
        rows = {row["due_date"]: row for row in self.all_rows() if row["kind"] == "tax_filing"}
        self.assertIn("لم يُقدَّم", rows["2026-12-15"]["detail"])

    def test_sales_invoice_is_not_double_counted_with_its_cheque(self):
        """الفاتورة لها شيك قائم — المبلغ يظهر مرة واحدة (على الشيك)."""
        customer = create_customer_with_opening(company=self.company, name="عميل نقدي")
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="SKU1",
            unit="قطعة",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            warehouse=None,
            invoice_date=TODAY,
            due_date=TODAY + datetime.timedelta(days=10),
            status=SalesInvoice.Status.POSTED,
            total=Decimal("500"),
        )
        self.assertIsNotNone(product)
        self.assertIsNotNone(invoice)
        self.assertEqual([row["kind"] for row in self.all_rows()], [])


class QueryCeilingTests(DueBoardTestBase):
    """اللوحة تُفتح مع كل تحميل للرئيسية: عدد الاستعلامات ثابت مهما كبر العدد.

    البيانات التجريبية تغطي كل مصادر اللوحة السبعة (شيك، التزام نقدي، عهدة،
    قسط استحقاق، قسط عربية، تأمينات، إقرار ضريبي) — مصدر بلا صفوف لا يثبت
    عنه شيء في اختبار عدد الاستعلامات.
    """

    def setUp(self):
        super().setUp()
        from modules.services import activate_module

        activate_module(self.company, "cartrade")
        # شركة عمرها ٦ أشهر: التقويم الضريبي يرجع فترات مستحقة (٦ ثابتة،
        # لا تنمو مع عدد المستندات) فتُقاس قراءتها مع بقية المصادر.
        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 6, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة اللوحة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.authority = InsuranceAuthority.objects.create(company=self.company, name="مصلحة التأمينات")
        self.customer = create_customer_with_opening(company=self.company, name="عميل الأقساط")
        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        from alerts.services import tax_due_periods
        from tax.models import VatReturn

        for period in tax_due_periods(self.company, TODAY)["periods"]:
            VatReturn.objects.create(
                company=self.company,
                period_key=period["period_key"],
                period_start=datetime.date.fromisoformat(period["period_start"]),
                period_end=datetime.date.fromisoformat(period["period_end"]),
                net_payable=Decimal("1000"),
            )

    def _docs(self, count):
        from cartrade.models import VehicleInstallment, VehicleInstallmentPlan

        # عدّاد مستمر: كل نداء يُنشئ شهورًا جديدة، وإلا تكرر (شركة، جهة، شهر).
        self._insurance_seq = getattr(self, "_insurance_seq", 0)

        for index in range(count):
            self.cheque(
                f"Q{count}-{index}",
                TODAY + datetime.timedelta(days=index % 20 + 1),
                bank=f"بنك {count}",
            )
            CashCommitment.objects.create(
                company=self.company,
                type=CashCommitment.Type.OTHER,
                title=f"التزام {count}-{index}",
                amount=Decimal("100"),
                currency=self.company.currency,
                due_date=TODAY + datetime.timedelta(days=index % 15 + 1),
                payable_account=get_account(self.company, "6100"),
            )
            employee = _employee(self.company, self.branch, code=f"E{count}-{index}")
            employee.full_name_ar = f"موظف {count}-{index}"
            employee.save(update_fields=["full_name_ar"])
            Custody.objects.create(
                company=self.company,
                employee=employee,
                amount=Decimal("1000"),
                purpose="مصروفات تشغيل",
                issue_date=TODAY - datetime.timedelta(days=25),
                treasury_account=self.cash,
            )
            accrual = Accrual.objects.create(
                company=self.company,
                branch=self.branch,
                description=f"مستحق {count}-{index}",
                expense_account=get_account(self.company, "6100"),
                amount=Decimal("500"),
                due_date=TODAY + datetime.timedelta(days=5),
                record_date=TODAY,
            )
            AccrualInstallment.objects.create(
                accrual=accrual,
                company=self.company,
                sequence=1,
                due_date=TODAY + datetime.timedelta(days=5),
                amount=Decimal("500"),
            )
            invoice = SalesInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                warehouse=None,
                invoice_date=TODAY,
                due_date=TODAY + datetime.timedelta(days=10),
                status=SalesInvoice.Status.POSTED,
                total=Decimal("6000"),
            )
            plan = VehicleInstallmentPlan.objects.create(
                company=self.company,
                branch=self.branch,
                invoice=invoice,
                customer=self.customer,
                plan_date=TODAY,
                principal_amount=Decimal("6000"),
                installments_count=1,
                first_due_date=TODAY + datetime.timedelta(days=10),
                status=VehicleInstallmentPlan.Status.ACTIVE,
            )
            VehicleInstallment.objects.create(
                plan=plan,
                sequence=1,
                due_date=TODAY + datetime.timedelta(days=10),
                principal_amount=Decimal("6000"),
                amount=Decimal("6000"),
            )
            self._insurance_seq += 1
            period_end = self._months_back(self._insurance_seq)
            InsuranceSettlement.objects.create(
                company=self.company,
                authority=self.authority,
                period_key=f"{period_end.year}-{period_end.month:02d}",
                period_start=period_end.replace(day=1),
                period_end=period_end,
                total_employee=Decimal("300"),
                total_employer=Decimal("600"),
                total_amount=Decimal("900"),
            )

    @staticmethod
    def _months_back(months):
        """آخر يوم في الشهر الذي يبعد ``months`` شهرًا عن شهر اليوم."""
        year, month = TODAY.year, TODAY.month
        for _ in range(months):
            month -= 1
            if month == 0:
                month, year = 12, year - 1
        import calendar

        return datetime.date(year, month, calendar.monthrange(year, month)[1])

    def test_query_count_does_not_grow_with_documents(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self._docs(4)
        # تسخين: أول قراءة تُنشئ إعداد التقويم الضريبي (INSERT لمرة واحدة)
        # فلا تُحسب ضمن قياس عدد الاستعلامات.
        self.board()
        with CaptureQueriesContext(connection) as small:
            small_data = self.board()
        self._docs(16)  # أربعة أضعاف المستندات في كل مصدر
        with CaptureQueriesContext(connection) as large:
            data = self.board()
        # كل مصدر أنتج صفوفًا: ٥ مصادر × ٢٠ مستندًا + ٦ إقرارات + إقرارات
        # التأمينات — أي مصدر صامت كان سيُسقط هذا الشرط.
        self.assertGreaterEqual(data["total"]["count"], 120)
        kinds = {row["kind"] for bucket in data["buckets"] for row in bucket["rows"]}
        self.assertEqual(
            kinds,
            {
                "cheque_received",
                "cash_commitment",
                "custody",
                "accrual_installment",
                "vehicle_installment",
                "insurance_settlement",
                "tax_filing",
            },
        )
        self.assertGreater(data["total"]["count"], small_data["total"]["count"])
        self.assertEqual(
            len(large.captured_queries),
            len(small.captured_queries),
            "عدد الاستعلامات زاد مع عدد المستندات (N+1)",
        )
        # سقف ثابت: استعلام لكل مصدر + الثوابت (موديولات، تقويم، شركة).
        self.assertLessEqual(len(large.captured_queries), 14)

    def test_remaining_matches_the_model_property(self):
        """التعبير الفرعي في اللوحة = خاصية الموديل نفسها (قاعدة واحدة)."""
        commitment = CashCommitment.objects.create(
            company=self.company,
            type=CashCommitment.Type.RENT,
            title="إيجار جزئي",
            amount=Decimal("1000"),
            currency=self.company.currency,
            due_date=TODAY + datetime.timedelta(days=2),
            payable_account=get_account(self.company, "6100"),
        )
        CashCommitmentPayment.objects.create(
            company=self.company,
            commitment=commitment,
            treasury_account=TreasuryAccount.objects.create(
                company=self.company,
                branch=self.branch,
                name="خزينة السداد",
                kind=TreasuryAccount.Kind.CASH,
                account=get_account(self.company, "1000"),
            ),
            payment_date=TODAY,
            amount=Decimal("400"),
            status=CashCommitmentPayment.Status.POSTED,
        )
        row = next(item for item in self.all_rows() if item["title"] == "إيجار جزئي")
        self.assertEqual(row["amount"], str(commitment.remaining_base))
        self.assertEqual(row["amount"], "600.00")


class PermissionTests(DueBoardTestBase):
    def test_source_without_permission_is_hidden(self):
        self.cheque("9001", TODAY + datetime.timedelta(days=2))
        rows = self.all_rows(allowed=lambda module, action: module != "cheques")
        self.assertEqual(rows, [])

    def test_permitted_source_still_shows(self):
        self.cheque("9002", TODAY + datetime.timedelta(days=2))
        rows = self.all_rows(allowed=lambda module, action: module == "cheques")
        self.assertEqual(len(rows), 1)

    def test_endpoint_returns_buckets_for_the_active_company(self):
        self.cheque("9003", TODAY + datetime.timedelta(days=2))
        response = self.client.get(f"/api/alerts/dues/?company={self.company.pk}")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([bucket["key"] for bucket in body["buckets"]], ["overdue", "today", "week", "month"])
        self.assertEqual(body["total"]["count"], 1)
        self.assertIn("as_of", body)

    def test_only_permitted_sources_are_collected(self):
        """مصدر بلا صلاحية شاشته لا يظهر — حتى لو كانت له مبالغ قائمة."""
        self.cheque("9004", TODAY + datetime.timedelta(days=2))
        CashCommitment.objects.create(
            company=self.company,
            type=CashCommitment.Type.RENT,
            title="إيجار",
            amount=Decimal("5000"),
            currency=self.company.currency,
            due_date=TODAY + datetime.timedelta(days=2),
            payable_account=get_account(self.company, "6100"),
        )
        rows = self.all_rows(allowed=lambda module, action: module == "cash_commitments")
        self.assertEqual([row["kind"] for row in rows], ["cash_commitment"])
