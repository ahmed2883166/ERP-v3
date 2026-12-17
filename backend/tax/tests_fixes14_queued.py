"""fixes14 queued: توزيع أكواد العملات، أساس خصم المنبع، ومنع خصم المنبع غير الآجل."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, get_or_create_currency
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from tax.models import TaxCode
from tax.services import vat_by_code, withholding_tax_report
from treasury.models import TreasuryAccount


class Fixes14QueuedTaxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_invoice(self, number, **kwargs):
        defaults = {
            "company": self.company,
            "branch": self.branch,
            "customer": self.customer,
            "number": number,
            "invoice_date": datetime.date(2026, 1, 15),
            "payment_method": SalesInvoice.PaymentMethod.CREDIT,
            "status": SalesInvoice.Status.POSTED,
        }
        defaults.update(kwargs)
        return SalesInvoice.objects.create(**defaults)

    def test_code_breakdown_converts_each_invoice_currency_first(self):
        eur = get_or_create_currency("EUR")
        usd = get_or_create_currency("USD")
        code14 = TaxCode.objects.create(company=self.company, code="VAT-14", name="عامة", rate=Decimal("14"))
        code5 = TaxCode.objects.create(
            company=self.company, code="VAT-5", name="جدول", rate=Decimal("5"), category=TaxCode.Category.SCHEDULE
        )
        inv_eur = self._posted_invoice(
            "INV-EUR",
            currency=eur,
            exchange_rate=Decimal("50"),
            subtotal=Decimal("5000"),
            tax_total=Decimal("700"),
            total=Decimal("5700"),
        )
        SalesInvoiceLine.objects.create(
            invoice=inv_eur,
            product=self.product,
            quantity=1,
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
            tax_code=code14,
        )
        inv_usd = self._posted_invoice(
            "INV-USD",
            currency=usd,
            exchange_rate=Decimal("30"),
            subtotal=Decimal("3000"),
            tax_total=Decimal("150"),
            total=Decimal("3150"),
        )
        SalesInvoiceLine.objects.create(
            invoice=inv_usd,
            product=self.product,
            quantity=1,
            unit_price=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=code5,
        )
        result = vat_by_code(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        rows = {row["code"]: row for row in result["output"]["rows"]}
        self.assertEqual(Decimal(rows["VAT-14"]["base"]), Decimal("5000.00"))
        self.assertEqual(Decimal(rows["VAT-14"]["tax"]), Decimal("700.00"))
        self.assertEqual(Decimal(rows["VAT-5"]["base"]), Decimal("3000.00"))
        self.assertEqual(Decimal(rows["VAT-5"]["tax"]), Decimal("150.00"))
        self.assertEqual(Decimal(result["output"]["total_tax"]), Decimal("850.00"))

    def test_customer_wht_report_base_is_net_of_invoice_discount(self):
        self._posted_invoice(
            "INV-WHT",
            subtotal=Decimal("100000"),
            discount_total=Decimal("10000"),
            tax_total=Decimal("0"),
            total=Decimal("90000"),
            wht_rate=Decimal("1"),
            wht_amount=Decimal("900"),
        )
        report = withholding_tax_report(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        self.assertEqual(Decimal(report["customers"][0]["base"]), Decimal("90000.00"))
        self.assertEqual(Decimal(report["customers"][0]["wht_amount"]), Decimal("900.00"))
        self.assertEqual(Decimal(report["totals"]["customer_base"]), Decimal("90000.00"))

    def test_wht_rejected_on_non_credit_and_allowed_on_credit(self):
        for method in ("CASH", "BANK", "MIXED"):
            resp = self.client.post(
                "/api/retail/invoices/",
                {
                    "branch": self.branch.pk,
                    "invoice_date": "2026-01-15",
                    "customer": self.customer.pk,
                    "payment_method": method,
                    "treasury_account": self.cash.pk,
                    "wht_rate": "1",
                    "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "10000", "tax_rate": "0"}],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, (method, resp.content))
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "invoice_date": "2026-01-15",
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "wht_rate": "1",
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "10000", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["wht_amount"]), Decimal("100.00"))
