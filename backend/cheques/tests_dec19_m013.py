"""M-013: الاستبدال المرتبط — الشيك المرتد/الملغى يُربط ببديله كمستند.

قبل الإصلاح: لا ربط بين الشيك المرتد والبديل الذي جاء محله — البديل يظهر
شيكًا مستقلًا والأصل يبقى مرتدًا بلا أثر لما حلّ محله.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, clear_cheque, create_cheque
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeReplacementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل شيكات", opening_balance=Decimal("5000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self, number="CH-1", amount="1000", due_in_days=30):
        issue = self.today - datetime.timedelta(days=max(0, -due_in_days) + 30)
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=issue,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _replacement(self, old, number="CH-2"):
        return self.client.post(
            "/api/cheques/cheques/",
            {
                "kind": Cheque.Kind.RECEIVED,
                "cheque_number": number,
                "bank_name": "بنك مصر",
                "amount": "1000",
                "issue_date": str(self.today),
                "due_date": str(self.today + datetime.timedelta(days=30)),
                "customer": self.customer.pk,
                "treasury_account": self.bank.pk,
                # بند ٢٢٧: الشيك الوارد يُعلن تصنيفه — هنا رصيد العميل.
                "allocate_to_balance": True,
                "replaces": old.pk,
            },
            format="json",
        )

    def test_replacement_links_both_ways(self):
        old = self._cheque()
        bounce_cheque(old, user=self.user, reason="رصيد غير كافٍ")
        resp = self._replacement(old)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["replaces"], old.pk)
        self.assertEqual(resp.data["replaces_number"], "CH-1")
        # الأصل يبقى مرتدًا (التاريخ لا يُعاد كتابته) ويظهر بديله عليه.
        detail = self.client.get(f"/api/cheques/cheques/{old.pk}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.data["status"], Cheque.Status.BOUNCED)
        self.assertEqual([row["cheque_number"] for row in detail.data["replaced_by"]], ["CH-2"])

    def test_second_replacement_refused(self):
        old = self._cheque()
        bounce_cheque(old, user=self.user, reason="رصيد غير كافٍ")
        self.assertEqual(self._replacement(old, number="CH-2").status_code, 201)
        again = self._replacement(old, number="CH-3")
        self.assertEqual(again.status_code, 400, again.content)

    def test_replacement_of_cleared_cheque_refused(self):
        old = self._cheque()
        clear_cheque(old, user=self.user, treasury_account=self.bank)
        resp = self._replacement(old)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Cheque.objects.filter(replaces=old).exists())

    def test_replacement_of_other_kind_refused(self):
        old = self._cheque()
        bounce_cheque(old, user=self.user, reason="رصيد غير كافٍ")
        from partners.services import create_supplier_with_opening

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        resp = self.client.post(
            "/api/cheques/cheques/",
            {
                "kind": Cheque.Kind.ISSUED,
                "cheque_number": "CH-9",
                "bank_name": "بنك مصر",
                "amount": "1000",
                "issue_date": str(self.today),
                "due_date": str(self.today + datetime.timedelta(days=30)),
                "supplier": supplier.pk,
                "replaces": old.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
