"""اختبارات استيراد وتصدير Excel: المطابقة (10 أعمدة ← 5)، المعاينة،
تقرير الأخطاء لكل صف، التصدير والقوالب، والصلاحيات.

كل الأرقام والقيم محسوبة يدويًا؛ ملفات Excel تُبنى في الذاكرة بـ openpyxl
(لا ملفات ثنائية ملتزَم بها).
"""

import io
import json
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Department, Employee, JobPosition
from import_export.services import ENTITY_DEFS
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.models import Permission, Role
from permissions.services import assign_role, seed_default_roles
from retail.models import Category, Product
from accounting.services import seed_default_chart
from hr.services import seed_company_hr_defaults


def make_company(username="admin", modules=()):
    """شركة تستات الاستيراد/التصدير.

    `modules` أنشطة تُفعَّل صراحة (مثل `("retail",)`). الافتراضي **بلا
    أنشطة**: شركة على النواة وحدها. كان تفعيل retail ضمنيًا في كل شركة
    يجعل بوابة الموديول (M-030) بلا معنى في التستات — فالتست اللي بيمسّ
    أصنافًا يقول بنفسه إنه في شركة فيها retail، والبوابة تفضل مقيسة.
    """
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    for module_code in modules:
        activate_activity(company, module_code)
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=username, password="x123456", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_user(company, branch, username, role_name, roles):
    user = User.objects.create_user(
        username=username, password="x123456", role=User.Role.HR, company=company, branch=branch
    )
    assign_role(user, roles[role_name], company, branch)
    return user


def xlsx_file(headers, rows, name="test.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(
        name, buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


def read_xlsx(content):
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    return [list(r) for r in ws.iter_rows(values_only=True)]


PRODUCT_HEADERS_10 = [
    "اسم المنتج",
    "كود الصنف",
    "التصنيف",
    "الوحدة",
    "سعر الشراء",
    "سعر البيع",
    "نسبة الضريبة %",
    "الباركود",
    "حد إعادة الطلب",
    "ملاحظات زيادة",
]


class ImportExportTestBase(TestCase):
    # الأنشطة المفعّلة في شركة التست — كلاس بيشتغل على أصناف/مخزون يعلن
    # `modules = ("retail",)` بنفسه؛ الافتراضي بلا أنشطة.
    modules = ()

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company(modules=self.modules)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def upload(self, entity, headers, rows, mapping=None):
        data = {"entity": entity, "file": xlsx_file(headers, rows)}
        if mapping is not None:
            data["mapping"] = json.dumps(mapping)
        return self.client.post("/api/import_export/import/", data, format="multipart")

    def preview(self, entity, headers, rows, mapping):
        data = {"entity": entity, "file": xlsx_file(headers, rows), "mapping": json.dumps(mapping)}
        return self.client.post("/api/import_export/preview/", data, format="multipart")


class CoreActivationTests(ImportExportTestBase):
    def test_core_activation_does_not_drag_retail(self):
        """تفعيل النواة لا يسحب نشاط التجزئة — الاعتمادات نواة فقط
        (انحدار: نفس خطأ التقارير في المرحلة 7 مع retail/purchasing)."""
        from modules.models import CompanyModule

        active = set(
            CompanyModule.objects.filter(company=self.company, is_active=True).values_list("module__code", flat=True)
        )
        self.assertIn("import_export", active)
        self.assertNotIn("retail", active)
        self.assertNotIn("purchasing", active)


class EntitiesTests(ImportExportTestBase):
    def test_entities_list(self):
        res = self.client.get("/api/import_export/entities/")
        self.assertEqual(res.status_code, 200)
        keys = [e["key"] for e in res.data["entities"]]
        # كيانا تصدير الفواتير أُضيفا بعد كتابة التست (استيراد/تصدير
        # الفواتير) — القائمة تُثبت التوسّع المقصود لا القديم.
        self.assertEqual(
            keys,
            [
                "products",
                "customers",
                "suppliers",
                "journal_entries",
                "employees",
                "sales_invoices",
                "purchase_invoices",
            ],
        )
        products = res.data["entities"][0]
        required = [f["key"] for f in products["fields"] if f["required"]]
        self.assertEqual(required, ["name", "sku"])

    def test_upload_detects_columns(self):
        res = self.client.post(
            "/api/import_export/upload/",
            {
                "entity": "products",
                "file": xlsx_file(
                    PRODUCT_HEADERS_10,
                    [
                        ["قلم", "P001", "قرطاسية", "قطعة", 2, 5, 14, "", 10, "x"],
                        ["دفتر", "P002", "قرطاسية", "قطعة", 3, 7, 14, "", 5, "y"],
                    ],
                ),
            },
            format="multipart",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data["columns"]), 10)
        self.assertEqual(res.data["columns"][0]["header"], "اسم المنتج")
        self.assertEqual(res.data["total_rows"], 2)
        self.assertEqual(len(res.data["sample_rows"]), 2)

    def test_upload_rejects_non_xlsx(self):
        res = self.client.post(
            "/api/import_export/upload/",
            {
                "entity": "products",
                "file": SimpleUploadedFile("test.txt", b"hello", content_type="text/plain"),
            },
            format="multipart",
        )
        self.assertEqual(res.status_code, 400)

    def test_upload_rejects_unknown_entity(self):
        res = self.client.post(
            "/api/import_export/upload/",
            {
                "entity": "nope",
                "file": xlsx_file(["a"], [["x"]]),
            },
            format="multipart",
        )
        self.assertEqual(res.status_code, 400)


