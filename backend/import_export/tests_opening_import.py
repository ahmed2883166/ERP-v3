"""اختبارات استيراد الأرصدة الافتتاحية من Excel.

المعاينة الإلزامية (حالة كل سطر)، ملف الأخطاء، والحفظ «الكل أو لا شيء»
عبر خدمات النظام — مع منع مضاعفة الأرصدة عند إعادة الرفع.
"""

import json
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from core.clock import today as clock_today
from partners.models import Customer, Supplier
from retail.models import OpeningStock, Product
from warehouses.models import Warehouse

from .tests import make_company, make_user, read_xlsx, xlsx_file

OPENING_BASE = "/api/import_export/opening"

CUSTOMER_HEADERS = ["اسم العميل", "مدين", "دائن", "تاريخ الافتتاح", "ملاحظات"]
CUSTOMER_MAPPING = {"name": 0, "debit": 1, "credit": 2, "date": 3, "notes": 4}

ACCOUNT_HEADERS = ["كود الحساب", "مدين", "دائن", "تاريخ الافتتاح", "ملاحظات"]
ACCOUNT_MAPPING = {"code": 0, "debit": 1, "credit": 2, "date": 3, "notes": 4}

STOCK_HEADERS = ["كود الصنف", "المخزن", "الكمية", "تكلفة الوحدة", "رقم التشغيلة", "تاريخ الافتتاح"]
STOCK_MAPPING = {"sku": 0, "warehouse": 1, "quantity": 2, "unit_cost": 3, "batch_number": 4, "date": 5}


class OpeningImportTestBase(TestCase):
    modules = ()

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company(modules=self.modules)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = clock_today().isoformat()

    # -- نداءات الواجهة -------------------------------------------------
    def preview(self, entity, headers, rows, mapping):
        return self.client.post(
            f"{OPENING_BASE}/preview/",
            {"entity": entity, "file": xlsx_file(headers, rows), "mapping": json.dumps(mapping)},
            format="multipart",
        )

    def run_import(self, entity, headers, rows, mapping, confirm=True, branch=None):
        data = {
            "entity": entity,
            "file": xlsx_file(headers, rows),
            "mapping": json.dumps(mapping),
        }
        if confirm:
            data["confirm"] = "true"
        if branch is not None:
            data["branch"] = str(branch.pk)
        return self.client.post(f"{OPENING_BASE}/import/", data, format="multipart")

    def errors_file(self, entity, headers, rows, mapping):
        return self.client.post(
            f"{OPENING_BASE}/errors-file/",
            {"entity": entity, "file": xlsx_file(headers, rows), "mapping": json.dumps(mapping)},
            format="multipart",
        )

    def make_customer(self, name, opening="0"):
        return Customer.objects.create(company=self.company, name=name, opening_balance=Decimal(opening))


class OpeningEntitiesTests(OpeningImportTestBase):
    def test_entities_list_has_four_types(self):
        res = self.client.get(f"{OPENING_BASE}/entities/")
        self.assertEqual(res.status_code, 200)
        keys = [e["key"] for e in res.data["entities"]]
        self.assertEqual(
            keys,
            [
                "customer_opening_balances",
                "supplier_opening_balances",
                "account_opening_balances",
                "product_opening_stock",
            ],
        )

    def test_template_has_arabic_headers(self):
        res = self.client.get(f"{OPENING_BASE}/template/", {"entity": "customer_opening_balances"})
        self.assertEqual(res.status_code, 200)
        rows = read_xlsx(res.content)
        self.assertEqual(rows[0][:4], ["اسم العميل", "مدين", "دائن", "تاريخ الافتتاح"])

    def test_template_rejects_unknown_entity(self):
        res = self.client.get(f"{OPENING_BASE}/template/", {"entity": "nope"})
        self.assertEqual(res.status_code, 400)


