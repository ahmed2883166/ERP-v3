"""بنك واحد = حساب دليل واحد: الحساب الفرعي يظهر في الخزينة والمطابقة.

شكوى المالك: أنشأ بنكًا/حسابًا فرعيًا في دليل الحسابات فلم يجده في
«الخزينة والبنوك» ولا في مطابقة البنك. السبب أن البنك كان سجلًا
منفصلًا (TreasuryAccount) لا يُنشأ إلا من شاشة الخزينة، وقائمة حساب
الدليل فيها كانت تعرض الكودين 1000 و1010 حرفيًا فقط.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount


class LedgerBankLinkTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        # شركة حقيقية: حساب الصندوق والبنك لهما سجل خزينة منذ الإعداد.
        TreasuryAccount.objects.create(
            company=self.company,
            name="الخزينة الرئيسية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
        )

    def _create_sub_account(self, parent_code, code, name):
        parent = get_account(self.company, parent_code)
        response = self.client.post(
            "/api/accounting/accounts/",
            {
                "company": self.company.pk,
                "code": code,
                "name_ar": name,
                "kind": "asset",
                "parent": parent.pk,
            },
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(response.status_code, 201, response.content)
        return ChartOfAccount.objects.get(pk=response.json()["id"])

    def test_sub_account_under_bank_creates_bank_record(self):
        account = self._create_sub_account("1010", "1011", "بنك مصر — فرع المحلة")

        treasury = TreasuryAccount.objects.get(company=self.company, account=account)
        self.assertEqual(treasury.kind, TreasuryAccount.Kind.BANK)
        self.assertEqual(treasury.name, "بنك مصر — فرع المحلة")
        self.assertEqual(treasury.branch_id, self.branch.pk)

    def test_sub_account_under_cash_creates_cash_record(self):
        account = self._create_sub_account("1000", "1001", "خزينة الفرع")

        treasury = TreasuryAccount.objects.get(company=self.company, account=account)
        self.assertEqual(treasury.kind, TreasuryAccount.Kind.CASH)

    def test_sub_account_outside_treasury_trees_creates_nothing(self):
        account = self._create_sub_account("1100", "1101", "عميل فرعي")

        self.assertFalse(TreasuryAccount.objects.filter(account=account).exists())

    def test_treasury_filter_lists_sub_accounts(self):
        account = self._create_sub_account("1010", "1012", "بنك القاهرة")
        # صندوق النثريات 1020 ليس خزينة — لا يظهر في قائمة حساب الخزينة.
        ChartOfAccount.objects.create(company=self.company, code="1020", name_ar="صندوق النثريات", kind="asset")

        response = self.client.get("/api/accounting/accounts/", {"company": self.company.pk, "treasury": "1"})
        self.assertEqual(response.status_code, 200, response.content)
        codes = {row["code"] for row in response.json()}
        self.assertIn(account.code, codes)
        self.assertIn("1010", codes)
        self.assertNotIn("1020", codes)
        self.assertNotIn("1100", codes)

    def test_existing_orphan_account_can_be_adopted(self):
        # حساب أُنشئ مباشرة (قبل الربط التلقائي) بلا سجل خزينة.
        parent = get_account(self.company, "1010")
        orphan = ChartOfAccount.objects.create(
            company=self.company, code="1013", name_ar="بنك الإسكندرية", kind="asset", parent=parent
        )
        self.assertFalse(TreasuryAccount.objects.filter(account=orphan).exists())

        unlinked = self.client.get("/api/treasury/accounts/unlinked/", {"company": self.company.pk})
        self.assertEqual(unlinked.status_code, 200, unlinked.content)
        self.assertEqual([row["code"] for row in unlinked.json()], ["1013"])

        adopted = self.client.post(
            "/api/treasury/accounts/adopt/",
            {"company": self.company.pk, "account": orphan.pk},
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(adopted.status_code, 201, adopted.content)
        treasury = TreasuryAccount.objects.get(account=orphan)
        self.assertEqual(treasury.kind, TreasuryAccount.Kind.BANK)

        # الربط مرة ثانية لا ينشئ سجلًا ثانيًا لنفس الحساب.
        again = self.client.post(
            "/api/treasury/accounts/adopt/",
            {"company": self.company.pk, "account": orphan.pk},
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(again.status_code, 201, again.content)
        self.assertEqual(TreasuryAccount.objects.filter(account=orphan).count(), 1)

        listed = self.client.get("/api/treasury/accounts/", {"company": self.company.pk})
        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertIn("بنك الإسكندرية", [row["name"] for row in listed.json()])

    def test_adopt_all_links_every_unlinked_account(self):
        parent = get_account(self.company, "1010")
        for code, name in (("1014", "بنك A"), ("1015", "بنك B")):
            ChartOfAccount.objects.create(company=self.company, code=code, name_ar=name, kind="asset", parent=parent)

        response = self.client.post(
            "/api/treasury/accounts/adopt/",
            {"company": self.company.pk, "all": True},
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            set(
                TreasuryAccount.objects.filter(company=self.company, account__code__in=["1014", "1015"]).values_list(
                    "account__code", flat=True
                )
            ),
            {"1014", "1015"},
        )
        self.assertEqual(self.client.get("/api/treasury/accounts/unlinked/", {"company": self.company.pk}).json(), [])

    def test_bank_record_reports_its_ledger_account(self):
        account = self._create_sub_account("1010", "1016", "بنك QNB")

        response = self.client.get("/api/treasury/accounts/", {"company": self.company.pk})
        self.assertEqual(response.status_code, 200, response.content)
        row = next(row for row in response.json() if row["name"] == "بنك QNB")
        self.assertEqual(row["account_code"], "1016")
        self.assertEqual(row["account_name"], account.name_ar)
