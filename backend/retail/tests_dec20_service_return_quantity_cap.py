"""سقف كمية مرتجع الخدمة: التعليق والكود متطابقان (بند ٢١).

`_validate_return_quantities` (`purchasing/services.py`) يوثّق أن السقف
هو كمية بند الفاتورة الأصلية ناقص المرتجعات المرحّلة السابقة، وأنه
يشمل بنود الخدمة أيضًا — لأن إرجاع كمية أكبر مما اشتريناه يخفّض ذمة
المورّد بما لم يُشترَ حتى لو لم تدخل الخدمة مخزنًا.

التست يثبت أن الكود ينفّذ ما يقوله التعليق بالضبط على بند خدمة:
٣ من ١٠ تمر بلا أي أثر مخزون، و١٢ من ١٠ تُرفض برسالة السقف نفسها
(لا برسالة رصيد مخزون).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn
from purchasing.services import post_purchase_invoice, post_purchase_return
from retail.models import Product, StockMovement
from retail.tests import make_company


class ServiceReturnQuantityCapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()
        cls.service = Product.objects.create(
            company=cls.company,
            name="خدمة صيانة",
            sku="SVC-CAP",
            purchase_price=Decimal("0"),
            sale_price=Decimal("0"),
            tax_rate=Decimal("0"),
            is_service=True,
        )
        cls.invoice = PurchaseInvoice.objects.create(
            company=cls.company, branch=cls.branch, supplier=cls.supplier, invoice_date=cls.today
        )
        cls.invoice_line = PurchaseInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.service,
            quantity=Decimal("10"),
            unit_cost=Decimal("30"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(cls.invoice, cls.user)

    def _return(self, quantity, number):
        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.invoice,
            number=number,
            return_date=self.today,
        )
        purchase_return.lines.create(
            product=self.service,
            invoice_line=self.invoice_line,
            quantity=Decimal(quantity),
            unit_cost=Decimal("30"),
            tax_rate=Decimal("0"),
        )
        return purchase_return

    def test_partial_service_return_within_invoiced_quantity_passes(self):
        purchase_return = self._return("3", "PR-CAP-1")
        post_purchase_return(purchase_return, self.user)

        purchase_return.refresh_from_db()
        self.assertEqual(purchase_return.status, PurchaseReturn.Status.POSTED)
        self.assertEqual(
            StockMovement.objects.filter(company=self.company, product=self.service).count(),
            0,
            "مرتجع الخدمة ما يعملش حركة مخزون",
        )

    def test_return_above_invoiced_quantity_is_refused_by_the_cap(self):
        first = self._return("3", "PR-CAP-2")
        post_purchase_return(first, self.user)

        over = self._return("8", "PR-CAP-4")  # ٣ + ٨ = ١١ > ١٠
        with self.assertRaisesMessage(ValueError, "تتجاوز المتبقي القابل للإرجاع"):
            post_purchase_return(over, self.user)
