"""بند ٢٢٧: الشيك الوارد لا يُسجَّل بلا تصنيف تخصيص."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import create_cheque

NOTES = "1120"


class ReceivedChequeAllocationModeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٢٢٧",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل ٢٢٧", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف ٢٢٧",
            sku="P-227",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="b227",
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, NOTES)
        settings_row.save(update_fields=["notes_receivable_account"])

    def _invoice(self, number="SI-227"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, number, **kwargs):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            **kwargs,
        )

    def test_received_cheque_without_any_allocation_is_refused(self):
        with self.assertRaises(ValueError) as ctx:
            self._cheque("CH-227-NONE")
        message = str(ctx.exception)
        # الرسالة تسمّي الخيارين: فواتير محددة، أو إعلان رصيد العميل.
        self.assertIn("فواتير التوزيع", message)
        self.assertIn("رصيد العميل", message)
        self.assertFalse(Cheque.objects.filter(company=self.company, cheque_number="CH-227-NONE").exists())

    def test_declared_balance_is_recorded_on_the_cheque(self):
        cheque = self._cheque("CH-227-BAL", allocate_to_balance=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.allocation_mode, Cheque.AllocationMode.BALANCE)
        # رصيد العميل المعلن يسدّد فواتيره في الأعمار (FIFO) بلا فاتورة مربوطة.
        self._invoice("SI-227-BAL")
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("0.00"))

    def test_invoices_plan_is_recorded_on_the_cheque(self):
        invoice = self._invoice("SI-227-INV")
        cheque = self._cheque(
            "CH-227-INV",
            allocations=[{"invoice": invoice.pk, "amount": "10000"}],
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.allocation_mode, Cheque.AllocationMode.INVOICES)
        self.assertEqual(cheque.allocations.count(), 1)

    def test_issued_cheque_needs_no_allocation(self):
        from partners.services import create_supplier_with_opening

        supplier = create_supplier_with_opening(company=self.company, name="مورّد ٢٢٧", opening_balance=0)
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-227-OUT",
            bank_name="بنك مصر",
            amount=Decimal("5000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        self.assertEqual(cheque.allocation_mode, "")


class AllocationModeApiDefaultTests(TestCase):
    """بند ٢٢٧: الافتراضي من الحمولة — بلا خطة ⇒ رصيد العميل، ومع خطة ⇒ فواتير."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك افتراضي ٢٢٧",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل افتراضي ٢٢٧", opening_balance=0)

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, **extra):
        payload = {
            "kind": "RECEIVED",
            "cheque_number": extra.pop("cheque_number", "CH-227-DEF"),
            "bank_name": "بنك مصر",
            "amount": "1000",
            "issue_date": str(self.today),
            "due_date": str(self.today),
            "customer": self.customer.pk,
            "treasury_account": self.bank.pk,
        }
        payload.update(extra)
        return self.client.post("/api/cheques/cheques/", payload, format="json")

    def test_received_cheque_without_allocations_defaults_to_customer_balance(self):
        res = self._post()
        self.assertEqual(res.status_code, 201, res.content)
        cheque = Cheque.objects.get(pk=res.data["id"])
        self.assertEqual(cheque.allocation_mode, Cheque.AllocationMode.BALANCE)
        self.assertEqual(cheque.allocations.count(), 0)

    def test_allocations_payload_disables_the_balance_default(self):
        from cheques.serializers import ChequeCreateSerializer

        serializer = ChequeCreateSerializer(
            data={
                "kind": "RECEIVED",
                "cheque_number": "CH-227-PLAN",
                "bank_name": "بنك مصر",
                "amount": "1000",
                "issue_date": str(self.today),
                "due_date": str(self.today),
                "customer": self.customer.pk,
                "treasury_account": self.bank.pk,
                "allocations": [{"invoice": 1, "amount": "1000"}],
            },
            context={"request": None},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        # مع خطة فواتير لا يُعلن رصيد العميل — فلا خصم مزدوج.
        self.assertFalse(serializer.validated_data["allocate_to_balance"])
