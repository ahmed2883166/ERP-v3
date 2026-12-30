"""سيناريوهات دفعات الموردين والتحصيل من العملاء — التخصيص بالقرش.

كل تست: مورد (أو عميل) برصيد افتتاحي وفواتير، ودفعة، ثم فحص
**التخصيص المخزَّن** و**الرصيد المتبقي** و**حساب المراقبة في الأستاذ**.
الأرقام مكتوبة في كل تست؛ أي اختلاف فعلي = فرق حقيقي في البرنامج.

قاعدة التخصيص المطبَّقة (سلوك البرنامج كما هو): الأقدم أولًا — الرصيد
الافتتاحي قبل أي فاتورة، ثم الفواتير بتاريخ مستندها.
"""

import datetime
import unittest
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import (
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierAdvance,
    SupplierPayment,
)
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount

TODAY = datetime.date.today()


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


class AllocationBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, TODAY.year)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تخصيص",
            sku="ALLOC-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def gl(self, code):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return money(sum((line.debit - line.credit for line in lines), Decimal("0")))

    def purchase_invoice(self, supplier, amount, *, number, quantity=None):
        """فاتورة شراء بقيمة محددة (الكمية × السعر = amount)."""
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=number,
            invoice_date=TODAY,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(str(quantity or amount / Decimal("100"))),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def allocations_of(self, payment):
        return {
            row.invoice.number: money(row.amount)
            for row in PaymentAllocation.objects.filter(payment=payment).select_related("invoice")
        }

    def assert_money(self, actual, expected, label=""):
        self.assertEqual(money(actual), money(expected), f"{label}: {actual} != {expected}")


