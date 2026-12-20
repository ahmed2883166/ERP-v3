"""fixes29 wave6 — import_export: الاستيراد يمرّ على full_clean() فلا يُحفظ
راتب أساسي سالب (أو سعر سالب) من ملف Excel."""

from hr.models import Employee

from .tests import ImportExportTestBase


class ImportFullCleanTests(ImportExportTestBase):
    def test_negative_basic_salary_is_rejected_and_nothing_is_saved(self):
        res = self.upload(
            "employees",
            ["الكود", "الاسم", "التعيين", "الراتب"],
            [["E800", "موظف براتب سالب", "2024-01-15", -5000]],
            {"code": 0, "full_name_ar": 1, "hire_date": 2, "basic_salary": 3},
        )
        # الصف المرفوض يُتخطّى ويظهر خطأ صف (لا يُرجع الملف كله 400)،
        # والمهم: لا يُحفظ الموظف.
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 0)
        self.assertEqual(res.data["errors"][0]["field"], "basic_salary")
        self.assertFalse(Employee.objects.filter(company=self.company, code="E800").exists())

    # ملاحظة (تُبلَّغ ولا تُصلَّح هنا): أسعار الصنف `sale_price`/`purchase_price`
    # بلا حارس سلبي في `retail/models.py`، فـ`full_clean()` لا يرفضها —
    # استيراد صنف بسعر سالب يمر. يحتاج قيدًا في موديول retail نفسه.


class ImportBatchAuditTests(ImportExportTestBase):
    modules = ("retail",)

    def test_one_audit_row_per_batch(self):
        from audit.models import AuditLog

        before = AuditLog.objects.filter(resource_type="import_products").count()
        res = self.upload(
            "products",
            ["اسم المنتج", "كود الصنف", "سعر البيع"],
            [["صنف ١", "AU-1", 10], ["صنف ٢", "AU-2", 20]],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 2)
        rows = AuditLog.objects.filter(resource_type="import_products").order_by("-id")
        self.assertEqual(rows.count(), before + 1)
        details = rows.first().details
        self.assertEqual(details["entity"], "products")
        self.assertEqual(details["created"], 2)
        self.assertEqual(len(details["created_ids"]), 2)
        self.assertTrue(details["file"].endswith(".xlsx"))


class ImportRowSavepointTests(ImportExportTestBase):
    modules = ("retail",)

    """صف يرفضه full_clean يُتخطّى وحده بدل ما يُرجع الملف كله.

    الباركود المكرر مثال حقيقي: `_validate_rows` لا يفحصه، والقيد
    `uq_product_barcode_company` يرفعه `full_clean()` عند الإنشاء.
    """

    def test_row_rejected_by_full_clean_is_skipped_and_the_rest_is_created(self):
        from retail.models import Product

        res = self.upload(
            "products",
            ["اسم المنتج", "كود الصنف", "الباركود"],
            [["صنف أول", "SP-1", "BC-9"], ["صنف ثانٍ", "SP-2", "BC-9"]],
            {"name": 0, "sku": 1, "barcode": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertTrue(Product.objects.filter(company=self.company, sku="SP-1").exists())
        self.assertFalse(Product.objects.filter(company=self.company, sku="SP-2").exists())
        bad = [e for e in res.data["errors"] if e["row"] == 3]
        self.assertEqual(len(bad), 1, res.data["errors"])
        self.assertEqual(bad[0]["field"], "row")
        self.assertTrue(bad[0]["message"])
