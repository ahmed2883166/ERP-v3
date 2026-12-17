"""مراجعة 16 ديسمبر — القسم 6، البند 6 (78): إعادة استيراد نفس العميل
كانت تنشئ عميلًا ثانيًا برصيد افتتاحي ثانٍ وقيد 1100 مكرر بلا أي تحذير،
لأن فحص التكرار كان للمنتجات (SKU) والموظفين (code) فقط.
"""

import json
from decimal import Decimal

from accounting.services import effective_journal_lines
from import_export.tests import ImportExportTestBase, xlsx_file
from partners.models import Customer, Supplier


class PartnerImportDedupeTests(ImportExportTestBase):
    def _upload(self, entity, headers, rows, mapping):
        data = {"entity": entity, "file": xlsx_file(headers, rows), "mapping": json.dumps(mapping)}
        return self.client.post("/api/import_export/import/", data, format="multipart")

    def test_reimporting_the_same_customer_is_refused(self):
        headers = ["الاسم", "الرقم الضريبي", "الرصيد الافتتاحي"]
        mapping = {"name": 0, "tax_number": 1, "opening_balance": 2}
        first = self._upload("customers", headers, [["شركة النور", "310-555", 10000]], mapping)
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["created"], 1)

        second = self._upload("customers", headers, [["شركة النور", "310-555", 10000]], mapping)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(second.data["created"], 0)
        self.assertTrue(second.data["errors"])
        self.assertEqual(Customer.objects.filter(company=self.company, name="شركة النور").count(), 1)
        # القيد الافتتاحي لم يتضاعف: 1100 مرة واحدة فقط.
        opening_lines = effective_journal_lines(self.company).filter(account__code="1100")
        self.assertEqual(opening_lines.count(), 1)

    def test_same_tax_number_with_another_name_is_refused(self):
        Customer.objects.create(company=self.company, name="اسم قديم", tax_number="310-777")
        res = self._upload(
            "customers",
            ["الاسم", "الرقم الضريبي"],
            [["اسم جديد", "310-777"]],
            {"name": 0, "tax_number": 1},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 0)
        self.assertFalse(Customer.objects.filter(company=self.company, name="اسم جديد").exists())

    def test_duplicate_supplier_inside_the_same_file_is_refused(self):
        res = self._upload(
            "suppliers",
            ["الاسم", "الرصيد الافتتاحي"],
            [["مورد واحد", 500], ["مورد واحد", 500]],
            {"name": 0, "opening_balance": 1},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(Supplier.objects.filter(company=self.company, name="مورد واحد").count(), 1)


class PartnerExportMoneyMaskingTests(ImportExportTestBase):
    """تصدير الشريك كامل الصفوف، والأرقام المالية وحدها تُخفى لمستخدم الفرع."""

    def setUp(self):
        super().setUp()
        Customer.objects.create(
            company=self.company, name="عميل برصيد", opening_balance=Decimal("7000"), credit_limit=Decimal("9000")
        )

    def _export_rows(self):
        from import_export.services import _export_rows

        headers, rows = _export_rows(
            "customers",
            self.company,
            branch=self.branch,
            hide_partner_money=True,
        )
        return headers, rows

    def test_branch_user_gets_rows_with_empty_money_columns(self):
        headers, rows = self._export_rows()
        self.assertEqual(len(rows), 1)
        row = dict(zip(headers, rows[0], strict=False))
        self.assertEqual(row["اسم العميل"], "عميل برصيد")
        self.assertEqual(row["الرصيد الافتتاحي (مدين)"], "")
        self.assertEqual(row["حد الائتمان"], "")

    def test_company_wide_user_gets_the_money_columns(self):
        from import_export.services import _export_rows

        headers, rows = _export_rows("customers", self.company, hide_partner_money=False)
        row = dict(zip(headers, rows[0], strict=False))
        self.assertEqual(str(row["الرصيد الافتتاحي (مدين)"]), "7000.00")
        self.assertEqual(str(row["حد الائتمان"]), "9000.00")