class SupplierPaymentAllocationTests(AllocationBase):
    def assert_entries_balanced(self):
        """كل قيد في الشركة مدينه = دائنه — لا قيد ناقص في أي مسار."""
        from accounting.models import JournalEntry

        entries = JournalEntry.objects.filter(company=self.company).prefetch_related("lines")
        self.assertTrue(entries.exists(), "لا قيود لفحصها")
        for entry in entries:
            debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
            credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
            self.assertEqual(debit, credit, f"قيد غير متوازن {entry.number}: {debit} != {credit}")

    def test_01_opening_balance_then_invoice_clears_supplier(self):
        """افتتاحي ٥٠٠ + فاتورة ٢٠٠، دفع ٧٠٠ → التخصيص ٢٠٠ فاتورة، الرصيد صفر، بلا سلفة.

        الافتتاحي لا يُخزَّن تخصيصًا على فاتورة، فبوابة الترحيل كانت تجد
        مجموع التخصيصات ٢٠٠ ≠ مبلغ الدفعة ٧٠٠ وترفض الدفعة بالكامل. الآن
        مجموع التخصيصات ≤ مبلغ الدفعة، والباقي (٥٠٠) يستهلك الرصيد
        الافتتاحي — سداد دين قديم لا سلفة.
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورد افتتاحي", opening_balance=500)
        invoice = self.purchase_invoice(supplier, 200, number="PI-A1")
        self.assert_money(supplier_outstanding(self.company, supplier), "700", "المستحق قبل الدفع")

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("700"),
            user=self.user,
        )
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "المستحق بعد الدفع")
        self.assertEqual(self.allocations_of(payment), {"PI-A1": Decimal("200.00")}, "التخصيص المخزَّن")
        self.assert_money(self.gl("2000"), "0", "حساب الموردين في الأستاذ")
        self.assertEqual(SupplierAdvance.objects.filter(company=self.company, supplier=supplier).count(), 0, "لا سلفة")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assert_entries_balanced()

    def test_02_overpayment_keeps_the_rest_as_advance(self):
        """دفع ٨٠٠ على مستحق ٧٠٠ → ٧٠٠ تخصيص (٢٠٠ فاتورة + ٥٠٠ افتتاحي) و١٠٠ سلفة، لا رفض.

        الزيادة فوق المتاح لا تُقبل، أما ما دون المتاح فيُخصَّص، والفائض عن
        المتاح بعد استهلاك الافتتاحي والفواتير يُسجَّل سلفة (مدين 1190 /
        دائن 2000) لا رصيدًا دائنًا بلا مستند.
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورد زيادة", opening_balance=500)
        self.purchase_invoice(supplier, 200, number="PI-A2")

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("800"),
            user=self.user,
        )
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertEqual(self.allocations_of(payment), {"PI-A2": Decimal("200.00")}, "التخصيص المخزَّن")
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "المستحق")
        advance = SupplierAdvance.objects.filter(company=self.company, supplier=supplier).first()
        self.assertIsNotNone(advance, "الزيادة لم تُسجَّل دفعة مقدمة")
        self.assert_money(advance.amount, "100", "مبلغ الدفعة المقدمة")
        self.assert_money(self.gl("1190"), "100", "دفعات مقدمة للموردين في الأستاذ")
        self.assert_money(self.gl("2000"), "0", "حساب الموردين في الأستاذ")
        self.assert_entries_balanced()

    def test_02c_manual_allocation_uses_the_same_rule(self):
        """المسار اليدوي: ٧٠٠ على (افتتاحي ٥٠٠ + فاتورة ٢٠٠) → تخصيص ٢٠٠، بلا سلفة."""
        supplier = create_supplier_with_opening(company=self.company, name="مورد يدوي", opening_balance=500)
        invoice = self.purchase_invoice(supplier, 200, number="PI-A4")

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("700"),
            user=self.user,
            manual_allocations=True,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("200")}],
        )
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertEqual(self.allocations_of(payment), {"PI-A4": Decimal("200.00")}, "التخصيص المخزَّن")
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "المستحق")
        self.assertEqual(SupplierAdvance.objects.filter(company=self.company, supplier=supplier).count(), 0, "لا سلفة")
        self.assert_money(self.gl("2000"), "0", "حساب الموردين في الأستاذ")
        self.assert_entries_balanced()

    def test_02d_manual_allocation_overpayment_records_the_excess_as_advance(self):
        """المسار اليدوي: ٨٠٠ على نفس الحالة → ١٠٠ سلفة، و٥٠٠ على الافتتاحي."""
        supplier = create_supplier_with_opening(company=self.company, name="مورد يدوي زيادة", opening_balance=500)
        invoice = self.purchase_invoice(supplier, 200, number="PI-A5")

        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("800"),
            user=self.user,
            manual_allocations=True,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("200")}],
        )
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "المستحق")
        advance = SupplierAdvance.objects.filter(company=self.company, supplier=supplier).first()
        self.assertIsNotNone(advance, "الزيادة لم تُسجَّل دفعة مقدمة")
        self.assert_money(advance.amount, "100", "مبلغ الدفعة المقدمة")
        self.assert_money(self.gl("1190"), "100", "دفعات مقدمة للموردين")
        self.assert_money(self.gl("2000"), "0", "حساب الموردين")
        self.assert_entries_balanced()

    def test_02f_treasury_balance_guard_still_applies(self):
        """التجاوز على المستحق مسموح (يتحول سلفة)، أما دفع أكبر من كاش الخزينة فمرفوض.

        قاعدة التجاوز اتغيّرت في 30/12/2026: كانت الدفعة الأكبر من المستحق
        تُرفض بحارس «المبلغ يتجاوز المستحق»، فكانت ٧٠٠ على (افتتاحي ٥٠٠ +
        فاتورة ٢٠٠) تُرفض وهي صحيحة، وكان المورد الزيادة يتطلب مستند سلفة
        منفصلًا لأجل ١٠٠ جنيه. القاعدة الآن: التجاوز سلفة، ورفضه ليس
        حماية. حارس رصيد الخزينة السالب لم يُمسّ.
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورد خزينة", opening_balance=500)
        self.purchase_invoice(supplier, 200, number="PI-A7")
        self.cash.current_balance = Decimal("100")
        self.cash.save(update_fields=["current_balance"])

        with self.assertRaises(Exception) as ctx:
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=supplier,
                treasury_account=self.cash,
                payment_date=TODAY,
                amount=Decimal("700"),
                user=self.user,
            )
        self.assertEqual(getattr(ctx.exception, "code", None), "negative_treasury_confirmation_required")
        self.assertEqual(SupplierPayment.objects.filter(supplier=supplier).count(), 0, "لم تُنشأ دفعة")
        self.cash.refresh_from_db()
        self.assert_money(self.cash.current_balance, "100", "الخزينة لم تتحرك")

    def test_03_two_invoices_paid_oldest_first(self):
        """فاتورتان ٣٠٠ + ٤٠٠، دفع ٥٠٠ → ٣٠٠ على الأقدم و٢٠٠ على التالية، والباقي ٢٠٠."""
        supplier = create_supplier_with_opening(company=self.company, name="مورد فاتورتين", opening_balance=0)
        first = self.purchase_invoice(supplier, 300, number="PI-B1")
        self.purchase_invoice(supplier, 400, number="PI-B2")
        first.invoice_date = TODAY - datetime.timedelta(days=30)
        first.save(update_fields=["invoice_date"])

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("500"),
            user=self.user,
        )
        self.assertEqual(
            self.allocations_of(payment), {"PI-B1": Decimal("300.00"), "PI-B2": Decimal("200.00")}, "ترتيب الأقدم أولًا"
        )
        self.assert_money(supplier_outstanding(self.company, supplier), "200", "المتبقي بعد الدفع")

    def test_05_purchase_return_reduces_outstanding_before_payment(self):
        """مرتجع مشتريات ١٠٠ يقلّل المستحق، والدفعة بعده تُخصَّص على المتبقي."""
        supplier = create_supplier_with_opening(company=self.company, name="مورد مرتجع", opening_balance=0)
        invoice = self.purchase_invoice(supplier, 400, number="PI-C1")
        sales_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_invoice=invoice,
            number="PR-C1",
            return_date=TODAY,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=sales_return,
            invoice_line=invoice.lines.first(),
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(sales_return, user=self.user)
        self.assert_money(supplier_outstanding(self.company, supplier), "300", "المستحق بعد المرتجع")

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("300"),
            user=self.user,
        )
        self.assertEqual(self.allocations_of(payment), {"PI-C1": Decimal("300.00")}, "تخصيص بعد المرتجع")
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "المستحق النهائي")

    @unittest.expectedFailure
    def test_04_payment_with_earned_discount_closes_the_invoice(self):
        """فاتورة ٧٥٠، دفع ٧٠٠ + خصم مكتسب ٥٠ → الفاتورة مقفولة بالكامل.

        لا يوجد حقل خصم مكتسب على دفعة المورّد (`SupplierPayment`)، فالدفعة
        تُخصَّص ٧٠٠ فقط ويبقى ٥٠ مستحقًا. التست مكتوب على السلوك الصحيح
        ومعلَّم expectedFailure حتى يظل الـCI أخضر؛ الحقل/المستند بند
        تصميم منفصل.
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورد خصم", opening_balance=0)
        invoice = self.purchase_invoice(supplier, 750, number="PI-D1")

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("700"),
            user=self.user,
            manual_allocations=True,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("700")}],
        )
        self.assertEqual(self.allocations_of(payment), {"PI-D1": Decimal("700.00")})
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "باقي مستحق بعد الخصم المكتسب")


