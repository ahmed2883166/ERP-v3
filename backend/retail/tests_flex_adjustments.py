"""بنود إضافة/خصم لكل عميل على فواتير البيع والخدمات."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, get_or_create_currency
from partners.services import create_customer_with_opening

from .models import Product, SalesInvoice, SalesInvoiceAdjustmentItem
from .tests import make_approver, make_company, submit_and_approve_invoice


class SalesFlexAdjustmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.service = Product.objects.create(
            company=cls.company, name="خدمة", sku="SVC1", sale_price=Decimal("10000"), is_service=True
        )
        cls.add_item = SalesInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(cls.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        cls.ded_item = SalesInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="خصم",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(cls.company, "6100"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.add_item.refresh_from_db()
        self.approver.refresh_from_db()
        self.ded_item.refresh_from_db()

    def _create(self, adjustments="default"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.service.pk, "quantity": "1", "price": "10000", "tax_rate": "14"}],
        }
        if adjustments != "default":
            body["adjustments"] = adjustments
        return self.client.post("/api/retail/invoices/", body, format="json")

    def _post(self, invoice_id):
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")

    def test_defaults_totals_journal_and_snapshot(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        # 10000 +500 -200; tax 1400+70-28=1442; total 11742
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("10300.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("1442.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11742.00"))
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        self.add_item.value = Decimal("9999")
        self.add_item.name = "تغيرت"
        self.add_item.save()
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        snap = invoice.adjustments.get(item=self.add_item)
        self.assertEqual((snap.name, snap.amount), ("إضافة", Decimal("500.00")))
        resp = self._post(invoice.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        lines = {line.account.code: (line.debit, line.credit) for line in invoice.journal_entry.lines.all()}
        self.assertEqual(lines["1100"], (Decimal("11742.00"), Decimal("0.00")))
        self.assertEqual(lines["4000"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("500.00")))
        self.assertEqual(lines["6100"], (Decimal("200.00"), Decimal("0.00")))
        self.assertEqual(lines["2100"], (Decimal("0.00"), Decimal("1442.00")))

    def test_foreign_invoice_adjustment_converted_at_exchange_rate(self):
        # فاتورة أجنبية بسعر صرف 50 وإضافة 10 دولارات: القيد 500 جنيه.
        usd = get_or_create_currency("USD")
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "currency": usd.pk,
            "exchange_rate": "50",
            "lines": [{"product": self.service.pk, "quantity": "1", "price": "100", "tax_rate": "0"}],
            "adjustments": [{"item": self.add_item.pk, "amount": "10"}],
            # سعر أقل من قائمة الأسعار (١٠٠٠٠) = فرق يدوي بسبب مكتوب.
            "manual_price_discount_reason": "سعر خاص بعقد صيانة سنوي",
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # أجنبي: 100 + 10، ضريبة البند 1.40؛ أساسي ×50.
        self.assertEqual(Decimal(resp.data["subtotal_fc"]), Decimal("110.00"))
        self.assertEqual(Decimal(resp.data["tax_total_fc"]), Decimal("1.40"))
        self.assertEqual(Decimal(resp.data["total_fc"]), Decimal("111.40"))
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("5500.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("70.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("5570.00"))
        resp = self._post(resp.data["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        lines = {
            line.account.code: (line.debit, line.credit, line.debit_fc, line.credit_fc)
            for line in invoice.journal_entry.lines.all()
        }
        self.assertEqual(lines["1100"], (Decimal("5570.00"), Decimal("0.00"), Decimal("111.40"), Decimal("0.00")))
        self.assertEqual(lines["4000"], (Decimal("0.00"), Decimal("5000.00"), Decimal("0.00"), Decimal("100.00")))
        # الإضافة 10$ × 50 = 500 جنيه دائن حسابها المقابل.
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("500.00"), Decimal("0.00"), Decimal("10.00")))
        self.assertEqual(lines["2100"], (Decimal("0.00"), Decimal("70.00"), Decimal("0.00"), Decimal("1.40")))

    def test_foreign_default_fixed_item_divided_by_exchange_rate(self):
        # تعريف ثابت 500 بالأساسي على فاتورة 10,000$ بسعر 50:
        # اللقطة 10$ والإجمالي قبل الضريبة 500,500 لا 525,000.
        self.ded_item.apply_by_default = False
        self.ded_item.save(update_fields=["apply_by_default"])
        usd = get_or_create_currency("USD")
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "currency": usd.pk,
            "exchange_rate": "50",
            "lines": [{"product": self.service.pk, "quantity": "1", "price": "10000", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("500500.00"))
        self.assertEqual(Decimal(resp.data["adjustments_detail"][0]["amount"]), Decimal("10.00"))

    def test_explicit_amount_edit_and_empty(self):
        resp = self._create([{"item": self.add_item.pk, "amount": "100"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        snap_id = resp.data["adjustments_detail"][0]["id"]
        resp = self.client.patch(f"/api/retail/invoice-adjustments/{snap_id}/", {"amount": "150"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.total, Decimal("11571.00"))  # 10150 + tax1421
        resp = self._create([])
        self.assertEqual(resp.data["adjustments_detail"], [])
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11400.00"))

    def test_reverse_and_reissue_no_duplicate(self):
        resp = self._create()
        invoice_id = resp.data["id"]
        self._post(invoice_id)
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": "إلغاء الفاتورة"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11742.00"))

    def test_non_numeric_negative_other_customer_and_inactive_rejected(self):
        for amount in ("abc", "-1"):
            resp = self._create([{"item": self.add_item.pk, "amount": amount}])
            self.assertEqual(resp.status_code, 400, resp.content)
        other = create_customer_with_opening(company=self.company, name="آخر", opening_balance=0)
        foreign_item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=other,
            name="غيره",
            kind="ADDITION",
            value=Decimal("1"),
            account=get_account(self.company, "4200"),
        )
        resp = self._create([{"item": foreign_item.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)
        account = get_account(self.company, "4200")
        account.is_active = False
        account.save(update_fields=("is_active",))
        resp = self.client.post(
            "/api/retail/invoice-adjustment-items/",
            {"customer": self.customer.pk, "name": "x", "kind": "ADDITION", "value": "1", "account": account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._create([{"item": self.add_item.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_other_company_account_and_used_item_delete_rejected(self):
        other_company = create_company_with_setup(name="أخرى")
        seed_default_chart(other_company)
        resp = self.client.post(
            "/api/retail/invoice-adjustment-items/",
            {
                "customer": self.customer.pk,
                "name": "x",
                "kind": "ADDITION",
                "value": "1",
                "account": get_account(other_company, "4200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self._create()
        resp = self.client.delete(f"/api/retail/invoice-adjustment-items/{self.add_item.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def _return(self, invoice_id, quantity="1"):
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice.pk,
                "return_date": self.today,
                "lines": [
                    {
                        "product": self.service.pk,
                        "invoice_line": invoice.lines.get().pk,
                        "quantity": quantity,
                        "unit_price": "10000",
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp

    def _post_return(self, return_id):
        resp = self.client.post(f"/api/retail/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def test_full_return_reverses_net_adjustments_and_tax(self):
        resp = self._create()
        invoice_id = resp.data["id"]
        self.assertEqual(resp.data["adjustments_detail"][0]["return_policy"], "REVERSE_PROPORTIONALLY")
        self._post(invoice_id)
        # تعديل سياسة التعريف بعد الفاتورة لا يغيّر لقطتها.
        resp = self.client.patch(
            f"/api/retail/invoice-adjustment-items/{self.add_item.pk}/",
            {"return_policy": "KEEP"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.adjustments.get(item=self.add_item).return_policy, "REVERSE_PROPORTIONALLY")
        resp = self._return(invoice_id)
        # منتجات 10000 + صافي بنود 300 (500-200)، ضريبة 1400+42.
        self.assertEqual(Decimal(resp.data["adjustments_total"]), Decimal("300.00"))
        self.assertEqual(Decimal(resp.data["adjustments_tax_total"]), Decimal("42.00"))
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("10300.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("1442.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11742.00"))
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        resp = self._post_return(resp.data["id"])
        from .models import SalesReturn

        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        lines = {line.account.code: (line.debit, line.credit) for line in sales_return.journal_entry.lines.all()}
        self.assertEqual(lines["4000"], (Decimal("10000.00"), Decimal("0.00")))
        self.assertEqual(lines["4200"], (Decimal("500.00"), Decimal("0.00")))
        self.assertEqual(lines["6100"], (Decimal("0.00"), Decimal("200.00")))
        self.assertEqual(lines["2100"], (Decimal("1442.00"), Decimal("0.00")))
        self.assertEqual(lines["1100"], (Decimal("0.00"), Decimal("11742.00")))

    def test_partial_returns_reverse_proportionally_without_exceeding(self):
        resp = self._create()
        invoice_id = resp.data["id"]
        self._post(invoice_id)
        for _ in range(2):
            resp = self._return(invoice_id, quantity="0.5")
            self.assertEqual(Decimal(resp.data["adjustments_total"]), Decimal("150.00"))
            self.assertEqual(Decimal(resp.data["adjustments_tax_total"]), Decimal("21.00"))
            self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("5150.00"))
            self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("721.00"))
            self.assertEqual(Decimal(resp.data["total"]), Decimal("5871.00"))
            self._post_return(resp.data["id"])

    def test_keep_policy_leaves_adjustment_on_return(self):
        self.add_item.return_policy = "KEEP"
        self.add_item.save(update_fields=["return_policy"])
        resp = self._create()
        invoice_id = resp.data["id"]
        self.assertEqual(resp.data["adjustments_detail"][0]["return_policy"], "KEEP")
        self._post(invoice_id)
        resp = self._return(invoice_id)
        # الإضافة 500 تبقى؛ الخصم 200 وحده يُعكس بضريبته -28.
        self.assertEqual(Decimal(resp.data["adjustments_total"]), Decimal("-200.00"))
        self.assertEqual(Decimal(resp.data["adjustments_tax_total"]), Decimal("-28.00"))
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("9800.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("1372.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11172.00"))
        resp = self._post_return(resp.data["id"])
        from .models import SalesReturn

        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        codes = {line.account.code for line in sales_return.journal_entry.lines.all()}
        self.assertNotIn("4200", codes)
        lines = {line.account.code: (line.debit, line.credit) for line in sales_return.journal_entry.lines.all()}
        self.assertEqual(lines["6100"], (Decimal("0.00"), Decimal("200.00")))
        self.assertEqual(lines["1100"], (Decimal("0.00"), Decimal("11172.00")))
