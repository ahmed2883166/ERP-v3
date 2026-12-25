"""طرف السطر في القيد: عميل أو مورّد يُسجَّل على السطر نفسه.

الطرف وصف للسطر لا حساب: لا يغيّر مبلغًا ولا توازنًا ولا رصيدًا. وما
يُختبر هنا: الحفظ والقراءة، وسطر بلا طرف يعمل كما كان، وطرف واحد لكل
سطر ومن شركة القيد، والعكس ينقل الطرف، وتوريث الطرف من المستند الأصلي،
وورقة القيد المطبوعة تعرضه حين يوجد فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import post_journal, reverse_journal
from accounting.tests import get_account, make_company
from cheques.models import Cheque
from partners.models import Customer, Supplier
from printing.documents import build_journal_entry
from purchasing.models import PurchaseReturn
from retail.models import CustomerAdvance, SalesReturn
from treasury.models import TreasuryAccount


class JournalLinePartnerTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.customer = Customer.objects.create(company=self.company, name="عميل السطر")
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد السطر")

    def _body(self, lines):
        return {
            "company": self.company.pk,
            "entry_date": str(self.today),
            "description": "قيد بطرف",
            "lines": lines,
        }

    def _manual(self, customer=None, supplier=None, amount="1000.00"):
        line = {
            "account": self.cash.pk,
            "debit": amount,
            "credit": "0",
        }
        if customer is not None:
            line["customer"] = customer
        if supplier is not None:
            line["supplier"] = supplier
        return self._body(
            [
                line,
                {"account": self.revenue.pk, "debit": "0", "credit": amount},
            ]
        )

    # --- الحفظ والقراءة ----------------------------------------------------

    def test_customer_on_line_is_saved_and_read_back(self):
        resp = self.client.post("/api/accounting/journals/", self._manual(customer=self.customer.pk), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        entry_id = resp.data["id"]

        detail = self.client.get(f"/api/accounting/journals/{entry_id}/?company={self.company.pk}")
        self.assertEqual(detail.status_code, 200, detail.content)
        cash_line = next(line for line in detail.data["lines"] if line["account"] == self.cash.pk)
        self.assertEqual(cash_line["partner_kind"], "customer")
        self.assertEqual(cash_line["partner_id"], self.customer.pk)
        self.assertEqual(cash_line["partner_name"], "عميل السطر")
        self.assertEqual(cash_line["customer"], self.customer.pk)
        # السطر الآخر بلا طرف كما هو.
        revenue_line = next(line for line in detail.data["lines"] if line["account"] == self.revenue.pk)
        self.assertEqual(revenue_line["partner_kind"], "")
        # حقل القراءة CharField، فالسطر بلا طرف يرجّع "" لا None.
        self.assertEqual(revenue_line["partner_name"], "")

    def test_supplier_on_line_is_saved(self):
        resp = self.client.post("/api/accounting/journals/", self._manual(supplier=self.supplier.pk), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = JournalEntry.objects.get(pk=resp.data["id"])
        cash_line = entry.lines.get(account=self.cash)
        self.assertEqual(cash_line.supplier_id, self.supplier.pk)
        self.assertEqual(cash_line.partner_kind, "supplier")
        self.assertEqual(cash_line.partner_name, "مورّد السطر")

    def test_line_without_partner_still_posts(self):
        resp = self.client.post("/api/accounting/journals/", self._manual(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = JournalEntry.objects.get(pk=resp.data["id"])
        self.assertTrue(all(line.customer_id is None and line.supplier_id is None for line in entry.lines.all()))

    # --- الطرف لا يمسّ المبالغ ولا التوازن ---------------------------------

    def test_partner_does_not_change_amounts_or_balance(self):
        with_partner = self.client.post(
            "/api/accounting/journals/", self._manual(customer=self.customer.pk), format="json"
        )
        self.assertEqual(with_partner.status_code, 201, with_partner.content)
        without = self.client.post("/api/accounting/journals/", self._manual(), format="json")
        self.assertEqual(without.status_code, 201, without.content)
        self.assertEqual(Decimal(str(with_partner.data["total_debit"])), Decimal(str(without.data["total_debit"])))
        self.assertEqual(Decimal(str(with_partner.data["total_credit"])), Decimal(str(without.data["total_credit"])))

    def test_unbalanced_entry_is_still_rejected(self):
        body = self._manual(customer=self.customer.pk)
        body["lines"][1]["credit"] = "900.00"
        resp = self.client.post("/api/accounting/journals/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    # --- القيود على الطرف --------------------------------------------------

    def test_both_partners_on_one_line_are_rejected(self):
        resp = self.client.post(
            "/api/accounting/journals/",
            self._manual(customer=self.customer.pk, supplier=self.supplier.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_partner_from_another_company_is_rejected(self):
        other_company, _other_user = make_company(username="admin-other")
        foreign = Customer.objects.create(company=other_company, name="عميل شركة أخرى")
        resp = self.client.post("/api/accounting/journals/", self._manual(customer=foreign.pk), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("العميل", str(resp.data))

    # --- العكس ينقل الطرف --------------------------------------------------

    def test_reversal_carries_the_partner(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد بطرف",
            lines=[
                {"account": self.cash, "debit": Decimal("500.00"), "customer": self.customer},
                {"account": self.revenue, "credit": Decimal("500.00")},
            ],
            created_by=self.user,
        )
        reversal = reverse_journal(entry, created_by=self.user)
        cash_line = reversal.lines.get(account=self.cash)
        self.assertEqual(cash_line.customer_id, self.customer.pk)

    # --- التوريث من المستند الأصلي ----------------------------------------

    def test_system_entry_inherits_partner_from_document(self):
        # تعديل الرصيد الافتتاحي يحمل معرّف الشريك في source_id — نفس مسار
        # المستندات، ويثبت أن الترحيل يملأ طرف السطر تلقائيًا.
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="رصيد افتتاحي",
            lines=[
                {"account": self.cash, "debit": Decimal("700.00")},
                {"account": self.revenue, "credit": Decimal("700.00")},
            ],
            source_type="customer_opening_adjustment",
            source_id=str(self.customer.pk),
            created_by=self.user,
        )
        self.assertEqual(entry.lines.get(account=self.cash).customer_id, self.customer.pk)

    def test_explicit_partner_wins_over_document(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="طرف صريح",
            lines=[
                {"account": self.cash, "debit": Decimal("300.00"), "supplier": self.supplier},
                {"account": self.revenue, "credit": Decimal("300.00")},
            ],
            source_type="customer_opening_adjustment",
            source_id=str(self.customer.pk),
            created_by=self.user,
        )
        cash_line = entry.lines.get(account=self.cash)
        self.assertEqual(cash_line.supplier_id, self.supplier.pk)
        self.assertIsNone(cash_line.customer_id)

    # --- ورقة القيد المطبوعة ----------------------------------------------

    def test_printed_entry_shows_partner_column_only_when_present(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد بطرف",
            lines=[
                {"account": self.cash, "debit": Decimal("200.00"), "customer": self.customer},
                {"account": self.revenue, "credit": Decimal("200.00")},
            ],
            created_by=self.user,
        )
        doc = build_journal_entry(entry, self.company, "classic")
        self.assertIn("الطرف", doc["columns"])
        self.assertEqual(len(doc["rows"][0]["cells"]), 6)
        self.assertEqual(doc["rows"][0]["cells"][1], "عميل السطر")
        self.assertIn({"label": "الطرف", "value": "عميل السطر"}, doc["meta"])

        plain = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد بلا طرف",
            lines=[
                {"account": self.cash, "debit": Decimal("100.00")},
                {"account": self.revenue, "credit": Decimal("100.00")},
            ],
            created_by=self.user,
        )
        plain_doc = build_journal_entry(plain, self.company, "classic")
        self.assertEqual(plain_doc["columns"], ["الحساب", "مدين", "دائن", "مركز التكلفة", "البيان"])


class JournalLinePartnerInheritanceTests(TestCase):
    """الطرف الموروث من كل مستند معروف الطرف — لا نصف مستندات بطرف."""

    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.branch = self.company.branches.filter(is_main=True).first()
        self.customer = Customer.objects.create(company=self.company, name="عميل التوريث")
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد التوريث")

    def _post(self, source_type, source_id):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description=f"قيد {source_type}",
            lines=[
                {"account": self.cash, "debit": Decimal("400.00")},
                {"account": self.revenue, "credit": Decimal("400.00")},
            ],
            source_type=source_type,
            source_id=str(source_id),
            created_by=self.user,
        )

    def _cash_line(self, entry):
        return entry.lines.get(account=self.cash)

    def test_sales_return_inherits_customer(self):
        doc = SalesReturn.objects.create(
            company=self.company, branch=self.branch, customer=self.customer, return_date=self.today
        )
        self.assertEqual(self._cash_line(self._post("sales_return", doc.pk)).customer_id, self.customer.pk)

    def test_purchase_return_inherits_supplier(self):
        doc = PurchaseReturn.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, return_date=self.today
        )
        self.assertEqual(self._cash_line(self._post("purchase_return", doc.pk)).supplier_id, self.supplier.pk)

    def test_customer_advance_inherits_customer(self):
        # treasury_account في سلفة العميل خزينة (TreasuryAccount) لا حساب
        # دليل؛ الخزينة تشير إلى حساب الصندوق نفسه.
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة الطرف",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash,
        )
        doc = CustomerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=treasury,
            customer=self.customer,
            number="CA-PARTNER-1",
            advance_date=self.today,
            amount=Decimal("400.00"),
        )
        self.assertEqual(self._cash_line(self._post("customer_advance", doc.pk)).customer_id, self.customer.pk)

    def _cheque(self, **kwargs):
        base = {
            "company": self.company,
            "kind": Cheque.Kind.RECEIVED,
            "cheque_number": "CHQ-PARTNER-1",
            "bank_name": "بنك القاهرة",
            "amount": Decimal("400.00"),
            "issue_date": self.today,
            "due_date": self.today,
        }
        base.update(kwargs)
        return Cheque.objects.create(**base)

    def test_received_cheque_inherits_customer(self):
        doc = self._cheque(customer=self.customer)
        self.assertEqual(self._cash_line(self._post("cheque", doc.pk)).customer_id, self.customer.pk)

    def test_issued_cheque_inherits_supplier(self):
        doc = self._cheque(kind=Cheque.Kind.ISSUED, supplier=self.supplier, cheque_number="CHQ-PARTNER-2")
        self.assertEqual(self._cash_line(self._post("cheque", doc.pk)).supplier_id, self.supplier.pk)

    def test_cheque_without_party_inherits_nothing(self):
        doc = self._cheque(cheque_number="CHQ-PARTNER-3")
        line = self._cash_line(self._post("cheque", doc.pk))
        self.assertIsNone(line.customer_id)
        self.assertIsNone(line.supplier_id)
