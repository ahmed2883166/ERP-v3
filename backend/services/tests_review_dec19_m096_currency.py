"""MH-096 — خدمة بعملة أجنبية: عملة العقد ووراثة الفاتورة لها.

قبل الإصلاح: لا عملة على العقد ولا على الأمر، فخدمة متعاقد عليها بالدولار
تُفوتر بالجنيه بسعر يوم الفوترة — مبلغ يخالف العقد وفرق عملة وهمي.
بعد الإصلاح: العقد يحمل عملته، وفاتورته (دورة أو أوامر) ترثها مع سعر
الصرف الفعّال في تاريخ الفاتورة، وإشعار الإنهاء يأخذ لقطة العملة نفسها.
"""

from decimal import Decimal

from core.models import Currency
from currency.models import ExchangeRate
from retail.models import SalesInvoice, SalesReturn

from .tests import ServicesBase


class ServiceContractCurrencyTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار أمريكي", symbol="$")
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=self.today.replace(day=1),
            rate=Decimal("48.500000"),
        )

    def _monthly_contract_usd(self):
        contract = self.make_contract(
            title="اشتراك دولاري",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
            currency=self.usd.pk,
        )
        self.activate_contract(contract["id"])
        return contract

    def test_cycle_invoice_inherits_contract_currency_and_rate(self):
        contract = self._monthly_contract_usd()
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["sales_invoice"])
        self.assertEqual(invoice.currency_id, self.usd.pk)
        self.assertEqual(invoice.exchange_rate, Decimal("48.500000"))
        self.assertEqual(invoice.subtotal_fc, Decimal("1000.00"))
        self.assertEqual(invoice.subtotal, Decimal("48500.00"))

    def test_order_invoice_inherits_contract_currency(self):
        contract = self.make_contract(
            title="عقد دولاري لمرة واحدة",
            billing_mode="ONE_OFF",
            price="1000",
            start_date=str(self.today),
            currency=self.usd.pk,
        )
        self.activate_contract(contract["id"])
        order = self.make_order(contract=contract["id"], amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.currency_id, self.usd.pk)
        self.assertEqual(invoice.subtotal_fc, Decimal("500.00"))
        self.assertEqual(invoice.subtotal, Decimal("24250.00"))

    def test_contract_without_currency_stays_in_company_currency(self):
        contract = self.make_contract(
            title="عقد بالجنيه",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["sales_invoice"])
        self.assertIsNone(invoice.currency_id)
        self.assertEqual(invoice.subtotal, Decimal("1000.00"))

    def test_foreign_service_credit_note_keeps_currency_snapshot(self):
        """إشعار دائن على فاتورة دولارية: المرتجع يأخذ سعر صرف الفاتورة ولقطة *_fc."""
        from retail.services import compute_return_totals, post_sales_return
        from retail.models import SalesReturnLine

        contract = self._monthly_contract_usd()
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        invoice = SalesInvoice.objects.get(pk=resp.data["sales_invoice"])
        self.post_sales_invoice(invoice.pk)
        invoice.refresh_from_db()

        line = invoice.lines.first()
        credit = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
            notes="إشعار دائن دولاري",
        )
        SalesReturnLine.objects.create(
            sales_return=credit,
            product=line.product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_price=Decimal("200"),
            tax_rate=line.tax_rate,
            discount_amount=Decimal("0"),
        )
        compute_return_totals(credit)
        credit.save()
        post_sales_return(credit, created_by=self.admin)
        credit.refresh_from_db()
        self.assertEqual(credit.exchange_rate, Decimal("48.500000"))
        self.assertEqual(credit.total_fc, Decimal("200.00"))
        self.assertEqual(credit.total, Decimal("9700.00"))
