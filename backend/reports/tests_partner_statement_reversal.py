"""كشف الشريك التاريخي: التحصيلات والمرتجعات المعكوسة تظهر بتاريخها.

فاتورة 10,000 في يناير، دفعة 4,000 في فبراير، عكس الدفعة لاحقًا:
- كشف فبراير وأعماره 6,000 (الدفعة كانت فعّالة) ويطابق رصيد 2000 في الأستاذ.
- الكشف من تاريخ العكس يظهر فيه سطر العكس ويرجع الرصيد 10,000.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart, trial_balance
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import SupplierPayment
from purchasing.services import reverse_supplier_payment
from retail.models import Product
from treasury.models import TreasuryAccount

from .services import ap_aging, partner_statement


def _gl_2000(company, as_of):
    rows = trial_balance(company, date_to=as_of)["rows"]
    for row in rows:
        if row["code"] == "2000":
            return Decimal(str(row["credit"] or 0)) - Decimal(str(row["debit"] or 0))
    return Decimal("0")


class PartnerStatementReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin-rev", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد عكس", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="SKU-REV",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self, amount="10000", invoice_date="2026-01-05"):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": invoice_date,
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": "100",
                        "unit_cost": str(Decimal(amount) / 100),
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _payment(self, amount="4000", payment_date="2026-02-10"):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": payment_date,
                "amount": amount,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return SupplierPayment.objects.get(pk=resp.data["id"])

    # «النهاردة» مثبتة ٢٠٢٦-١٢-٢٠: تاريخ العكس هو يوم التشغيل، وبلا تثبيت
    # يصبح بعد نهاية نافذة الكشف (٣١ ديسمبر ٢٠٢٦) فلا يظهر سطر العكس.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_reversed_payment_stays_in_history_and_reversal_appears_later(self):
        self._invoice()
        payment = self._payment()
        reverse_supplier_payment(payment, user=self.user)
        payment.refresh_from_db()
        reversal_date = payment.reversal_entry.entry_date
        before_reversal = datetime.date(2026, 2, 28)

        # الفترة السابقة للعكس: الدفعة فعّالة، والرصيد يطابق 2000 في الأستاذ.
        statement = partner_statement(
            self.company, "supplier", self.supplier, datetime.date(2026, 2, 1), before_reversal
        )
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("6000.00"))
        payment_lines = [line for line in statement["lines"] if line["doc_type"] == "دفعة لمورّد"]
        self.assertEqual(len(payment_lines), 1)
        self.assertEqual(payment_lines[0]["date"], "2026-02-10")
        self.assertEqual(Decimal(payment_lines[0]["debit"]), Decimal("4000.00"))
        self.assertEqual(Decimal(ap_aging(self.company, before_reversal)["total"]), Decimal("6000.00"))
        self.assertEqual(_gl_2000(self.company, before_reversal), Decimal("6000.00"))

        # من تاريخ العكس: سطر العكس بتاريخه والرصيد 10,000، ويطابق الأستاذ.
        after = datetime.date(2026, 12, 31)
        statement = partner_statement(self.company, "supplier", self.supplier, reversal_date, after)
        reversal_lines = [line for line in statement["lines"] if line["doc_type"] == "عكس دفعة لمورّد"]
        self.assertEqual(len(reversal_lines), 1)
        self.assertEqual(reversal_lines[0]["date"], str(reversal_date))
        self.assertEqual(Decimal(reversal_lines[0]["credit"]), Decimal("4000.00"))
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("10000.00"))
        self.assertEqual(_gl_2000(self.company, after), Decimal("10000.00"))

        # الكشف الممتد على الفترتين يحكي القصة كاملة: دفعة ثم عكسها.
        statement = partner_statement(self.company, "supplier", self.supplier, datetime.date(2026, 1, 1), after)
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("10000.00"))
        self.assertEqual(
            [line["doc_type"] for line in statement["lines"]],
            ["فاتورة شراء", "دفعة لمورّد", "عكس دفعة لمورّد"],
        )

    def test_payment_without_reversal_unchanged(self):
        self._invoice()
        self._payment()
        statement = partner_statement(
            self.company, "supplier", self.supplier, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)
        )
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("6000.00"))
        # الرصيد الافتتاحي سطر أول (من #720) قبل حركة الفترة.
        self.assertEqual([line["doc_type"] for line in statement["lines"]], ["رصيد ما قبل الفترة", "دفعة لمورّد"])
        self.assertEqual(Decimal(ap_aging(self.company, datetime.date(2026, 2, 28))["total"]), Decimal("6000.00"))
        self.assertEqual(_gl_2000(self.company, datetime.date(2026, 2, 28)), Decimal("6000.00"))
        # وبعد الفترة نفسها بلا عكس: الرصيد كما هو.
        statement = partner_statement(
            self.company, "supplier", self.supplier, datetime.date(2026, 3, 1), datetime.date(2026, 12, 31)
        )
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("6000.00"))
        # فترة بلا حركات: السطر الوحيد هو الرصيد الافتتاحي (من #720).
        self.assertEqual([line["doc_type"] for line in statement["lines"]], ["رصيد ما قبل الفترة"])
