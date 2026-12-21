"""بنود ١٦/١٢ الجزئية — الخزينة: (٣) إعادة تقييم العملات و(٩) الرصيد كما في تاريخ.

٩: إعادة التقييم تعدّل current_balance مباشرة بلا حركة خزينة، فقراءة
«المتاح حتى يوم» كانت تُظهر فروق تقييم لاحقة في كشف تاريخ سابق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    available_balance_as_of,
    post_treasury_opening,
    post_treasury_transaction,
    reverse_treasury_transaction,
    create_treasury_fx,
    post_treasury_fx,
    post_unrealized_fx,
)

JAN_10 = datetime.date(2026, 1, 10)
JAN_20 = datetime.date(2026, 1, 20)
JAN_31 = datetime.date(2026, 1, 31)
FEB_15 = datetime.date(2026, 2, 15)


class BalanceAsOfAfterRevaluationTests(TestCase):
    """٩: فرق إعادة التقييم المؤرخ بعد اليوم لا يظهر في رصيد يوم سابق."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc="100",
            exchange_rate="50",
            transaction_date=JAN_10,
            description="تحصيل",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        post_treasury_fx(doc, created_by=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JAN_20, rate=Decimal("55"))

    def test_prior_date_keeps_the_pre_revaluation_balance(self):
        # قبل التقييم: 100$ بسعر 50 = 5,000.
        self.assertEqual(available_balance_as_of(self.account, JAN_20), Decimal("5000.00"))
        post_unrealized_fx(self.company, JAN_31, user=self.user)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("5500.00"))
        # كشف 20 يناير كما كان قبل فرق التقييم المؤرخ 31 يناير.
        self.assertEqual(available_balance_as_of(self.account, JAN_20), Decimal("5000.00"))
        # ومن يوم التقييم نفسه يظهر الفرق.
        self.assertEqual(available_balance_as_of(self.account, JAN_31), Decimal("5500.00"))
        self.assertEqual(available_balance_as_of(self.account, FEB_15), Decimal("5500.00"))


class DocumentReversalGuardCoverageTests(TestCase):
    """٥: كل مستند يملك حركة خزينة وله مسار إلغاء من شاشته محمي من عكس الخزينة.

    الحارس الآلي يقرأ أسماء الحقول (reversal*) فيفوته مستند مساره
    cancel_*/reverse_* في الخدمة. عكس حركته من الخزينة يرد النقد ويترك
    المستند قائمًا بمستحق، ومسار المستند يرفض بعدها لأن الحركة معكوسة.
    """

    def test_declared_documents_resolve_to_real_transaction_relations(self):
        from django.apps import apps

        from .models import TreasuryTransaction
        from .services import _DOCUMENTS_WITH_OWN_CANCEL_PATH, _document_has_own_reversal_path

        related = {rel.related_model for rel in TreasuryTransaction._meta.related_objects}
        for label in _DOCUMENTS_WITH_OWN_CANCEL_PATH:
            model = apps.get_model(label)
            self.assertIn(model, related, f"{label} ليست علاقة فعلية بحركة خزينة")
            self.assertTrue(_document_has_own_reversal_path(model), f"{label} غير محمي بالحارس")

    def test_owner_advance_cannot_be_reversed_from_the_treasury_screen(self):
        """دفعة مقدمة لصاحب عربية: عكسها من الخزينة كان يترك الدفعة مفتوحة."""
        from logistics.services import issue_owner_advance
        from partners.models import Supplier

        company, _branch, admin = make_company()
        branch = company.branches.filter(is_main=True).first()
        today = datetime.date.today()
        cash = TreasuryAccount.objects.create(
            company=company,
            name="خزينة اختبار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
            branch=branch,
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=company,
            treasury_account=cash,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=today,
            description="تمويل",
            created_by=admin,
        )
        owner = Supplier.objects.create(company=company, name="صاحب عربية")
        advance = issue_owner_advance(
            company=company,
            branch=branch,
            owner=owner,
            amount="1500",
            advance_date=today,
            treasury_account=cash,
            actor=admin,
        )
        cash.refresh_from_db()
        self.assertEqual(cash.current_balance, Decimal("8500.00"))

        with self.assertRaisesMessage(ValueError, "شاشة الدفعات المقدمة"):
            reverse_treasury_transaction(advance.treasury_transaction, created_by=admin)

        advance.refresh_from_db()
        cash.refresh_from_db()
        self.assertEqual(advance.status, "OPEN")
        self.assertEqual(cash.current_balance, Decimal("8500.00"))
        self.assertEqual(advance.treasury_transaction.journal_entry.status, "POSTED")