class ForeignCurrencyAllocationTests(AllocationBase):
    def test_06_foreign_invoice_allocates_at_the_invoice_rate_without_a_penny(self):
        """فاتورة ١٠٠$ بسعر ٤٠ (٤٠٠٠ ج.م) تُسدَّد بالكامل: تخصيص ٤٠٠٠ و١٠٠$، وصفر فرق عملة."""
        from core.services import get_or_create_currency

        usd = get_or_create_currency("USD")
        supplier = create_supplier_with_opening(company=self.company, name="مورد دولاري", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-FX1",
            invoice_date=TODAY,
            currency=usd,
            exchange_rate=Decimal("40"),
            total=Decimal("100"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assert_money(supplier_outstanding(self.company, supplier), "4000", "المستحق بالأساسي")

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=TODAY,
            amount=Decimal("4000"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("4000"), "amount_fc": Decimal("100")}],
        )
        row = PaymentAllocation.objects.get(payment=payment)
        self.assert_money(row.amount, "4000", "المخصص بالأساسي")
        self.assert_money(row.amount_fc, "100", "المخصص بالعملة الأجنبية")
        self.assert_money(supplier_outstanding(self.company, supplier), "0", "المستحق بعد السداد")
        self.assert_money(self.gl("2000"), "0", "حساب الموردين")
        # بلا فرق عملة محقق: السداد بسعر الفاتورة نفسه.
        self.assert_money(self.gl("5710") + self.gl("4710"), "0", "فروق العملة المحققة")


class CustomerReceiptAllocationTests(AllocationBase):
    def test_07_customer_with_opening_and_invoice_clears_with_one_receipt(self):
        """عميل: افتتاحي ٥٠٠ + فاتورة ٢٠٠، تحصيل ٧٠٠ → الرصيد صفر و١١٠٠ صفر."""
        from retail.models import Stock

        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        customer = create_customer_with_opening(company=self.company, name="عميل افتتاحي", opening_balance=500)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=TODAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("1"), unit_price=Decimal("200")
        )
        post_sales_invoice(invoice, created_by=self.user)
        self.assert_money(customer_outstanding(self.company, customer), "700", "المستحق على العميل")

        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("700"),
            receipt_date=TODAY,
            created_by=self.user,
        )
        self.assertIsNotNone(receipt)
        self.assert_money(customer_outstanding(self.company, customer), "0", "المستحق بعد التحصيل")
        self.assert_money(self.gl("1100"), "0", "حساب العملاء في الأستاذ")