class OpeningPreviewTests(OpeningImportTestBase):
    def test_valid_row_is_ok(self):
        self.make_customer("شركة النور")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["شركة النور", 1000, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["summary"], {"total": 1, "ok": 1, "warning": 0, "error": 0})
        self.assertTrue(res.data["can_import"])

    def test_unknown_account_code_is_row_error_with_column(self):
        res = self.preview(
            "account_opening_balances",
            ACCOUNT_HEADERS,
            [["9999", 500, "", self.today, ""]],
            ACCOUNT_MAPPING,
        )
        self.assertEqual(res.status_code, 200)
        row = res.data["rows"][0]
        self.assertEqual(row["status"], "error")
        self.assertEqual(row["row_no"], 2)
        self.assertEqual(row["messages"][0]["column"], "كود الحساب")
        self.assertIn("غير موجود", row["messages"][0]["message"])
        self.assertFalse(res.data["can_import"])

    def test_debit_and_credit_together_is_error(self):
        self.make_customer("عميل أ")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل أ", 1000, 500, self.today, ""]],
            CUSTOMER_MAPPING,
        )
        row = res.data["rows"][0]
        self.assertEqual(row["status"], "error")
        self.assertIn("مدين ودائن", row["messages"][0]["message"])

    def test_non_numeric_amount_is_error(self):
        self.make_customer("عميل ب")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل ب", "ألف", "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        row = res.data["rows"][0]
        self.assertEqual(row["status"], "error")
        self.assertIn("أرقام فقط", row["messages"][0]["message"])

    def test_date_outside_open_period_is_error(self):
        self.make_customer("عميل ج")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل ج", 500, "", "1990-01-01", ""]],
            CUSTOMER_MAPPING,
        )
        row = res.data["rows"][0]
        self.assertEqual(row["status"], "error")
        self.assertIn("فترة مالية مفتوحة", row["messages"][0]["message"])

    def test_duplicate_partner_in_file_is_error(self):
        self.make_customer("عميل د")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل د", 500, "", self.today, ""], ["عميل د", 700, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.data["rows"][0]["status"], "ok")
        self.assertEqual(res.data["rows"][1]["status"], "error")
        self.assertIn("مكرر", res.data["rows"][1]["messages"][0]["message"])

    def test_existing_opening_balance_blocks_row(self):
        self.make_customer("عميل ه", opening="250")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل ه", 500, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        row = res.data["rows"][0]
        self.assertEqual(row["status"], "error")
        self.assertIn("رصيد افتتاحي بالفعل", row["messages"][0]["message"])

    def test_zero_amount_is_warning_not_error(self):
        self.make_customer("عميل و")
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل و", 0, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.data["rows"][0]["status"], "warning")
        self.assertFalse(res.data["can_import"])  # لا سطر يُحفظ

    def test_missing_required_column_is_rejected(self):
        res = self.preview(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل", 100, "", self.today, ""]],
            {"debit": 1, "credit": 2, "date": 3},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("اسم العميل", res.data["detail"])

    def test_account_balancing_line_uses_3100(self):
        res = self.preview(
            "account_opening_balances",
            ACCOUNT_HEADERS,
            [["1200", 5000, "", self.today, ""], ["1400", 3000, "", self.today, ""]],
            ACCOUNT_MAPPING,
        )
        self.assertEqual(res.data["summary"]["ok"], 2)
        self.assertEqual(res.data["balancing"]["code"], "3100")
        self.assertEqual(res.data["balancing"]["amount"], "8000.00")
        self.assertEqual(res.data["balancing"]["side"], "credit")

    def test_errors_file_contains_status_and_reason(self):
        self.make_customer("عميل ز")
        res = self.errors_file(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل ز", 100, "", self.today, ""], ["مش موجود", 100, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.status_code, 200)
        rows = read_xlsx(res.content)
        self.assertEqual(rows[0][-2:], ["الحالة", "سبب الخطأ"])
        # السطر السليم لا يُدرَج في ملف الأخطاء.
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "مش موجود")
        self.assertEqual(rows[1][-2], "خطأ")
        self.assertIn("لا يوجد العميل", rows[1][-1])


class OpeningImportTests(OpeningImportTestBase):
    def test_import_requires_explicit_confirm(self):
        self.make_customer("عميل 1")
        res = self.run_import(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل 1", 1000, "", self.today, ""]],
            CUSTOMER_MAPPING,
            confirm=False,
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("تأكيد", res.data["detail"])
        self.assertEqual(Customer.objects.get(name="عميل 1").opening_balance, Decimal("0"))

    def test_import_refused_when_any_row_has_error(self):
        self.make_customer("عميل 2")
        res = self.run_import(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [
                ["عميل 2", 1000, "", self.today, ""],
                ["مش موجود", 500, "", self.today, ""],
            ],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("لم يُحفظ شيء", res.data["detail"])
        self.assertEqual(Customer.objects.get(name="عميل 2").opening_balance, Decimal("0"))
        self.assertFalse(JournalEntry.objects.filter(company=self.company).exists())

    def test_customer_import_sets_balance_and_posts_journal(self):
        self.make_customer("عميل 3")
        res = self.run_import(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل 3", 1500, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        customer = Customer.objects.get(name="عميل 3")
        self.assertEqual(customer.opening_balance, Decimal("1500"))
        entry = JournalEntry.objects.get(company=self.company)
        self.assertEqual(entry.source_type, "customer_opening_adjustment")
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = entry.lines.select_related("account")
        debits = {line.account.code: line.debit for line in lines}
        self.assertEqual(debits["1100"], Decimal("1500"))

    def test_supplier_import_uses_supplier_account(self):
        Supplier.objects.create(company=self.company, name="مورد 1", opening_balance=Decimal("0"))
        res = self.run_import(
            "supplier_opening_balances",
            CUSTOMER_HEADERS,
            [["مورد 1", "", 800, self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.status_code, 200, res.data)
        supplier = Supplier.objects.get(name="مورد 1")
        self.assertEqual(supplier.opening_balance, Decimal("800"))
        entry = JournalEntry.objects.get(company=self.company)
        self.assertEqual(entry.source_type, "supplier_opening_adjustment")

    def test_account_import_posts_one_balanced_entry(self):
        res = self.run_import(
            "account_opening_balances",
            ACCOUNT_HEADERS,
            [["1200", 5000, "", self.today, ""], ["1400", 3000, "", self.today, ""]],
            ACCOUNT_MAPPING,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 2)
        entry = JournalEntry.objects.get(company=self.company, source_type="opening_entry")
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        totals = {}
        for line in entry.lines.select_related("account"):
            totals[line.account.code] = (line.debit, line.credit)
        self.assertEqual(totals["3100"], (Decimal("0"), Decimal("8000")))
        self.assertEqual(totals["1200"], (Decimal("5000"), Decimal("0")))

    def test_account_import_blocked_when_opening_entry_exists(self):
        from accounting.opening import post_opening_entry

        equity = ChartOfAccount.objects.get(company=self.company, code="3100")
        stock = ChartOfAccount.objects.get(company=self.company, code="1200")
        post_opening_entry(
            self.company,
            [
                {"account": stock, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": equity, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            clock_today(),
            branch=self.branch,
        )
        res = self.preview(
            "account_opening_balances",
            ACCOUNT_HEADERS,
            [["1200", 5000, "", self.today, ""]],
            ACCOUNT_MAPPING,
        )
        self.assertTrue(res.data["blocking"])
        self.assertEqual(res.data["rows"][0]["status"], "error")
        run = self.run_import(
            "account_opening_balances",
            ACCOUNT_HEADERS,
            [["1200", 5000, "", self.today, ""]],
            ACCOUNT_MAPPING,
        )
        self.assertEqual(run.status_code, 400)
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="opening_entry").count(), 1)

    def test_excluded_account_is_row_error(self):
        res = self.preview(
            "account_opening_balances",
            ACCOUNT_HEADERS,
            [["1100", 500, "", self.today, ""]],
            ACCOUNT_MAPPING,
        )
        self.assertEqual(res.data["rows"][0]["status"], "error")
        self.assertIn("تدفق افتتاحي آخر", res.data["rows"][0]["messages"][0]["message"])

    def test_rollback_when_creation_fails_midway(self):
        """فشل سطر أثناء الإنشاء يتراجع عن الملف كله — لا حفظ جزئي."""
        self.make_customer("عميل 4")
        self.make_customer("عميل 5")
        rows = [["عميل 4", 1000, "", self.today, ""], ["عميل 5", 2000, "", self.today, ""]]
        with mock.patch(
            "import_export.opening._create_partner_row",
            side_effect=[object(), ValueError("فشل متعمد")],
        ):
            res = self.run_import("customer_opening_balances", CUSTOMER_HEADERS, rows, CUSTOMER_MAPPING)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 0)
        self.assertTrue(res.data["rolled_back"])
        self.assertEqual(Customer.objects.get(name="عميل 4").opening_balance, Decimal("0"))
        self.assertFalse(JournalEntry.objects.filter(company=self.company).exists())

    def test_viewer_cannot_import(self):
        viewer = make_user(self.company, self.branch, "viewer-open", "viewer", self.roles)
        self.client.force_authenticate(user=viewer)
        self.make_customer("عميل 6")
        res = self.run_import(
            "customer_opening_balances",
            CUSTOMER_HEADERS,
            [["عميل 6", 1000, "", self.today, ""]],
            CUSTOMER_MAPPING,
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(Customer.objects.get(name="عميل 6").opening_balance, Decimal("0"))


class OpeningStockImportTests(OpeningImportTestBase):
    modules = ("retail",)

    def setUp(self):
        super().setUp()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف افتتاحي",
            sku="SKU-OP-1",
            unit="قطعة",
            purchase_price=Decimal("10"),
            sale_price=Decimal("15"),
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH1", name="المخزن الرئيسي"
        )

    def test_stock_import_creates_opening_stock(self):
        res = self.run_import(
            "product_opening_stock",
            STOCK_HEADERS,
            [["SKU-OP-1", "WH1", 10, 25.5, "", self.today]],
            STOCK_MAPPING,
            branch=self.branch,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        row = OpeningStock.objects.get(company=self.company, product=self.product)
        self.assertEqual(row.quantity, Decimal("10.000"))
        self.assertEqual(row.unit_cost, Decimal("25.5000"))
        self.assertEqual(row.status, OpeningStock.Status.POSTED)
        self.assertTrue(JournalEntry.objects.filter(company=self.company, source_type="opening_stock").exists())

    def test_reimport_does_not_double_stock(self):
        rows = [["SKU-OP-1", "WH1", 10, 25.5, "", self.today]]
        first = self.run_import("product_opening_stock", STOCK_HEADERS, rows, STOCK_MAPPING, branch=self.branch)
        self.assertEqual(first.status_code, 200, first.data)
        second = self.run_import("product_opening_stock", STOCK_HEADERS, rows, STOCK_MAPPING, branch=self.branch)
        self.assertEqual(second.status_code, 400)
        self.assertIn("رصيد افتتاحي مسجل بالفعل", second.data["detail"])
        self.assertEqual(OpeningStock.objects.filter(company=self.company, product=self.product).count(), 1)

    def test_unknown_sku_is_row_error(self):
        res = self.preview(
            "product_opening_stock",
            STOCK_HEADERS,
            [["SKU-NOPE", "WH1", 5, 10, "", self.today]],
            STOCK_MAPPING,
        )
        self.assertEqual(res.data["rows"][0]["status"], "error")
        self.assertIn("غير موجود", res.data["rows"][0]["messages"][0]["message"])

    def test_service_product_is_row_error(self):
        Product.objects.create(
            company=self.company, name="خدمة", sku="SRV-1", unit="خدمة", is_service=True, sale_price=Decimal("100")
        )
        res = self.preview(
            "product_opening_stock",
            STOCK_HEADERS,
            [["SRV-1", "WH1", 5, 10, "", self.today]],
            STOCK_MAPPING,
        )
        self.assertEqual(res.data["rows"][0]["status"], "error")
        self.assertIn("خدمي", res.data["rows"][0]["messages"][0]["message"])
