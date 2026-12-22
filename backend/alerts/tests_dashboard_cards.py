"""اختبارات بطاقات تنبيهات لوحة التحكم — أعداد مجمّعة بلا حلقة على السجلات.

المطلوب في التذكرة: عدد + لينك للشاشة المفلترة لكل تنبيه، بلا بطاقة
صفرية، وترتيب بالأهم، وبطاقة لا تظهر لمن لا يملك صلاحية شاشتها، واللوحة
تفتح في زمن ثابت على ٥٠٠٠ صنف و٢٠٠٠ فاتورة (يُقاس بعدد الاستعلامات هنا،
فالتوقيت على ماكينة CI متغيّر).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from alerts.services import dashboard_alert_cards
from backup.models import CompanyBackup
from cheques.models import Cheque
from partners.models import Supplier
from partners.services import create_customer_with_opening
from purchasing.models import PurchaseInvoice
from retail.models import Product, SalesInvoice, Stock, StockMovement
from warehouses.models import Warehouse

from .tests import make_company


class DashboardCardsTestBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date(2026, 12, 20)
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH1", name="المخزن الرئيسي"
        )

    def cards(self, today=None, allowed=None):
        data = dashboard_alert_cards(self.company, branch=self.branch, today=today or self.today, allowed=allowed)
        return {c["key"]: c for c in data["cards"]}, data

    def product(self, sku, reorder="0"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            unit="قطعة",
            purchase_price=Decimal("10"),
            sale_price=Decimal("15"),
            reorder_level=Decimal(reorder),
        )

    def cheque(self, number, due_date, status=Cheque.Status.PENDING):
        return Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=due_date,
            status=status,
        )


class CardCountsTests(DashboardCardsTestBase):
    def test_fresh_company_only_shows_missing_backup(self):
        cards, data = self.cards()
        self.assertEqual(list(cards), ["backup_missing"])
        self.assertEqual(data["total"], 1)

    def test_cheques_overdue_and_due_soon(self):
        self.cheque("1", self.today - datetime.timedelta(days=3))
        self.cheque("2", self.today - datetime.timedelta(days=1))
        self.cheque("3", self.today + datetime.timedelta(days=2))
        cards, _ = self.cards()
        self.assertEqual(cards["cheques_overdue"]["count"], 2)
        self.assertEqual(cards["cheques_due_soon"]["count"], 1)
        self.assertEqual(cards["cheques_overdue"]["severity"], "danger")
        self.assertEqual(cards["cheques_overdue"]["link"], "/cheques?due=overdue")

    def test_zero_cards_are_hidden(self):
        self.cheque("1", self.today + datetime.timedelta(days=30))
        cards, _ = self.cards()
        self.assertNotIn("cheques_overdue", cards)
        self.assertNotIn("cheques_due_soon", cards)

    def test_low_stock_counts_only_below_reorder(self):
        low = self.product("P1", reorder="5")
        fine = self.product("P2", reorder="5")
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=self.warehouse, product=low, quantity=Decimal("2")
        )
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=self.warehouse, product=fine, quantity=Decimal("50")
        )
        cards, _ = self.cards()
        self.assertEqual(cards["low_stock"]["count"], 1)

    def test_slow_moving_requires_stock_and_no_recent_movement(self):
        slow = self.product("S1")
        moving = self.product("S2")
        for p in (slow, moving):
            Stock.objects.create(
                company=self.company, branch=self.branch, warehouse=self.warehouse, product=p, quantity=Decimal("4")
            )
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=moving,
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
            quantity=Decimal("4"),
            movement_date=self.today - datetime.timedelta(days=10),
        )
        cards, _ = self.cards()
        self.assertEqual(cards["slow_moving_stock"]["count"], 1)

    def test_overdue_sales_invoice_counted(self):
        customer = create_customer_with_opening(company=self.company, name="عميل لوحة", opening_balance=Decimal("0"))
        SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            warehouse=self.warehouse,
            invoice_date=self.today - datetime.timedelta(days=40),
            due_date=self.today - datetime.timedelta(days=10),
            status=SalesInvoice.Status.POSTED,
            total=Decimal("1000"),
        )
        # فاتورة لم تستحق بعد لا تُحتسب.
        SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            warehouse=self.warehouse,
            invoice_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            status=SalesInvoice.Status.POSTED,
            total=Decimal("500"),
        )
        cards, _ = self.cards()
        self.assertEqual(cards["sales_invoices_overdue"]["count"], 1)

    def test_overdue_purchase_invoice_counted(self):
        supplier = Supplier.objects.create(company=self.company, name="مورد لوحة")
        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today - datetime.timedelta(days=30),
            due_date=self.today - datetime.timedelta(days=5),
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("700"),
        )
        cards, _ = self.cards()
        self.assertEqual(cards["purchase_invoices_overdue"]["count"], 1)

    def test_stale_backup_card(self):
        backup = CompanyBackup.objects.create(company=self.company, filename="b.zip", status=CompanyBackup.STATUS_OK)
        old = timezone.make_aware(
            datetime.datetime.combine(self.today - datetime.timedelta(days=10), datetime.time(9, 0))
        )
        CompanyBackup.objects.filter(pk=backup.pk).update(created_at=old)
        cards, _ = self.cards()
        self.assertNotIn("backup_missing", cards)
        self.assertEqual(cards["backup_stale"]["count"], 1)
        self.assertEqual(cards["backup_stale"]["severity"], "warning")

    def test_danger_before_warning(self):
        self.cheque("1", self.today - datetime.timedelta(days=2))
        self.product("P9", reorder="5")
        _, data = self.cards()
        severities = [c["severity"] for c in data["cards"]]
        self.assertEqual(severities, sorted(severities, key=lambda s: 0 if s == "danger" else 1))


class CardPermissionTests(DashboardCardsTestBase):
    def test_cards_without_screen_permission_are_hidden(self):
        self.cheque("1", self.today - datetime.timedelta(days=2))
        cards, _ = self.cards(allowed=lambda module, action: module not in ("cheques", "backup"))
        self.assertNotIn("cheques_overdue", cards)
        self.assertNotIn("backup_missing", cards)

    def test_api_returns_only_permitted_cards(self):
        self.cheque("1", self.today - datetime.timedelta(days=2))
        res = self.client.get("/api/alerts/dashboard-cards/")
        self.assertEqual(res.status_code, 200)
        keys = {c["key"] for c in res.data["cards"]}
        # المدير يملك صلاحيات الشاشات كلها.
        self.assertIn("cheques_overdue", keys)
        self.assertIn("backup_missing", keys)


class CardPerformanceTests(DashboardCardsTestBase):
    def test_query_count_is_constant_with_large_data(self):
        """٥٠٠٠ صنف و٢٠٠٠ فاتورة: عدد الاستعلامات ثابت (بلا N+1)."""
        products = [
            Product(
                company=self.company,
                name=f"صنف {i}",
                sku=f"SKU-{i}",
                unit="قطعة",
                purchase_price=Decimal("10"),
                sale_price=Decimal("15"),
                reorder_level=Decimal("5"),
            )
            for i in range(5000)
        ]
        Product.objects.bulk_create(products, batch_size=1000)
        customer = create_customer_with_opening(company=self.company, name="عميل ضخم", opening_balance=Decimal("0"))
        invoices = [
            SalesInvoice(
                company=self.company,
                branch=self.branch,
                customer=customer,
                warehouse=self.warehouse,
                invoice_date=self.today - datetime.timedelta(days=60),
                due_date=self.today - datetime.timedelta(days=30),
                status=SalesInvoice.Status.POSTED,
                total=Decimal("100"),
            )
            for _ in range(2000)
        ]
        SalesInvoice.objects.bulk_create(invoices, batch_size=500)

        # ٦ استعلامات فقط للبطاقات كلها (شيكات، فاتورتا البيع والشراء،
        # مخزون، بلا حركة، نسخ) — ثابتة مهما كبر عدد السجلات، فأي N+1
        # يظهر فورًا كفشل في هذا الاختبار.
        with self.assertNumQueries(6):
            data = dashboard_alert_cards(self.company, branch=self.branch, today=self.today)
        cards = {c["key"]: c for c in data["cards"]}
        self.assertEqual(cards["sales_invoices_overdue"]["count"], 2000)
        self.assertEqual(cards["low_stock"]["count"], 5000)
