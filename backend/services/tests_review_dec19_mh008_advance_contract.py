"""MH-008 — المقدمة تُستهلك داخل عقد خدمتها فقط.

قبل الإصلاح: `consume_customer_advances_on_invoice` تستهلك أقدم مقدمات
العميل على أي فاتورة آجلة بمجرد تطابق الشركة والعميل والفرع — فمقدمة عقد
خدمة تُسدد بها فاتورة عقد آخر ويبقى عقدها بلا سداد.
بعد الإصلاح: الاستهلاك التلقائي داخل العقد نفسه فقط؛ وما خرج عنه يحتاج
تخصيصًا صريحًا.
"""

from decimal import Decimal

from accounting.services import get_account
from retail.services import create_customer_advance
from services.models import ServiceContract, ServiceOrder
from treasury.models import TreasuryAccount

from .tests import ServicesBase


class AdvanceContractScopeTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )

    def _contract(self, title):
        contract = self.make_contract(title=title, price="1000", hourly_rate="100")
        self.activate_contract(contract["id"])
        return ServiceContract.objects.get(pk=contract["id"])

    def _advance(self, contract, amount="500"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=self.today,
            created_by=self.admin,
            contract=contract,
        )

    def _service_invoice(self, contract):
        order = self.make_order(contract=contract.pk, amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_advance_of_other_contract_is_not_consumed(self):
        contract_a = self._contract("عقد أ")
        contract_b = self._contract("عقد ب")
        advance = self._advance(contract_a)
        invoice_id = self._service_invoice(contract_b)
        self.post_sales_invoice(invoice_id)

        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("0.00"))
        self.assertFalse(advance.allocations.exists())

    def test_advance_of_same_contract_is_consumed(self):
        contract = self._contract("عقد واحد")
        advance = self._advance(contract)
        invoice_id = self._service_invoice(contract)
        self.post_sales_invoice(invoice_id)

        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("500.00"))
        allocation = advance.allocations.get()
        self.assertEqual(allocation.invoice_id, invoice_id)

    def test_advance_without_contract_is_not_auto_consumed_on_service_invoice(self):
        contract = self._contract("عقد")
        advance = self._advance(None)
        invoice_id = self._service_invoice(contract)
        self.post_sales_invoice(invoice_id)

        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("0.00"))

    def test_advance_without_contract_still_consumed_on_plain_invoice(self):
        advance = self._advance(None)
        # فاتورة بيع عادية (بلا عقد خدمة): السلوك القديم كما هو.
        product = self.make_product(sku="PLAIN-1", quantity="5", cost="50", sale="100")
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "lines": [{"product": product.pk, "quantity": "5", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_sales_invoice(resp.data["id"])
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("500.00"))

    def test_service_order_is_not_required_for_contract_scope(self):
        """أمر شغل بلا عقد على فاتورة: لا يستهلك مقدمة مربوطة بعقد."""
        contract = self._contract("عقد")
        advance = self._advance(contract)
        order = ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="أمر بلا عقد",
            amount=Decimal("300"),
            order_date=self.today,
            status=ServiceOrder.Status.DONE,
        )
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order.pk], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_sales_invoice(resp.data["id"])
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("0.00"))
