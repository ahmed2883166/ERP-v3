"""اختبارات التدفقات التجارية: مرتجع مبيعات، عرض→أمر→فاتورة، تحويل،
تسوية جرد، نقطة بيع كاملة، إيصالات عملاء."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import (
    CustomerAdvance,
    PosSession,
    Product,
    SalesInvoice,
    Stock,
)
from retail.services import customer_outstanding
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class CommercialFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
        # حساب الدرج على الفرع نفسه: وردية نقطة البيع ترفض حسابًا بلا فرع
        # (يُعدّ في كل الفروع فيتضاعف العدّ — M-037).
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
        )
        cls.today = str(datetime.date.today())
        cls.branch2 = cls.company.branches.create(name="فرع 2")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.branch2.refresh_from_db()
        self.cash.refresh_from_db()
        self.product.refresh_from_db()

    def _stock(self, branch=None):
        stock = Stock.objects.filter(branch=branch or self.branch, product=self.product).first()
        return stock.quantity if stock else Decimal("0")

    def _post_approved(self, invoice_id):
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/")

    def _post_invoice(self, qty="5", payment_method="CREDIT"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": payment_method,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": "100", "tax_rate": "0"}],
        }
        if payment_method != "CREDIT":
            body["treasury_account"] = self.cash.pk
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_approved(resp.data["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    # -------------------------------------------------------- مرتجع مبيعات
    def test_sales_return_restores_stock_and_reverses_journal(self):
        invoice = self._post_invoice(qty="5")
        self.assertEqual(self._stock(), Decimal("5"))
        inv = SalesInvoice.objects.get(pk=invoice["id"])
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": inv.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": inv.lines.first().pk,
                    "quantity": "2",
                    "unit_price": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/retail/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("7"))  # عادت وحدتان للمخزون
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["4000"][0], Decimal("200.00"))  # عكس الإيراد
        self.assertEqual(lines["1200"][0], Decimal("100.00"))  # عودة التكلفة

    def test_sales_return_more_than_sold_refused(self):
        invoice = self._post_invoice(qty="2")
        inv = SalesInvoice.objects.get(pk=invoice["id"])
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": inv.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": inv.lines.first().pk,
                    "quantity": "3",
                    "unit_price": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/retail/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)

    # -------------------------------------------------- عرض سعر → أمر → فاتورة
    def test_quotation_to_order_to_invoice_no_double_post(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "quotation_date": self.today,
            "valid_until": self.today,
            "lines": [{"product": self.product.pk, "quantity": "3", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/quotations/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        qid = resp.data["id"]
        resp = self.client.post(f"/api/retail/quotations/{qid}/accept/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/retail/quotations/{qid}/convert_to_order/")
        self.assertEqual(resp.status_code, 201, resp.content)
        oid = resp.data["id"]
        # التحويل من العرض ينشئ الأمر بحالة CONFIRMED مباشرة
        resp = self.client.post(f"/api/retail/orders/{oid}/convert_to_invoice/")
        self.assertEqual(resp.status_code, 201, resp.content)
        inv_id = resp.data["id"]
        inv = SalesInvoice.objects.get(pk=inv_id)
        self.assertEqual(inv.status, SalesInvoice.Status.DRAFT)
        # لا ترحيل مزدوج: التحويل الثاني مرفوض (لا كميات متبقية)
        resp = self.client.post(f"/api/retail/orders/{oid}/convert_to_invoice/")
        self.assertEqual(resp.status_code, 400, resp.content)
        # ترحيل الفاتورة مرة واحدة يخصم المخزون
        resp = self._post_approved(inv_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("7"))
        # الترحيل الثاني مرفوض
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)

    # ------------------------------------------------------------- تحويل مخزون
    def test_stock_transfer_moves_quantity_between_branches(self):
        body = {
            "from_branch": self.branch.pk,
            "to_branch": self.branch2.pk,
            "transfer_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "4"}],
        }
        resp = self.client.post("/api/retail/transfers/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/transfers/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(self.branch), Decimal("6"))
        self.assertEqual(self._stock(self.branch2), Decimal("4"))

    def test_stock_transfer_more_than_available_refused(self):
        body = {
            "from_branch": self.branch.pk,
            "to_branch": self.branch2.pk,
            "transfer_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "99"}],
        }
        resp = self.client.post("/api/retail/transfers/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/transfers/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock(self.branch), Decimal("10"))

    # ------------------------------------------------------------ تسوية المخزون
    def test_stock_adjustment_gain_and_loss_journals(self):
        # عجز: العد الفعلي 8 بدل 10 → خسارة 2 × 50 على 5200
        body = {
            "branch": self.branch.pk,
            "adjustment_date": self.today,
            "lines": [{"product": self.product.pk, "counted_quantity": "8"}],
        }
        resp = self.client.post("/api/retail/adjustments/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # ترحيل التسوية باعتماد مستخدم ثانٍ (IS-04: لا اعتماد ذاتي)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/adjustments/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("8"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["5200"][0], Decimal("100.00"))
        self.assertEqual(lines["1200"][1], Decimal("100.00"))
        # زيادة: العد الفعلي 11 بدل 8 → مكسب 3 × 50 على 4200
        body2 = {
            "branch": self.branch.pk,
            "adjustment_date": self.today,
            "lines": [{"product": self.product.pk, "counted_quantity": "11"}],
        }
        self.client.force_authenticate(user=self.user)
        resp = self.client.post("/api/retail/adjustments/", body2, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/adjustments/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("11"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["1200"][0], Decimal("150.00"))
        self.assertEqual(lines["4200"][1], Decimal("150.00"))

    # ------------------------------------------------------- نقطة بيع + Z-report
    def test_pos_mixed_payment_and_z_report(self):
        # فتح جلسة برصيد افتتاحي 500 على حساب الصندوق
        resp = self.client.post(
            "/api/retail/pos-sessions/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "opening_balance": "500",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        # بيع POS: بند واحد 2 × 100 = 200 — نقدي 120 + بطاقة 80
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "MIXED",
            "items": [{"product": self.product.pk, "quantity": "2"}],
            "payments": [
                {"treasury_account": self.cash.pk, "method": "CASH", "amount": "120"},
            ],
        }
        # الدفعة الثانية تحتاج حساب بنك
        bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
        )
        body["payments"].append({"treasury_account": bank.pk, "method": "BANK", "amount": "80"})
        resp = self.client.post("/api/retail/pos-sale/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("200.00"))
        self.assertEqual(self._stock(), Decimal("8"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10120"))
        # Z-report لنفس اليوم
        resp = self.client.get(
            "/api/retail/z-report/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "date": self.today,
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["sales_count"], 1)
        self.assertEqual(Decimal(resp.data["sales_total"]), Decimal("200.00"))
        self.assertEqual(Decimal(resp.data["cash_total"]), Decimal("120.00"))
        self.assertEqual(Decimal(resp.data["bank_total"]), Decimal("80.00"))
        # إغلاق الجلسة: المتوقع 500 + 120 = 620
        resp = self.client.post(f"/api/retail/pos-sessions/{session_id}/close/", {"counted_cash": "620"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["expected_cash"]), Decimal("620.00"))
        self.assertEqual(Decimal(resp.data["cash_difference"]), Decimal("0.00"))

    def test_pos_cash_only_into_shift_treasury(self):
        # درج واحد: افتتاح 500، بيع نقدي 1,000 على خزينة الوردية،
        # ومحاولة 700 على خزينة نقدية أخرى تُرفض بلا فاتورة.
        Stock.objects.filter(branch=self.branch, product=self.product).update(quantity=Decimal("30"))
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق آخر",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        resp = self.client.post(
            "/api/retail/pos-sessions/",
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": self.product.pk, "quantity": "10"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoices_before = SalesInvoice.objects.count()
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": other_cash.pk,
                "items": [{"product": self.product.pk, "quantity": "7"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), invoices_before)
        other_cash.refresh_from_db()
        self.assertEqual(other_cash.current_balance, Decimal("0"))
        # المتوقع من خزينة الوردية فقط: 500 + 1,000 = 1,500 (لا 2,200)
        resp = self.client.post(
            f"/api/retail/pos-sessions/{session_id}/close/", {"counted_cash": "2200"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["expected_cash"]), Decimal("1500.00"))
        self.assertEqual(Decimal(resp.data["cash_difference"]), Decimal("700.00"))

    def test_pos_sale_requires_open_shift(self):
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": self.product.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), 0)
        self.assertEqual(self._stock(), Decimal("10"))

    def test_pos_invoice_discount_applied_before_tax(self):
        PosSession.objects.create(company=self.company, branch=self.branch, treasury_account=self.cash)
        # النسبة من كتالوج الصنف لا من الطلب (IS-01)
        self.product.tax_rate = Decimal("14")
        self.product.save(update_fields=["tax_rate"])
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "invoice_discount": "10",
                # سبب مكتوب إلزامي لأي خصم في نقطة البيع (LM-001).
                "override_reason": "خصم عميل دائم",
                "items": [{"product": self.product.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("10.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("12.60"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("102.60"))

    def test_pos_barcode_lookup(self):
        self.product.barcode = "6221000123456"
        self.product.save(update_fields=["barcode"])
        resp = self.client.get("/api/retail/products/", {"barcode": "6221000123456"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["sku"], "A1")

    # ------------------------------------------------------------ إيصالات العملاء
    def test_customer_receipt_over_outstanding_is_taken_as_advance(self):
        """قرار ٢٥ ديسمبر: نقد استلمه المستخدم لا يُرفض — الزائد دفعة مقدمة.

        كان الرفض 400؛ الحماية الباقية: النقد كله يتسجّل في الخزينة، والزائد
        يظهر رصيدًا دائنًا للعميل (مستحق سالب) لا إيرادًا ولا تحصيلًا مزدوجًا.
        """
        self._post_invoice(qty="2")  # مستحق 200
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "treasury_account": self.cash.pk,
            "receipt_date": self.today,
            "amount": "250",
        }
        resp = self.client.post("/api/retail/customer-receipts/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # تنبيه صريح بالزائد (50) بدل المرور بصمت.
        self.assertIn("50.00", resp.data["warning_ar"])
        # الزائد رُحّل دفعة مقدمة مستندية (2140) لا رصيدًا سالبًا على 1100.
        # تعديل ٢٦ ديسمبر (قرار «الدفتر هو الحكم»): `customer_outstanding` كان
        # يجمع (فواتير − تحصيل) فيقرأ −50 رغم أن 1100 صفر والزائد على 2140؛
        # صار يخصم نصيب الإيصال الذي صار مقدمة، فالمستحق صفر. نفس التست يثبت
        # أن المقدمة 50 موجودة على 2140 وأن النقد 10,250 كامل في الخزينة.
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))
        advance = CustomerAdvance.objects.get(company=self.company, customer=self.customer)
        self.assertEqual(advance.amount, Decimal("50.00"))
        self.assertEqual(advance.source_receipt_id, resp.data["id"])
        # القبض سُجّل كاملًا: 10,000 + 250.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10250"))
        body["amount"] = "150"
        resp = self.client.post("/api/retail/customer-receipts/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10400"))

    def test_low_stock_list(self):
        self.product.reorder_level = Decimal("12")
        self.product.save(update_fields=["reorder_level"])
        resp = self.client.get("/api/retail/stock/", {"low_stock": "1"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["product"], self.product.pk)