class ProductsImportTests(ImportExportTestBase):
    modules = ("retail",)

    def test_ten_columns_map_five_extra_ignored(self):
        """ملف من 10 أعمدة — نطابق 5 فقط والباقي يُتجاهل تمامًا."""
        mapping = {"name": 0, "sku": 1, "category": 2, "sale_price": 5, "purchase_price": 4}
        res = self.upload(
            "products",
            PRODUCT_HEADERS_10,
            [
                ["قلم", "P001", "قرطاسية", "قطعة", 2, 5, 14, "BAR1", 10, "تجاهلني"],
                ["دفتر", "P002", "قرطاسية", "قطعة", 3, 7, 14, "BAR2", 5, "تجاهلني"],
            ],
            mapping,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 2)
        self.assertEqual(res.data["skipped"], 0)
        self.assertEqual(res.data["errors"], [])
        pen = Product.objects.get(company=self.company, sku="P001")
        self.assertEqual(pen.name, "قلم")
        self.assertEqual(str(pen.sale_price), "5.00")
        self.assertEqual(str(pen.purchase_price), "2.00")
        self.assertEqual(pen.unit, "قطعة")  # افتراضي — العمود 3 لم يُطابَق
        self.assertIsNone(pen.barcode)  # العمود 7 لم يُطابَق
        self.assertEqual(pen.tax_rate, 0)  # العمود 6 لم يُطابَق
        self.assertTrue(Category.objects.filter(company=self.company, name="قرطاسية").exists())

    def test_required_field_missing_row_reported_others_import(self):
        mapping = {"name": 0, "sku": 1, "sale_price": 2}
        res = self.upload(
            "products",
            ["الاسم", "الكود", "السعر"],
            [
                ["قلم", "P001", 5],
                ["دفتر", "", 7],  # صف Excel رقم 3 — بلا كود
                ["مسطرة", "P003", 4],
            ],
            mapping,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["created"], 2)
        self.assertEqual(res.data["skipped"], 1)
        self.assertEqual(len(res.data["errors"]), 1)
        err = res.data["errors"][0]
        self.assertEqual(err["row"], 3)
        self.assertEqual(err["field"], "sku")
        self.assertIn("مطلوب", err["message"])
        self.assertTrue(Product.objects.filter(company=self.company, sku="P003").exists())

    def test_bad_decimal_row_rejected_with_row_number(self):
        mapping = {"name": 0, "sku": 1, "sale_price": 2}
        res = self.upload(
            "products",
            ["الاسم", "الكود", "السعر"],
            [
                ["قلم", "P001", "مش رقم"],  # صف Excel رقم 2
                ["دفتر", "P002", 7],
            ],
            mapping,
        )
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(res.data["skipped"], 1)
        err = res.data["errors"][0]
        self.assertEqual(err["row"], 2)
        self.assertEqual(err["field"], "sale_price")

    def test_duplicate_sku_in_file_and_in_db(self):
        mapping = {"name": 0, "sku": 1}
        Product.objects.create(company=self.company, name="قديم", sku="P009")
        res = self.upload(
            "products",
            ["الاسم", "الكود"],
            [
                ["جديد", "P009"],  # موجود في قاعدة البيانات — صف 2
                ["أول", "P010"],  # صف 3
                ["ثانٍ", "P010"],  # مكرر داخل الملف — صف 4
            ],
            mapping,
        )
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(res.data["skipped"], 2)
        self.assertEqual([e["row"] for e in res.data["errors"]], [2, 4])

    def test_required_mapping_missing_is_400_before_import(self):
        res = self.upload(
            "products",
            ["الاسم", "الكود"],
            [
                ["قلم", "P001"],
            ],
            {"name": 0},
        )  # بلا كود الصنف (مطلوب)
        self.assertEqual(res.status_code, 400)
        self.assertIn("كود الصنف", res.data["detail"])
        self.assertEqual(Product.objects.filter(company=self.company).count(), 0)

    def test_preview_creates_nothing(self):
        mapping = {"name": 0, "sku": 1, "sale_price": 2}
        res = self.preview(
            "products",
            ["الاسم", "الكود", "السعر"],
            [
                ["قلم", "P001", 5],
                ["دفتر", "", 7],
            ],
            mapping,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["total_rows"], 2)
        self.assertEqual(res.data["valid_rows"], 1)
        self.assertEqual(res.data["invalid_rows"], 1)
        self.assertEqual(len(res.data["preview"]), 1)
        self.assertEqual(res.data["errors"][0]["row"], 3)
        self.assertEqual(Product.objects.filter(company=self.company).count(), 0)


