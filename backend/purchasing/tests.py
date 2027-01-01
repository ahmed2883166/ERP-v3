"""اختبارات المشتريات: أمر → استلام → قيد → دفعة → مرتجع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import (
    PurchaseInvoice,
    PurchaseOrder,
    SupplierPayment,
)
from purchasing.services import supplier_outstanding
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def make_approver(company, branch):
    """معتمِد ثانٍ غير المنشئ (فصل الأدوار مفعّل افتراضيًا)."""
    roles = seed_default_roles(company)
    approver = User.objects.create_user(
        username="approver2", password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(approver, roles["accountant"], company, branch)
    return approver


class PurchasingFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد اختبار", opening_balance=0)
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
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.cash.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _create_order(self, qty="10"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "order_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/orders/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _create_invoice(self, qty="10", order_id=None, po_line_id=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        if order_id:
            body["purchase_order"] = order_id
            body["lines"][0]["purchase_order_line"] = po_line_id
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _stock(self):
        stock = Stock.objects.filter(branch=self.branch, product=self.product).first()
        return stock.quantity if stock else Decimal("0")

    def test_order_approve_flow(self):
        order = self._create_order()
        self.assertEqual(order["status"], "DRAFT")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order['id']}/approve/")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "APPROVED")

    def test_receipt_increases_stock_and_posts_journal(self):
        invoice = self._create_invoice()
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(self._stock(), Decimal("10"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["1200"][0], Decimal("500.00"))  # مدين مخزون
        self.assertEqual(lines["2000"][1], Decimal("500.00"))  # دائن مورّد

    def test_invoice_on_unreceived_order_does_not_mark_it_received(self):
        """بند ورقة القرار ٢: الفاتورة ليست استلامًا — الأمر يبقى معتمدًا
        والمخزون صفر حتى يصل إذن الاستلام."""
        order = self._create_order(qty="10")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/purchasing/orders/{order['id']}/approve/")
        self.client.force_authenticate(user=self.user)
        po_line = PurchaseOrder.objects.get(pk=order["id"]).lines.first()
        invoice = self._create_invoice(qty="4", order_id=order["id"], po_line_id=po_line.pk)
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        order_obj = PurchaseOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, "APPROVED")
        self.assertEqual(order_obj.lines.first().received_quantity, Decimal("0"))
        self.assertEqual(self._stock(), Decimal("0"))
        # فاتورة ثانية بالباقي: نفس القاعدة — لا استلام مزدوج ولا إغلاق للأمر.
        invoice2 = self._create_invoice(qty="6", order_id=order["id"], po_line_id=po_line.pk)
        resp2 = self.client.post(f"/api/purchasing/invoices/{invoice2['id']}/post/")
        self.assertEqual(resp2.status_code, 200, resp2.content)
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, "APPROVED")
        self.assertEqual(order_obj.lines.first().received_quantity, Decimal("0"))
        self.assertEqual(self._stock(), Decimal("0"))

    def test_receipt_more_than_order_refused(self):
        order = self._create_order(qty="5")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/purchasing/orders/{order['id']}/approve/")
        self.client.force_authenticate(user=self.user)
        po_line = PurchaseOrder.objects.get(pk=order["id"]).lines.first()
        invoice = self._create_invoice(qty="6", order_id=order["id"], po_line_id=po_line.pk)
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock(), Decimal("0"))

    def test_reverse_invoice_removes_stock_and_reverses_journal(self):
        invoice = self._create_invoice()
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("10"))
        journal_id = resp.data["journal_entry"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self._stock(), Decimal("0"))
        entry = JournalEntry.objects.get(pk=journal_id)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)

    def test_reverse_invoice_after_selling_part_refused(self):
        from partners.services import create_customer_with_opening
        from retail.models import SalesInvoice, SalesInvoiceLine
        from retail.services import (
            approve_sales_invoice,
            post_sales_invoice,
            submit_sales_invoice,
        )
        from retail.tests import make_approver

        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        # بيع 4 من 10
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-X",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=sale, product=self.product, quantity=Decimal("4"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        approver = make_approver(self.company, self.branch)
        submit_sales_invoice(sale, user=self.user)
        approve_sales_invoice(sale, user=approver)
        post_sales_invoice(sale, created_by=self.user)
        # عكس الاستلام مرفوض لأن جزءًا بِيع
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/reverse/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock(), Decimal("6"))

    def test_supplier_payment_over_balance_hits_the_treasury_guard(self):
        """دفعة ٦٠٠ على مستحق ٥٠٠: التجاوز سلفة لا رفض — الحارس الباقي هو الخزينة.

        تغيير قاعدة (30/12/2026): كان الحارس يرفض الدفعة الأكبر من المستحق
        (400)، وهو ما كان يرفض أيضًا دفعة صحيحة على مورّد عليه رصيد
        افتتاحي + فاتورة. القاعدة الآن: التجاوز يُسجَّل سلفة عند المورّد،
        والرفض الباقي هو رصيد الخزينة السالب (409 + كود التأكيد) لأن
        الخزينة هنا رصيدها صفر. لم يُمسّ مسار التأكيد نفسه.
        """
        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "payment_date": self.today,
            "amount": "600",
        }
        resp = self.client.post("/api/purchasing/payments/", body, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.assertEqual(SupplierPayment.objects.count(), 0)

    def test_supplier_payment_refused_on_insufficient_cash(self):
        self.cash.current_balance = Decimal("100")
        self.cash.save(update_fields=["current_balance"])
        invoice = self._create_invoice(qty="10")
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        # المستحق 500 والرصيد 100 — الدفعة مرفوضة
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "payment_date": self.today,
            "amount": "500",
        }
        resp = self.client.post("/api/purchasing/payments/", body, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.assertEqual(SupplierPayment.objects.count(), 0)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100"))

    def test_supplier_payment_success_and_outstanding(self):
        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "payment_date": self.today,
            "amount": "300",
            "confirm_negative_treasury": True,
        }
        resp = self.client.post("/api/purchasing/payments/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9700"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("200.00"))

    def test_purchase_return_decreases_stock_and_payable(self):
        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        pi = PurchaseInvoice.objects.get(pk=invoice["id"])
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": pi.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": pi.lines.first().pk,
                    "quantity": "3",
                    "unit_cost": "50",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("7"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("350.00"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["2000"][0], Decimal("150.00"))
        self.assertEqual(lines["1200"][1], Decimal("150.00"))


class PurchaseReturnSpecificCostTests(TestCase):
    """مرتجع مرتبط بفاتورة يُزال بتكلفة تلك الفاتورة — بلا ربح وهمي."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier.refresh_from_db()

    def _product(self, sku, method):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
        )

    def _buy(self, product, number, qty, unit_cost):
        from purchasing.models import PurchaseInvoiceLine
        from purchasing.services import post_purchase_invoice

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _return(self, invoice, invoice_line, product, qty, unit_cost):
        from purchasing.models import PurchaseReturn, PurchaseReturnLine
        from purchasing.services import post_purchase_return

        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number=f"PR-{invoice.number}",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            invoice_line=invoice_line,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return post_purchase_return(pr, user=self.user)

    def _gl(self, code):
        from accounting.services import effective_journal_lines

        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _stock(self, product):
        return Stock.objects.get(branch=self.branch, product=product)

    def test_fifo_return_removes_invoice_layer_no_phantom_income(self):
        from retail.costing import stock_value
        from retail.models import StockCostLayer

        product = self._product("FIFO-RET", "FIFO")
        self._buy(product, "PI-50", 10, 50)
        invoice60, line60 = self._buy(product, "PI-60", 10, 60)
        pr = self._return(invoice60, line60, product, 2, 60)
        # المخزون نقص 120 (طبقة 60) لا 100 (أقدم طبقة)، ولا دخل وهمي.
        self.assertEqual(pr.lines.get().removed_cost, Decimal("120"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5200"), Decimal("0"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("980"))
        layer60 = StockCostLayer.objects.get(source_type="purchase_invoice_line", source_id=str(line60.pk))
        self.assertEqual(layer60.quantity, Decimal("8"))
        # عكس المرتجع يعيد الطبقة الأصلية بالضبط.
        from purchasing.services import reverse_purchase_return

        reverse_purchase_return(pr, user=self.user)
        layer60.refresh_from_db()
        self.assertEqual(layer60.quantity, Decimal("10"))
        self.assertEqual(self._stock(product).quantity, Decimal("20"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("1100"))

    def test_avg_return_removes_at_current_average_and_recomputes_nothing(self):
        """AVG: المرتجع يخرج بمتوسط المخزون لا بتكلفة الاستلام القديمة.

        السحب بتكلفة الفاتورة (60) كان يُخرج 120 من مخزون قيمته الدفترية
        110 ويخفض المتوسط إلى 54.4444 بلا سبب — البضاعة قابلة للتبادل،
        فخروجها بتكلفتها الدفترية يبقي المتوسط 55، والفرق 10 بين سعر
        المورد والقيمة الدفترية فرق سعر على 5100.
        """
        from retail.costing import stock_value

        product = self._product("AVG-RET", "AVG")
        self._buy(product, "PI-A50", 10, 50)
        invoice60, line60 = self._buy(product, "PI-A60", 10, 60)
        self.assertEqual(self._stock(product).average_cost, Decimal("55"))
        pr = self._return(invoice60, line60, product, 2, 60)
        # 2 × 55 = 110 بالمتوسط الحالي، لا 2 × 60.
        self.assertEqual(pr.lines.get().removed_cost, Decimal("110"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5200"), Decimal("0"))
        # الذمة تُخفَّض بـ120 (2 × 60) والمخزون بـ110 (2 × 55): الفرق 10
        # يُقيد دائنًا على 5100 — القيد متوازن والبضاعة خرجت بأقل من سعر
        # المورد. (المساعد يعيد مدين − دائن، فالدائن سالب.)
        self.assertEqual(self._gl("5100"), Decimal("-10"))
        stock = self._stock(product)
        self.assertEqual(stock.quantity, Decimal("18"))
        self.assertEqual(stock.average_cost, Decimal("55"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("990"))
        from purchasing.services import reverse_purchase_return

        reverse_purchase_return(pr, user=self.user)
        stock = self._stock(product)
        self.assertEqual(stock.quantity, Decimal("20"))
        self.assertEqual(stock.average_cost, Decimal("55"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("1100"))
