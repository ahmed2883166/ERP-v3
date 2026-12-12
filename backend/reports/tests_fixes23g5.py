"""fixes23 G5: وحدة معطّلة، افتتاحي ميزان المراجعة الحي، مقابل التدفق
النقدي بفرع، أعمار ذمم الفرع، وافتتاحي سالب كمقدم متبقٍّ."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, trial_balance
from core.models import Branch, User
from modules.services import activate_module, deactivate_module
from partners.models import Customer, Supplier
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PaymentAllocation, PurchaseInvoice, PurchaseReturn, SupplierPayment
from reports.services import ap_aging, ar_aging, cash_flow
from reports.tests_ap_aging import make_company
from retail.models import CustomerReceipt, Product, ReceiptAllocation, SalesInvoice, SalesReturn
from treasury.models import TreasuryAccount


class Fixes23g5Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="G5",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def _sales_invoice(self, customer, number, total, branch=None):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=branch or self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal(str(total)),
        )

    def _purchase_invoice(self, supplier, number, total, branch=None):
        return PurchaseInvoice.objects.create(
            company=self.company,
            branch=branch or self.branch,
            supplier=supplier,
            number=number,
            invoice_date=self.today,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal(str(total)),
        )

    def test_disabled_module_blocks_its_apis_but_modules_screen_open(self):
        roles = seed_default_roles(self.company)
        viewer = User.objects.create_user(
            username="viewer-g5",
            password="x",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(viewer, roles["viewer"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=viewer)
        self.assertEqual(client.get("/api/retail/products/").status_code, 200)
        # لا يُوقف موديول تعتمد عليه موديولات نشطة (price_lists وpurchasing
        # يعتمدان على retail) — تُقفل التابعة أولًا ثم retail.
        for code in ("price_lists", "purchasing"):
            deactivate_module(self.company, code)
        deactivate_module(self.company, "retail")
        # الوحدة المعطّلة لا تجيب رغم صلاحية retail:view.
        self.assertEqual(client.get("/api/retail/products/").status_code, 403)
        self.assertEqual(client.get("/api/retail/invoices/").status_code, 403)
        # شاشة الوحدات (نواة) تبقى مفتوحة لإعادة التفعيل.
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.user)
        self.assertEqual(admin_client.get("/api/modules/available/").status_code, 200)
        resp = admin_client.post("/api/modules/activate/", {"code": "retail"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(client.get("/api/retail/products/").status_code, 200)
        # إعادة التابعة لحالتها بعد إعادة تفعيل retail.
        for code in ("price_lists", "purchasing"):
            activate_module(self.company, code)

    def test_live_trial_balance_includes_opening(self):
        cash = get_account(self.company, "1000")
        revenue = get_account(self.company, "4000")
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today - datetime.timedelta(days=40),
            description="قبل الفترة",
            lines=[
                {"account": cash, "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": revenue, "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today - datetime.timedelta(days=10),
            description="حركة يناير",
            lines=[
                {"account": cash, "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": revenue, "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
        )
        # نطاق غير شهري كامل وفرع واحد: المسار الحي في الحالتين.
        for kwargs in (
            {"date_from": self.today - datetime.timedelta(days=20), "date_to": self.today},
            {
                "date_from": self.today - datetime.timedelta(days=20),
                "date_to": self.today,
                "branch": self.branch,
            },
        ):
            rows = {r["code"]: r for r in trial_balance(self.company, **kwargs)["rows"]}
            self.assertEqual(Decimal(rows["1000"]["balance"]), Decimal("110000"))
            self.assertEqual(Decimal(rows["1000"]["debit"]), Decimal("10000"))

    def test_cash_flow_counterpart_branch_filter(self):
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="نقد مقابل إيراد فرع أ وأصل فرع ب",
            lines=[
                {
                    "account": get_account(self.company, "1000"),
                    "debit": Decimal("1000"),
                    "credit": Decimal("0"),
                    "branch": self.branch,
                },
                {
                    "account": get_account(self.company, "4000"),
                    "debit": Decimal("0"),
                    "credit": Decimal("600"),
                    "branch": self.branch,
                },
                {
                    "account": get_account(self.company, "1400"),
                    "debit": Decimal("0"),
                    "credit": Decimal("400"),
                    "branch": self.branch_b,
                },
            ],
        )
        result = cash_flow(self.company, self.today, self.today, branch=self.branch)
        # مقابل فرع ب لا يحوّل 400 من التدفق لاستثماري في تقرير فرع أ.
        self.assertEqual(Decimal(result["operating"]["inflows"]), Decimal("1000.00"))
        self.assertEqual(Decimal(result["investing"]["inflows"]), Decimal("0.00"))

    def test_branch_aging_excess_does_not_leak_from_other_branch(self):
        customer = Customer.objects.create(company=self.company, name="عميل")
        inv_b = self._sales_invoice(customer, "SI-B", 1000, branch=self.branch_b)
        self._sales_invoice(customer, "SI-A", 500)
        receipt = CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch_b,
            customer=customer,
            treasury_account=self.cash,
            number="CR-B",
            receipt_date=self.today,
            amount=Decimal("1000"),
        )
        ReceiptAllocation.objects.create(receipt=receipt, invoice=inv_b, amount=Decimal("1000"))
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch_b,
            customer=customer,
            sales_invoice=inv_b,
            number="SR-B",
            return_date=self.today,
            status=SalesReturn.Status.POSTED,
            total=Decimal("300"),
        )
        aging_a = ar_aging(self.company, self.today, branch=self.branch)
        self.assertEqual(Decimal(aging_a["total"]), Decimal("500.00"))
        self.assertEqual(Decimal(aging_a["advances"]), Decimal("0.00"))
        aging_b = ar_aging(self.company, self.today, branch=self.branch_b)
        self.assertEqual(Decimal(aging_b["advances"]), Decimal("300.00"))

    def test_negative_opening_customer_remaining_advance(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل مقدم", opening_balance=Decimal("-100000")
        )
        self._sales_invoice(customer, "SI-NEG", 60000)
        aging = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(aging["advances"]), Decimal("40000.00"))
        self.assertEqual(Decimal(aging["net_total"]), Decimal("-40000.00"))
        row = aging["customers"][0]
        self.assertEqual(Decimal(row["advances"]), Decimal("40000.00"))
        self.assertEqual(Decimal(row["net_total"]), Decimal("-40000.00"))

    def test_negative_opening_supplier_remaining_advance(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد مقدم", opening_balance=Decimal("-100000")
        )
        self._purchase_invoice(supplier, "PI-NEG", 60000)
        aging = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(aging["advances"]), Decimal("40000.00"))
        self.assertEqual(Decimal(aging["net_total"]), Decimal("-40000.00"))
        row = aging["suppliers"][0]
        self.assertEqual(Decimal(row["advances"]), Decimal("40000.00"))

    def test_branch_aging_supplier_excess_does_not_leak(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        inv_b = self._purchase_invoice(supplier, "PI-B", 1000, branch=self.branch_b)
        self._purchase_invoice(supplier, "PI-A", 500)
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch_b,
            supplier=supplier,
            treasury_account=self.cash,
            number="SP-B",
            payment_date=self.today,
            amount=Decimal("1000"),
        )
        PaymentAllocation.objects.create(payment=payment, invoice=inv_b, amount=Decimal("1000"))
        PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch_b,
            supplier=supplier,
            purchase_invoice=inv_b,
            number="PR-B",
            return_date=self.today,
            status=PurchaseReturn.Status.POSTED,
            total=Decimal("300"),
        )
        aging_a = ap_aging(self.company, self.today, branch=self.branch)
        self.assertEqual(Decimal(aging_a["total"]), Decimal("500.00"))
        self.assertEqual(Decimal(aging_a["advances"]), Decimal("0.00"))
