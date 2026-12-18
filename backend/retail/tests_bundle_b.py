"""اختبارات الحزمة (ب): أذونات التسليم، الجرد الفعلي، التتبع (تشغيلة/سيريال)،
سجل حركة المخزون، والسداد المخصَّص على عدة فواتير.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import (
    DeliveryNote,
    Product,
    ProductSerial,
    SalesInvoice,
    SalesOrder,
    Stock,
    StockCountSession,
    StockMovement,
)
from retail.services import (
    approve_count_session,
    create_customer_receipt,
    save_counted_quantities,
    start_count_session,
    stock_movement_ledger,
    submit_count_session,
)
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class BundleBBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()

    def _stock(self):
        stock = Stock.objects.filter(branch=self.branch, product=self.product).first()
        return stock.quantity if stock else Decimal("0")

    def _confirmed_order(self, qty="10"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "quotation_date": self.today,
            "valid_until": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/quotations/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        qid = resp.data["id"]
        self.client.post(f"/api/retail/quotations/{qid}/accept/")
        resp = self.client.post(f"/api/retail/quotations/{qid}/convert_to_order/")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = SalesOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)
        return order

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
        submit_and_approve_invoice(self.client, resp.data["id"], self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data


class DeliveryNoteTests(BundleBBase):
    def test_post_deducts_stock_and_books_1210(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        body = {
            "branch": self.branch.pk,
            "sales_order": order.pk,
            "delivery_date": self.today,
            "lines": [{"order_line": line.pk, "product": self.product.pk, "quantity": "4"}],
        }
        resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        note_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/delivery-notes/{note_id}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("6"))  # 10 - 4
        note = DeliveryNote.objects.get(pk=note_id)
        self.assertEqual(note.status, DeliveryNote.Status.POSTED)
        entry = JournalEntry.objects.get(pk=note.journal_entry_id)
        lines = {l.account.code: (l.debit, l.credit) for l in entry.lines.all()}
        self.assertEqual(lines["1210"][0], Decimal("200.00"))  # 4 × 50 تكلفة
        self.assertEqual(lines["1200"][1], Decimal("200.00"))
        line.refresh_from_db()
        self.assertEqual(line.delivered_quantity, Decimal("4"))

    def test_partial_delivery_then_rest(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        for qty in ("4", "6"):
            body = {
                "branch": self.branch.pk,
                "sales_order": order.pk,
                "delivery_date": self.today,
                "lines": [{"order_line": line.pk, "product": self.product.pk, "quantity": qty}],
            }
            resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
            self.assertEqual(resp.status_code, 201, resp.content)
            resp = self.client.post(f"/api/retail/delivery-notes/{resp.data['id']}/post/")
            self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("0"))
        line.refresh_from_db()
        self.assertEqual(line.delivered_quantity, Decimal("10"))

    def test_over_delivery_refused(self):
        order = self._confirmed_order(qty="3")
        line = order.lines.first()
        body = {
            "branch": self.branch.pk,
            "sales_order": order.pk,
            "delivery_date": self.today,
            "lines": [{"order_line": line.pk, "product": self.product.pk, "quantity": "4"}],
        }
        resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/delivery-notes/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock(), Decimal("10"))

    def test_cancel_restores_stock_and_reverses_journal(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        body = {
            "branch": self.branch.pk,
            "sales_order": order.pk,
            "delivery_date": self.today,
            "lines": [{"order_line": line.pk, "product": self.product.pk, "quantity": "3"}],
        }
        resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
        note_id = resp.data["id"]
        self.client.post(f"/api/retail/delivery-notes/{note_id}/post/")
        self.assertEqual(self._stock(), Decimal("7"))
        resp = self.client.post(f"/api/retail/delivery-notes/{note_id}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("10"))
        line.refresh_from_db()
        self.assertEqual(line.delivered_quantity, Decimal("0"))

    def test_delivered_order_line_cannot_be_edited(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        body = {
            "branch": self.branch.pk,
            "sales_order": order.pk,
            "delivery_date": self.today,
            "lines": [{"order_line": line.pk, "product": self.product.pk, "quantity": "2"}],
        }
        resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
        self.client.post(f"/api/retail/delivery-notes/{resp.data['id']}/post/")
        resp = self.client.patch(
            f"/api/retail/orders/{order.pk}/",
            {
                "lines": [
                    {"id": line.pk, "product": self.product.pk, "quantity": "5", "unit_price": "100", "tax_rate": "0"}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class StockCountTests(BundleBBase):
    def _session(self):
        return StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number="CNT-1",
            count_date=datetime.date.today(),
        )

    def _add_line(self, session, product=None):
        from retail.models import StockCountLine

        return StockCountLine.objects.create(session=session, product=product or self.product)

    def test_blind_count_approval_posts_adjustment(self):
        session = self._session()
        line = self._add_line(session)
        start_count_session(session)
        line.refresh_from_db()
        # لقطة البدء: المخزون 10 — والمسلسل يخفيها أثناء العدّ
        self.assertEqual(line.system_quantity, Decimal("10"))
        resp = self.client.get(f"/api/retail/stock-counts/{session.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data["lines"][0]["system_quantity"])
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "8"}])
        submit_count_session(session)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.REVIEW)
        approve_count_session(session)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        self.assertEqual(self._stock(), Decimal("8"))  # عجز 2 × 50
        self.assertIsNotNone(session.adjustment_id)

    def test_count_gain_posts_adjustment(self):
        session = self._session()
        line = self._add_line(session)
        start_count_session(session)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "12"}])
        submit_count_session(session)
        approve_count_session(session)
        self.assertEqual(self._stock(), Decimal("12"))

    def test_open_session_locks_products_from_other_adjustments(self):
        session = self._session()
        self._add_line(session)
        start_count_session(session)
        body = {
            "branch": self.branch.pk,
            "adjustment_date": self.today,
            "reason_kind": "COUNT",
            "lines": [{"product": self.product.pk, "counted_quantity": "9"}],
        }
        resp = self.client.post("/api/retail/adjustments/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # الترحيل باعتماد مستخدم ثانٍ (IS-04) حتى يصل الطلب لفحص قفل الجرد
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/adjustments/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_submit_without_counts_refused(self):
        session = self._session()
        self._add_line(session)
        start_count_session(session)
        with self.assertRaises(ValueError):
            submit_count_session(session)


class TrackingTests(BundleBBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.batch_product = Product.objects.create(
            company=cls.company,
            name="صنف تشغيلة",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.serial_product = Product.objects.create(
            company=cls.company,
            name="صنف سيريال",
            sku="S1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )

    def setUp(self):
        super().setUp()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.batch_product.refresh_from_db()
        self.serial_product.refresh_from_db()

    def _receive_batch(self, product, batch_number, qty, expiry):
        from retail.tracking import receive_batch

        return receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number=batch_number,
            expiry_date=expiry,
            quantity=Decimal(qty),
        )

    def test_batch_fifo_by_earliest_expiry(self):
        from retail.tracking import consume_batch_fifo

        old = self._receive_batch(self.batch_product, "B-OLD", "5", datetime.date.today() + datetime.timedelta(days=10))
        new = self._receive_batch(self.batch_product, "B-NEW", "5", datetime.date.today() + datetime.timedelta(days=90))
        consumed = consume_batch_fifo(
            company=self.company, branch=self.branch, product=self.batch_product, quantity=Decimal("7")
        )
        self.assertEqual(len(consumed), 2)
        self.assertEqual(consumed[0][0].pk, old.pk)  # الأقدم صلاحية أولًا
        self.assertEqual(consumed[0][1], Decimal("5"))
        self.assertEqual(consumed[1][0].pk, new.pk)
        self.assertEqual(consumed[1][1], Decimal("2"))
        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual(old.quantity, Decimal("0"))
        self.assertEqual(new.quantity, Decimal("3"))

    def test_expired_batch_refused_for_sale(self):
        batch = self._receive_batch(
            self.batch_product, "B-EXP", "5", datetime.date.today() - datetime.timedelta(days=1)
        )
        from retail.tracking import validate_batch_for_sale

        with self.assertRaises(ValueError):
            validate_batch_for_sale(batch, product=self.batch_product, branch=self.branch, quantity=Decimal("1"))

    def test_sale_without_batch_refused(self):
        # مخزون موجود لكن بلا تشغيلة محددة → الترحيل مرفوض
        Stock.objects.create(
            company=self.company, branch=self.branch, product=self.batch_product, quantity=Decimal("5")
        )
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.batch_product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        submit_and_approve_invoice(self.client, resp.data["id"], self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_sale_without_serial_refused(self):
        Stock.objects.create(
            company=self.company, branch=self.branch, product=self.serial_product, quantity=Decimal("5")
        )
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.serial_product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        submit_and_approve_invoice(self.client, resp.data["id"], self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_serial_sale_and_return(self):
        from retail.tracking import create_serials

        create_serials(
            company=self.company, branch=self.branch, product=self.serial_product, serial_numbers=["SN-1", "SN-2"]
        )
        Stock.objects.create(
            company=self.company, branch=self.branch, product=self.serial_product, quantity=Decimal("2")
        )
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [
                {
                    "product": self.serial_product.pk,
                    "quantity": "1",
                    "unit_price": "100",
                    "tax_rate": "0",
                    "serial_numbers": ["SN-1"],
                }
            ],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        submit_and_approve_invoice(self.client, resp.data["id"], self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        serial = ProductSerial.objects.get(serial_number="SN-1")
        self.assertEqual(serial.status, ProductSerial.Status.SOLD)


class StockLedgerTests(BundleBBase):
    def _seed_via_engine(self):
        """استلام الرصيد الافتتاحي عبر محرك التكلفة (يكتب حركة OPENING)."""
        from retail.costing import receive_stock

        Stock.objects.filter(branch=self.branch, product=self.product).delete()
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            kind=StockMovement.Kind.OPENING,
            source_type="opening",
            source_id="TEST",
        )

    def test_ledger_covers_purchase_sale_return(self):
        self._seed_via_engine()
        self._post_invoice(qty="5")
        inv = SalesInvoice.objects.get()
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
        self.client.post(f"/api/retail/returns/{resp.data['id']}/post/")
        ledger = stock_movement_ledger(company=self.company, product=self.product)
        kinds = [row["kind"] for row in ledger["rows"]]
        self.assertIn(StockMovement.Kind.OPENING, kinds)
        self.assertIn(StockMovement.Kind.SALE, kinds)
        self.assertIn(StockMovement.Kind.SALES_RETURN, kinds)
        self.assertEqual(Decimal(ledger["closing_balance"]), Decimal("7"))
        # الرصيد الجاري في آخر صف = الرصيد الختامي = رصيد جدول المخزون
        self.assertEqual(Decimal(ledger["rows"][-1]["balance"]), Decimal("7"))
        self.assertEqual(self._stock(), Decimal("7"))

    def test_ledger_opening_balance(self):
        # استلام 10 ثم بيع 5 → صافي +5؛ دفتر من الغد يبدأ برصيد افتتاحي 5 بلا صفوف
        self._seed_via_engine()
        self._post_invoice(qty="5")
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        ledger = stock_movement_ledger(company=self.company, product=self.product, date_from=tomorrow)
        self.assertEqual(Decimal(ledger["opening_balance"]), Decimal("5"))
        self.assertEqual(ledger["rows"], [])


class AllocationTests(BundleBBase):
    def test_receipt_allocations_feed_payment_status(self):
        inv1 = self._post_invoice(qty="2")  # 200
        inv2 = self._post_invoice(qty="3")  # 300
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("350"),
            allocations=[
                {"invoice": inv1["id"], "amount": Decimal("200")},
                {"invoice": inv2["id"], "amount": Decimal("150")},
            ],
        )
        self.assertEqual(receipt.allocations.count(), 2)
        resp = self.client.get(f"/api/retail/invoices/{inv1['id']}/")
        self.assertEqual(resp.data["payment_status"], "paid")
        self.assertEqual(Decimal(resp.data["paid_amount"]), Decimal("200"))
        resp = self.client.get(f"/api/retail/invoices/{inv2['id']}/")
        self.assertEqual(resp.data["payment_status"], "partial")
        self.assertEqual(Decimal(resp.data["paid_amount"]), Decimal("150"))
        self.assertEqual(Decimal(resp.data["remaining_amount"]), Decimal("150"))

    def test_allocation_sum_must_equal_receipt(self):
        inv1 = self._post_invoice(qty="2")
        with self.assertRaises(ValueError):
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=Decimal("200"),
                allocations=[
                    {"invoice": inv1["id"], "amount": Decimal("100")},
                ],
            )

    def test_over_allocation_refused(self):
        inv1 = self._post_invoice(qty="2")  # 200
        with self.assertRaises(ValueError):
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=Decimal("250"),
                allocations=[
                    {"invoice": inv1["id"], "amount": Decimal("250")},
                ],
            )

    def test_unallocated_receipt_still_fifo_display(self):
        inv1 = self._post_invoice(qty="2")  # 200
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("200"),
        )
        resp = self.client.get(f"/api/retail/invoices/{inv1['id']}/")
        self.assertEqual(resp.data["payment_status"], "paid")


class BatchExpiryConflictTests(TrackingTests):
    def test_rereceipt_same_batch_number_different_expiry_refused(self):
        first = self._receive_batch(self.batch_product, "B-100", "10", datetime.date(2026, 12, 31))
        with self.assertRaisesMessage(ValueError, "تاريخ صلاحية"):
            self._receive_batch(self.batch_product, "B-100", "5", datetime.date(2027, 12, 31))
        first.refresh_from_db()
        self.assertEqual(first.quantity, Decimal("10"))
        self.assertEqual(first.expiry_date, datetime.date(2026, 12, 31))
        # نفس الرقم ونفس التاريخ ما زال مقبولًا ويُضاف للتشغيلة.
        again = self._receive_batch(self.batch_product, "B-100", "5", datetime.date(2026, 12, 31))
        self.assertEqual(again.pk, first.pk)
        self.assertEqual(again.quantity, Decimal("15"))