class ForeignAccountUnpricedBaseTests(TestCase):
    """٣ (قرار ١٧/١٢): الكتلة غير القابلة للتقييم تظهر سطرًا وتحذيرًا، والحركة اليدوية على خزينة أجنبية مرفوضة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 1, 1), rate=Decimal("50")
        )
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            opening_balance=Decimal("5000"),
            # بند ٤٩: خزينة أجنبية برصيد افتتاحي تحتاج مبلغًا أجنبيًا وسعرًا
            # (100$ × 50 = 5,000) — نفس أثر الإعداد السابق بلا تغيير في التست.
            opening_amount_fc=Decimal("100"),
            opening_rate=Decimal("50"),
            current_balance=Decimal("0"),
        )
        post_treasury_opening(self.account, user=self.user, entry_date=datetime.date(2026, 1, 5))

    def test_manual_base_currency_movement_on_foreign_account_is_refused(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": self.account.pk,
                "kind": "RECEIPT",
                "amount": "1000",
                "transaction_date": str(datetime.date(2026, 1, 20)),
                "description": "قبض بالأساسي",
                # 6000 لا 1100: الأخير حساب رقابي لدفتر العملاء وله حارسه
                # الخاص، وكان يسبق حارس العملة فيخفي ما يقيسه التست.
                "counterpart_account": get_account(self.company, "6000").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بعملة أجنبية", str(resp.content, "utf-8"))

    def test_manual_movement_on_base_currency_account_still_works(self):
        from rest_framework.test import APIClient

        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": cash.pk,
                "kind": "RECEIPT",
                "amount": "1000",
                "transaction_date": str(datetime.date(2026, 1, 20)),
                "description": "قبض",
                # 6000 حساب غير رقابي — 1100 مرفوض كطرف حركة خزينة يدوية.
                "counterpart_account": get_account(self.company, "6000").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class ForeignTransferRequiresFxTests(TestCase):
    """قرار ١٧/١٢: تحويل أحد طرفيه بعملة أجنبية يحمل المبلغ الأجنبي وسعر الصرف."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.usd_a = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار أ",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            current_balance=Decimal("0"),
        )
        self.usd_b = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار ب",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.usd_a,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=datetime.date(2026, 1, 10),
            description="تمويل",
            created_by=self.user,
        )

    def _post(self, **overrides):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        payload = {
            "from_account": self.usd_a.pk,
            "to_account": self.usd_b.pk,
            "amount": "5000",
            "transfer_date": "2026-01-20",
            "description": "تحويل دولار",
        }
        payload.update(overrides)
        return client.post("/api/treasury/transfers/", payload, format="json")

    def test_foreign_transfer_without_fx_amount_is_refused(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المبلغ الأجنبي", str(resp.content, "utf-8"))

    def test_foreign_transfer_with_mismatched_rate_is_refused(self):
        resp = self._post(amount_fc="100", exchange_rate="49")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا يساوي", str(resp.content, "utf-8"))

    def test_foreign_transfer_with_fx_amount_posts(self):
        resp = self._post(amount_fc="100", exchange_rate="50")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["amount_fc"]), Decimal("100"))
        self.assertEqual(Decimal(resp.data["exchange_rate"]), Decimal("50"))
        self.usd_b.refresh_from_db()
        self.assertEqual(self.usd_b.current_balance, Decimal("5000.00"))

    def test_base_transfer_still_works_and_refuses_fx_fields(self):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك محلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=cash,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=datetime.date(2026, 1, 10),
            description="تمويل",
            created_by=self.user,
        )
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        ok = client.post(
            "/api/treasury/transfers/",
            {
                "from_account": cash.pk,
                "to_account": bank.pk,
                "amount": "300",
                "transfer_date": "2026-01-20",
            },
            format="json",
        )
        self.assertEqual(ok.status_code, 201, ok.content)
        bad = client.post(
            "/api/treasury/transfers/",
            {
                "from_account": cash.pk,
                "to_account": bank.pk,
                "amount": "300",
                "amount_fc": "10",
                "exchange_rate": "30",
                "transfer_date": "2026-01-21",
            },
            format="json",
        )
        self.assertEqual(bad.status_code, 400, bad.content)
