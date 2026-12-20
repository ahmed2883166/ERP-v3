"""الشيكات: الحمولة تُفحص كمسلسل قبل الخدمة.

كان الـView يقرأ `request.data` مباشرة في التسجيل والتحصيل والتعديل
والإيداع: مبلغ نصي أو سالب يصل إلى الخدمة، ونوع الشيك نص حر، والعميل
والمورّد وحساب البنك بلا تضييق على شركة الطلب، والتعديل الجزئي يسقط
الحقول غير المسموحة بصمت.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from cheques.models import Cheque
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


class ChequePayloadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة شيكات")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="cheques_admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.customer = Customer.objects.create(company=cls.company, name="عميل شيكات")
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورّد شيكات")
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.today = datetime.date.today()
        # بند ٣٢: كل شيك وارد مؤجل يُرَحّل «أوراق قبض» عند الاستلام، فربط
        # الحساب شرط لقيام الشيك أصلًا (الحارس يرفض بلا ربط).
        from accounting.services import accounting_settings

        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _payload(self, **overrides):
        body = {
            "kind": "RECEIVED",
            "cheque_number": "CH-1001",
            "bank_name": "بنك مصر",
            "amount": "1500",
            "issue_date": str(self.today),
            "due_date": str(self.today + datetime.timedelta(days=30)),
            "customer": self.customer.pk,
            "supplier": None,
            "treasury_account": self.bank.pk,
            "related_invoice_number": "",
            "notes": "",
            # بند ٢٢٧: الشيك الوارد يُعلن تصنيفه — هنا رصيد العميل.
            "allocate_to_balance": True,
        }
        body.update(overrides)
        return body

    def _create(self, **overrides):
        return self.client.post("/api/cheques/cheques/", self._payload(**overrides), format="json")

    def test_valid_cheque_is_created(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        cheque = Cheque.objects.get(pk=resp.data["id"])
        self.assertEqual(cheque.amount, Decimal("1500"))

    def test_unknown_field_is_refused(self):
        resp = self._create(bogus="x")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_invalid_kind_is_refused(self):
        resp = self._create(kind="OTHER")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("kind", resp.data)

    def test_non_positive_amount_is_refused(self):
        for amount in ("0", "-5", "كثير"):
            with self.subTest(amount=amount):
                resp = self._create(amount=amount)
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn("amount", resp.data)

    def test_due_date_before_issue_date_is_refused(self):
        resp = self._create(due_date=str(self.today - datetime.timedelta(days=1)))
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("due_date", resp.data)

    def test_received_cheque_without_customer_is_refused(self):
        resp = self._create(customer=None)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("customer", resp.data)

    def test_cash_account_is_refused_as_bank_account(self):
        resp = self._create(treasury_account=self.cash.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("treasury_account", resp.data)

    def test_clear_rejects_unknown_field(self):
        cheque_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/cheques/cheques/{cheque_id}/clear/",
            {"treasury_account": self.bank.pk, "bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_clear_rejects_malformed_allocation(self):
        cheque_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/cheques/cheques/{cheque_id}/clear/",
            {"treasury_account": self.bank.pk, "allocations": [{"invoice": "x", "amount": "0"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("allocations", resp.data)

    def test_partial_update_rejects_unknown_field(self):
        cheque_id = self._create().data["id"]
        # `amount` كان مثالًا على «حقل غير قابل للتعديل» — وبقى **مسموحًا**
        # بقرار TRE-11 (تعديل قبل التحصيل مع سطر تدقيق، مغطّى في
        # tests_dec20_tre11). الحقن هنا بحقل غير موجود فعلًا، فيبقى التست
        # على معناه: الحقل المجهول يُرفض.
        resp = self.client.patch(
            f"/api/cheques/cheques/{cheque_id}/",
            {"bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)