class PartnersImportTests(ImportExportTestBase):
    def test_customers_import(self):
        mapping = {"name": 0, "phone": 1, "credit_limit": 2, "tax_number": 3}
        res = self.upload(
            "customers",
            ["الاسم", "الهاتف", "الائتمان", "ضريبي"],
            [
                ["أحمد", "01001112222", 5000, "TAX1"],
                ["محمد", "", 0, ""],
            ],
            mapping,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 2)
        c = Customer.objects.get(company=self.company, name="أحمد")
        self.assertEqual(c.phone, "01001112222")
        self.assertEqual(str(c.credit_limit), "5000.00")

    def test_customers_import_with_opening_balance_posts_journal(self):
        """استيراد عميل برصيد افتتاحي يرحّل قيدًا (1100 مقابل 3100) —
        الإنشاء المباشر بلا قيد كان يفصل دفتر العميل عن الأستاذ العام."""
        from accounting.services import effective_journal_lines

        mapping = {"name": 0, "opening_balance": 1}
        res = self.upload(
            "customers",
            ["الاسم", "الرصيد الافتتاحي"],
            [["أحمد", 5000]],
            mapping,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        c = Customer.objects.get(company=self.company, name="أحمد")
        self.assertEqual(c.opening_balance, Decimal("5000"))
        lines = effective_journal_lines(self.company).filter(account__code="1100")
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        self.assertEqual(debit - credit, Decimal("5000"))

    def test_suppliers_import(self):
        res = self.upload(
            "suppliers",
            ["الاسم", "الهاتف"],
            [
                ["مورد 1", "0222333444"],
            ],
            {"name": 0, "phone": 1},
        )
        self.assertEqual(res.data["created"], 1)


class ImportAtomicityTests(ImportExportTestBase):
    modules = ("retail",)

    """قيمة خارج حدود العمود المالي لا تُنتج 500 ولا تترك صفوفًا محفوظة (SM-06).

    قبل الإصلاح: خلية 1e20 كانت تمرّ من التحقق ثم ترفع DataError من قاعدة
    البيانات فترجع 500، والصفوف السابقة في الملف تبقى محفوظة.
    """

    def _products(self):
        return Product.objects.filter(company=self.company).count()

    def test_huge_decimal_is_row_error_not_500(self):
        res = self.upload(
            "products",
            ["الاسم", "الكود", "سعر البيع"],
            [
                ["قلم", "P001", 5],
                ["دفتر", "P002", 1e20],
            ],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(res.data["skipped"], 1)
        self.assertEqual(res.data["errors"][0]["row"], 3)
        self.assertEqual(res.data["errors"][0]["field"], "sale_price")
        self.assertIn("خارج الحد", res.data["errors"][0]["message"])
        self.assertTrue(Product.objects.filter(company=self.company, sku="P001").exists())
        self.assertFalse(Product.objects.filter(company=self.company, sku="P002").exists())

    def test_preview_reports_huge_decimal_as_invalid(self):
        res = self.preview(
            "products",
            ["الاسم", "الكود", "سعر البيع"],
            [["قلم", "P001", 1e20]],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["valid_rows"], 0)
        self.assertEqual(res.data["invalid_rows"], 1)
        self.assertIn("خارج الحد", res.data["errors"][0]["message"])
        self.assertEqual(self._products(), 0)

    def test_largest_allowed_decimal_still_imports(self):
        """الحد لا يمنع مبالغ كبيرة مشروعة (999,999,999,999.99)."""
        res = self.upload(
            "products",
            ["الاسم", "الكود", "سعر البيع"],
            [["أصل", "P100", 999999999999.99]],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(str(Product.objects.get(company=self.company, sku="P100").sale_price), "999999999999.99")

    def test_database_error_returns_clean_400_and_rolls_back_whole_file(self):
        """خطأ من قاعدة البيانات في الصف الثاني يتراجع عن الأول أيضًا."""
        from unittest.mock import patch

        from django.db import DataError

        from import_export.services import _create_row as real_create_row

        def flaky(entity_key, company, values, **kwargs):
            if values["name"] == "ثانٍ":
                raise DataError("value too long for type character varying(10)")
            return real_create_row(entity_key, company, values, **kwargs)

        with patch("import_export.services._create_row", side_effect=flaky):
            res = self.upload(
                "products",
                ["الاسم", "الكود"],
                [["أول", "P001"], ["ثانٍ", "P002"]],
                {"name": 0, "sku": 1},
            )
        self.assertEqual(res.status_code, 400, res.data)
        self.assertIn("تعذّر حفظ البيانات", res.data["detail"])
        # الصف الأول كان سيُحفظ قبل الإصلاح؛ الآن الملف كله لم يُستورد.
        self.assertEqual(self._products(), 0)

    def test_two_rows_one_bad_value_leaves_only_valid_row(self):
        """صفّان: أحدهما بقيمة خارج الحد — يُنشأ الصالح ويُرفض الفاسد."""
        res = self.upload(
            "products",
            ["الاسم", "الكود", "سعر الشراء"],
            [["أول", "P001", 10], ["ثانٍ", "P002", "1e20"]],
            {"name": 0, "sku": 1, "purchase_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(res.data["skipped"], 1)
        self.assertEqual(self._products(), 1)


class PartnersImportPermissionTests(ImportExportTestBase):
    """استيراد العملاء والموردين يرحّل قيد رصيد افتتاحي — فلا يكفي
    import_export:create (SM-02).

    قبل الإصلاح: دور الموارد البشرية (import_export:create بلا
    accounting:create ولا partners:create) كان يستورد عميلًا برصيد
    افتتاحي فيزيد عدد القيود من 0 إلى 1.
    """

    def _journal_1100_net(self):
        from accounting.services import effective_journal_lines

        lines = effective_journal_lines(self.company).filter(account__code="1100")
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _journal_count(self):
        from accounting.models import JournalEntry

        return JournalEntry.objects.filter(company=self.company).count()

    def test_hr_cannot_import_customers_with_opening_balance(self):
        hr = make_user(self.company, self.branch, "hr1", "hr", self.roles)
        self.client.force_authenticate(user=hr)
        res = self.upload(
            "customers",
            ["الاسم", "الرصيد الافتتاحي"],
            [["أحمد", 5000]],
            {"name": 0, "opening_balance": 1},
        )
        self.assertEqual(res.status_code, 403, res.data)
        self.assertIn("partners:create", res.data["detail"])
        self.assertIn("accounting:create", res.data["detail"])
        self.assertEqual(Customer.objects.filter(company=self.company).count(), 0)
        self.assertEqual(self._journal_count(), 0)
        self.assertEqual(self._journal_1100_net(), Decimal("0"))

    def test_hr_cannot_import_suppliers(self):
        from partners.models import Supplier

        hr = make_user(self.company, self.branch, "hr2", "hr", self.roles)
        self.client.force_authenticate(user=hr)
        res = self.upload("suppliers", ["الاسم"], [["مورد 1"]], {"name": 0})
        self.assertEqual(res.status_code, 403, res.data)
        self.assertEqual(Supplier.objects.filter(company=self.company).count(), 0)
        self.assertEqual(self._journal_count(), 0)

    def test_partners_create_without_accounting_create_is_denied(self):
        """partners:create وحدها لا تكفي — القيد محاسبي أيضًا."""
        role = make_role(
            self.company,
            "partner_clerk",
            "مسؤول شركاء",
            [("import_export", "view"), ("import_export", "create"), ("partners", "view"), ("partners", "create")],
        )
        user = User.objects.create_user(
            username="clerk1", password="x123456", role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company)
        self.client.force_authenticate(user=user)
        res = self.upload(
            "customers",
            ["الاسم", "الرصيد الافتتاحي"],
            [["أحمد", 5000]],
            {"name": 0, "opening_balance": 1},
        )
        self.assertEqual(res.status_code, 403, res.data)
        self.assertIn("accounting:create", res.data["detail"])
        self.assertEqual(Customer.objects.filter(company=self.company).count(), 0)
        self.assertEqual(self._journal_count(), 0)

    def test_both_permissions_import_customer_and_post_journal(self):
        role = make_role(
            self.company,
            "partner_accountant",
            "محاسب شركاء",
            [
                ("import_export", "view"),
                ("import_export", "create"),
                ("partners", "view"),
                ("partners", "create"),
                ("accounting", "view"),
                ("accounting", "create"),
            ],
        )
        user = User.objects.create_user(
            username="acct1", password="x123456", role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company)
        self.client.force_authenticate(user=user)
        res = self.upload(
            "customers",
            ["الاسم", "الرصيد الافتتاحي"],
            [["أحمد", 5000]],
            {"name": 0, "opening_balance": 1},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(self._journal_count(), 1)
        self.assertEqual(self._journal_1100_net(), Decimal("5000"))

    def test_import_permission_map(self):
        from import_export.services import entity_import_permissions

        both = (("partners", "create"), ("accounting", "create"))
        self.assertEqual(entity_import_permissions("customers"), both)
        self.assertEqual(entity_import_permissions("suppliers"), both)
        self.assertEqual(entity_import_permissions("products"), (("retail", "create"),))
        self.assertEqual(entity_import_permissions("employees"), (("hr", "create"),))


class EntityImportOwnershipTests(ImportExportTestBase):
    modules = ("retail",)

    """استيراد كل كيان يتطلب صلاحية الموديول الذي ينشئ فيه.

    دور المبيعات يملك import_export:create بلا hr:create، وكان يستورد
    موظفين برواتبهم. ودور المحاسب يملك import_export:create بلا
    retail:create، وكان يستورد أصنافًا بأسعارها.
    """

    def test_sales_cannot_import_employees(self):
        sales = make_user(self.company, self.branch, "sales3", "sales", self.roles)
        self.client.force_authenticate(user=sales)
        res = self.upload(
            "employees",
            ["الكود", "الاسم", "التعيين"],
            [["E900", "موظف مبيعات", "2024-01-15"]],
            {"code": 0, "full_name_ar": 1, "hire_date": 2},
        )
        self.assertEqual(res.status_code, 403, res.data)
        self.assertIn("hr:create", res.data["detail"])
        self.assertEqual(Employee.objects.filter(company=self.company).count(), 0)

    def test_accountant_cannot_import_products(self):
        """المحاسب يملك retail:view وretail:approve — لا retail:create."""
        accountant = make_user(self.company, self.branch, "acct2", "accountant", self.roles)
        self.client.force_authenticate(user=accountant)
        res = self.upload(
            "products",
            ["الاسم", "الكود", "سعر البيع"],
            [["قلم", "P900", 5]],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 403, res.data)
        self.assertIn("retail:create", res.data["detail"])
        self.assertEqual(Product.objects.filter(company=self.company).count(), 0)
        self.assertEqual(Category.objects.filter(company=self.company).count(), 0)

    def test_sales_can_still_import_products(self):
        sales = make_user(self.company, self.branch, "sales4", "sales", self.roles)
        self.client.force_authenticate(user=sales)
        res = self.upload(
            "products",
            ["الاسم", "الكود", "سعر البيع"],
            [["قلم", "P901", 5]],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertTrue(Product.objects.filter(company=self.company, sku="P901").exists())

    def test_hr_can_still_import_employees(self):
        hr = make_user(self.company, self.branch, "hr3", "hr", self.roles)
        self.client.force_authenticate(user=hr)
        res = self.upload(
            "employees",
            ["الكود", "الاسم", "التعيين"],
            [["E901", "موظف جديد", "2024-01-15"]],
            {"code": 0, "full_name_ar": 1, "hire_date": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertTrue(Employee.objects.filter(company=self.company, code="E901").exists())


class EmployeesImportTests(ImportExportTestBase):
    def setUp(self):
        super().setUp()
        self.dept = Department.objects.create(company=self.company, code="D1", name_ar="المبيعات", branch=self.branch)
        self.pos = JobPosition.objects.create(
            company=self.company, code="J1", name_ar="مندوب مبيعات", department=self.dept
        )

    def test_employees_import_resolves_department_and_position(self):
        mapping = {"code": 0, "full_name_ar": 1, "department": 2, "position": 3, "hire_date": 4, "basic_salary": 5}
        res = self.upload(
            "employees",
            ["الكود", "الاسم", "الإدارة", "المسمى", "التعيين", "الراتب"],
            [
                ["E001", "أحمد علي", "المبيعات", "مندوب مبيعات", "2024-01-15", 8000],
            ],
            mapping,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        emp = Employee.objects.get(company=self.company, code="E001")
        self.assertEqual(emp.department, self.dept)
        self.assertEqual(emp.position, self.pos)
        self.assertEqual(str(emp.hire_date), "2024-01-15")

    def test_unknown_department_is_row_error(self):
        mapping = {"code": 0, "full_name_ar": 1, "department": 2, "hire_date": 3}
        res = self.upload(
            "employees",
            ["الكود", "الاسم", "الإدارة", "التعيين"],
            [
                ["E001", "أحمد", "إدارة وهمية", "2024-01-15"],
            ],
            mapping,
        )
        self.assertEqual(res.data["created"], 0)
        self.assertEqual(res.data["errors"][0]["field"], "department")
        self.assertIn("غير موجودة", res.data["errors"][0]["message"])

    def test_duplicate_employee_code(self):
        Employee.objects.create(
            company=self.company, code="E001", full_name_ar="قديم", hire_date="2023-01-01", branch=self.branch
        )
        mapping = {"code": 0, "full_name_ar": 1, "hire_date": 2}
        res = self.upload(
            "employees",
            ["الكود", "الاسم", "التعيين"],
            [
                ["E001", "جديد", "2024-01-01"],
            ],
            mapping,
        )
        self.assertEqual(res.data["created"], 0)
        self.assertEqual(res.data["errors"][0]["field"], "code")


class ExportTemplateTests(ImportExportTestBase):
    modules = ("retail",)

    def test_export_products_readable_xlsx(self):
        Product.objects.create(company=self.company, name="قلم", sku="P001", sale_price=5)
        Product.objects.create(company=self.company, name="دفتر", sku="P002", sale_price=7)
        res = self.client.get("/api/import_export/export/?entity=products")
        self.assertEqual(res.status_code, 200)
        self.assertIn("spreadsheetml", res["Content-Type"])
        rows = read_xlsx(res.content)
        self.assertEqual(rows[0][0], "اسم المنتج")
        self.assertEqual(rows[0][1], "كود الصنف")
        names = [r[0] for r in rows[1:]]
        self.assertEqual(sorted(names), ["دفتر", "قلم"])

    def test_template_headers_only(self):
        res = self.client.get("/api/import_export/template/?entity=customers")
        self.assertEqual(res.status_code, 200)
        rows = read_xlsx(res.content)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "اسم العميل")
        self.assertIn("حد الائتمان", rows[0])

    def test_export_unknown_entity_400(self):
        res = self.client.get("/api/import_export/export/?entity=nope")
        self.assertEqual(res.status_code, 400)


def make_role(company, code, name_ar, pairs):
    """دور مخصص بصلاحيات محددة [(module, action), ...]."""
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        perm = Permission.objects.get(module__code=module_code, action=action)
        role.role_permissions.create(permission=perm)
    return role


class ExportEntityPermissionTests(ImportExportTestBase):
    modules = ("retail",)

    """تصدير كل كيان يتطلب صلاحية الموديول الذي يملك بياناته (SM-01).

    قبل الإصلاح: export_workbook("employees") كان متاحًا لحامل
    import_export:view وحدها، فيُنزّل دور المبيعات ملفًا بأعمدة الرواتب.
    """

    def setUp(self):
        super().setUp()
        Department.objects.create(company=self.company, code="D1", name_ar="المبيعات", branch=self.branch)
        Employee.objects.create(
            company=self.company,
            code="E001",
            full_name_ar="موظف",
            hire_date="2024-01-15",
            basic_salary=Decimal("12345.67"),
            branch=self.branch,
        )
        Customer.objects.create(company=self.company, name="عميل")
        Supplier.objects.create(company=self.company, name="مورد")

    def test_every_entity_declares_its_permission(self):
        expected = {
            "products": ("retail", "view"),
            "customers": ("partners", "view"),
            "suppliers": ("partners", "view"),
            "journal_entries": ("accounting", "view"),
            "employees": ("hr", "view"),
            # كيانا الفواتير يصرّحان بصلاحية وحدة نشاطهما (لا صلاحية عامة).
            "sales_invoices": ("retail", "view"),
            "purchase_invoices": ("purchasing", "view"),
        }
        self.assertEqual({key: ENTITY_DEFS[key]["permission"] for key in ENTITY_DEFS}, expected)

    def test_sales_cannot_export_employees(self):
        """دور المبيعات: import_export:view بلا hr:view — ملف الرواتب 403."""
        sales = make_user(self.company, self.branch, "sales1", "sales", self.roles)
        self.client.force_authenticate(user=sales)
        res = self.client.get("/api/import_export/export/?entity=employees")
        self.assertEqual(res.status_code, 403, res.data)
        self.assertIn("hr:view", res.data["detail"])
        # وبقية الكيانات التي يملك صلاحيتها تُصدَّر عاديًا.
        for entity in ("products", "customers", "suppliers"):
            res = self.client.get(f"/api/import_export/export/?entity={entity}")
            self.assertEqual(res.status_code, 200, entity)

    def test_export_denied_entity_returns_no_file(self):
        """403 لا يحمل أي محتوى Excel — لا تسريب صفوف في جسم الرد."""
        sales = make_user(self.company, self.branch, "sales2", "sales", self.roles)
        self.client.force_authenticate(user=sales)
        res = self.client.get("/api/import_export/export/?entity=employees")
        self.assertEqual(res.status_code, 403)
        self.assertNotIn("spreadsheetml", res.get("Content-Type", ""))
        self.assertFalse(hasattr(res, "content") and b"PK" in res.content[:2])

    def test_entity_permission_map_is_enforced_for_each_entity(self):
        """دور بصلاحيات استيراد/تصدير + hr + retail وبلا partners:view:

        الموظفون والمنتجات يُصدَّرون، والعملاء والموردون 403.
        """
        role = make_role(
            self.company,
            "importer",
            "مستورد",
            [("import_export", "view"), ("import_export", "create"), ("hr", "view"), ("retail", "view")],
        )
        user = User.objects.create_user(
            username="importer1", password="x123456", role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company)
        self.client.force_authenticate(user=user)
        for entity, expected in (
            ("products", 200),
            ("employees", 200),
            ("customers", 403),
            ("suppliers", 403),
        ):
            res = self.client.get(f"/api/import_export/export/?entity={entity}")
            self.assertEqual(res.status_code, expected, entity)

    def test_employees_export_carries_salary_for_hr_user(self):
        """المالك بصلاحية hr:view يرى الرواتب — الإصلاح قيد صلاحية لا حجب."""
        res = self.client.get("/api/import_export/export/?entity=employees")
        self.assertEqual(res.status_code, 200)
        rows = read_xlsx(res.content)
        salary_col = rows[0].index("الراتب الأساسي")
        self.assertEqual(rows[1][salary_col], 12345.67)


class PermissionsTests(ImportExportTestBase):
    modules = ("retail",)

    def test_viewer_cannot_import_but_can_export(self):
        viewer = make_user(self.company, self.branch, "viewer1", "viewer", self.roles)
        self.client.force_authenticate(user=viewer)
        res = self.client.post(
            "/api/import_export/upload/",
            {
                "entity": "products",
                "file": xlsx_file(["الاسم"], [["قلم"]]),
            },
            format="multipart",
        )
        self.assertEqual(res.status_code, 403)
        res = self.client.get("/api/import_export/export/?entity=products")
        self.assertEqual(res.status_code, 200)
