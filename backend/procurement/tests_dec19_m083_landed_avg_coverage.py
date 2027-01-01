"""M-083 — تغطية اختبارية لإصلاح التكلفة المحملة على AVG.

الإصلاح موجود في `procurement/services.py::compute_landed_allocations`
(فرع AVG + `_received_after_receipt`). هذه التستات لا تغيّر أي كود برنامج؛
تثبّت أن نصيب التكلفة الإضافية لا يُرسمل على بضاعة دخلت المخزن **بعد**
استلام بند الفاتورة (فتبيع البضاعة وتُعوَّض من فاتورة أخرى).

كل حالة تقرأ مخرجات `compute_landed_allocations` مباشرة: `remaining_quantity`
= الكمية التي يُرسمل عليها النصيب، و`consumed_quantity` = التي تذهب تكلفة
مبيعات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import LandedCostDocument
from procurement.services import compute_landed_allocations
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice
from retail.costing import consume_stock
from retail.models import Product

DAY = datetime.date(2027, 1, 10)


def make_company():
    company = create_company_with_setup(name="شركة تكلفة محملة AVG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    # DAY = 2027-01-10، وبلا سنة مالية تغطيها يرفض post_journal الترحيل
    # («لا توجد فترة محاسبية مفتوحة تغطي هذا التاريخ»).
    create_fiscal_year(company, 2027)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class LandedCostAvgCoverageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.freight = create_supplier_with_opening(company=cls.company, name="شحن", opening_balance=0)

    def _product(self, sku, method="AVG"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method=method,
        )

    def _invoice(self, number, product, quantity, unit_cost="100", day=DAY):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=day,
        )
        invoice.lines.create(
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _sell(self, product, quantity, tag):
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            source_type="test_sale",
            source_id=tag,
            created_by=self.user,
        )

    def _landed(self, invoice, amount="200", day=DAY):
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.freight,
            purchase_invoice=invoice,
            document_date=day,
            total_amount=Decimal(amount),
        )
        doc.cost_lines.create(kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return doc

    def _row(self, doc, product):
        rows = [row for row in compute_landed_allocations(doc) if row["product"].pk == product.pk]
        self.assertEqual(len(rows), 1)
        return rows[0]

    # ١) بِيعت كلها ثم أُعيد التموين من فاتورة أخرى: صفر ترسيم على المخزون.
    def test_sold_out_and_restocked_allocates_nothing_to_stock(self):
        product = self._product("AVG-1")
        first = self._invoice("PI-1", product, "100")
        self._sell(product, "100", "S1")
        self._invoice("PI-2", product, "100")
        row = self._row(self._landed(first), product)
        self.assertEqual(row["remaining_quantity"], Decimal("0"))
        self.assertEqual(row["consumed_quantity"], Decimal("100"))

    # ٢) بِيع جزء ثم تموين أكبر: الترسيم على المتبقي من الفاتورة وحدها.
    def test_partial_sale_allocates_only_the_remaining_of_that_receipt(self):
        product = self._product("AVG-2")
        first = self._invoice("PI-3", product, "100")
        self._sell(product, "40", "S2")
        self._invoice("PI-4", product, "200")
        row = self._row(self._landed(first), product)
        self.assertEqual(row["remaining_quantity"], Decimal("60"))
        self.assertEqual(row["consumed_quantity"], Decimal("40"))

    # ٣) استلامان في نفس اليوم: الترسيم على استلام الفاتورة وحده (ترتيب المعرّف).
    def test_two_receipts_on_the_same_day_allocate_to_the_invoice_receipt_only(self):
        product = self._product("AVG-3")
        first = self._invoice("PI-5", product, "100")
        self._invoice("PI-6", product, "100")
        row = self._row(self._landed(first), product)
        self.assertEqual(row["remaining_quantity"], Decimal("100"))
        self.assertEqual(row["consumed_quantity"], Decimal("0"))

    # ٤) بلا أي تموين لاحق: السلوك القديم — الترسيم على المتبقي الفعلي.
    def test_without_later_receipt_the_full_quantity_is_capitalized(self):
        product = self._product("AVG-4")
        first = self._invoice("PI-7", product, "100")
        row = self._row(self._landed(first), product)
        self.assertEqual(row["remaining_quantity"], Decimal("100"))
        self.assertEqual(row["consumed_quantity"], Decimal("0"))

    # ٥) FIFO: المتبقي من طبقات الاستلام نفسه، والباقي تكلفة مبيعات.
    def test_fifo_allocates_only_the_remaining_layers_of_that_receipt(self):
        product = self._product("FIFO-1", method="FIFO")
        first = self._invoice("PI-8", product, "100")
        self._sell(product, "100", "S5")
        self._invoice("PI-9", product, "100")
        row = self._row(self._landed(first), product)
        self.assertEqual(row["remaining_quantity"], Decimal("0"))
        self.assertEqual(row["consumed_quantity"], Decimal("100"))

    # ٦) STD: لا ترسيم على المخزون — التكلفة المعيارية لا تُمسّ.
    def test_standard_cost_does_not_capitalize_into_stock(self):
        product = self._product("STD-1", method="STD")
        first = self._invoice("PI-10", product, "100")
        row = self._row(self._landed(first), product)
        self.assertEqual(row["new_unit_cost"], Decimal("0"))
        self.assertEqual(row["old_unit_cost"], Decimal("0"))

    # ٧) مستند تكاليف إضافية بتاريخ أقدم من التموين اللاحق: الترتيب
    # بتاريخ الحركة لا بتاريخ المستند، فالتموين اللاحق يبقى «بعد الاستلام».
    def test_landed_document_dated_before_the_later_receipt(self):
        product = self._product("AVG-7")
        first = self._invoice("PI-11", product, "100")
        self._invoice("PI-12", product, "100", day=DAY + datetime.timedelta(days=5))
        row = self._row(self._landed(first, day=DAY - datetime.timedelta(days=3)), product)
        self.assertEqual(row["remaining_quantity"], Decimal("100"))
        self.assertEqual(row["consumed_quantity"], Decimal("0"))
