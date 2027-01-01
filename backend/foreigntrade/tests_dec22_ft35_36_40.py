"""بنود ٣٥ و٣٦ و٤٠ من تقرير التجارة الخارجية (سيناريو ٦ سنوات) — بناء المسارات.

٣٥: مسار تصدير فعلي — عميل على الشحنة، استلام تحميل، تسليم بتكلفة فعلية،
    فاتورة بعملة الشحنة وسعرها، وذمة على العميل في 1100.
٣٦: الاعتماد المستندي بخزينة — هامش محجوز بقيد، تصفية تقفل الهامش على
    المورد/البنك، وإلغاء يرد الهامش.
٤٠: مستند سداد مستحقات التكاليف يقفل 2120 من خزينة حقيقية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import accounting_settings, get_account, seed_default_chart
from core.clock import today as clock_today
from core.models import Currency, User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice
from retail.models import Product
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening
from warehouses.models import Warehouse

from .models import AccruedCostSettlement, CustomsDeclaration, LetterOfCredit, Shipment, ShipmentCost, ShipmentLine
from .services import (
    close_letter_of_credit,
    create_export_invoice,
    deliver_export_shipment,
    open_letter_of_credit,
    receive_export_shipment,
    receive_shipment,
    settle_accrued_costs,
    settle_letter_of_credit,
    shipment_accrued_outstanding,
    shipment_supplier_balance,
)

TODAY = datetime.date(2026, 12, 20)


class TradeStructuralBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة بناء مسارات")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="struct-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        # معتمد ثانٍ: منع اعتماد المنشئ لمستنده يمنع أن يعتمد المدير فاتورته.
        self.approver = User.objects.create_user(
            username="struct-approver",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, self.roles["admin"], self.company, self.branch)
        settings_row = accounting_settings(self.company)
        settings_row.accrued_expense_account = get_account(self.company, "2120")
        settings_row.export_cost_account = get_account(self.company, "6110")
        settings_row.save()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000000"),
        )
        post_treasury_opening(self.bank, user=self.admin, entry_date=TODAY)
        self.bank.refresh_from_db()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة فرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("500000"),
        )
        post_treasury_opening(self.cash, user=self.admin, entry_date=TODAY)
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, name="مخزن رئيسي", code="WH-STRUCT"
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تصدير",
            sku="EXP-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد خارجي")
        self.customer = Customer.objects.create(company=self.company, name="عميل تصدير")
        self.usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار أمريكي"})

    def _stock(self, quantity=Decimal("100"), unit_cost=Decimal("500")):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=quantity,
            unit_cost=unit_cost,
            source_type="test_opening",
            source_id="1",
            created_by=self.admin,
            warehouse=self.warehouse,
            movement_date=TODAY,
        )

    def _balance(self, account):
        rows = JournalLine.objects.filter(entry__company=self.company, account=account).values_list("debit", "credit")
        return sum((debit - credit for debit, credit in rows), Decimal("0"))


class ExportPathTests(TradeStructuralBase):
    """بند ٣٥ — مسار التصدير."""

    def _export_shipment(self, quantity=Decimal("40"), price=Decimal("20"), with_customer=True):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            direction=Shipment.Direction.EXPORT,
            customer=self.customer if with_customer else None,
            currency=self.usd,
            exchange_rate=Decimal("50"),
            reference="تصدير تجريبي",
            shipping_date=TODAY,
            warehouse=self.warehouse,
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(shipment=shipment, product=self.product, quantity=quantity, unit_price=price)
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("2000"))
        return shipment

    def test_export_shipment_requires_customer(self):
        shipment = self._export_shipment(with_customer=False)
        with self.assertRaisesMessage(Exception, "عميل"):
            shipment.full_clean()

    def test_export_receipt_loads_stock_without_purchase_entry(self):
        self._stock()
        shipment = self._export_shipment()
        before = JournalLine.objects.filter(entry__company=self.company).count()
        receive_export_shipment(shipment.pk, company=self.company, actor=self.admin)
        shipment.refresh_from_db()
        self.assertIsNotNone(shipment.received_at)
        self.assertTrue(shipment.number)
        self.assertEqual(JournalLine.objects.filter(entry__company=self.company).count(), before)

    def test_export_receipt_rejects_more_than_available_stock(self):
        self._stock(quantity=Decimal("10"))
        shipment = self._export_shipment(quantity=Decimal("40"))
        with self.assertRaisesMessage(ValueError, "أكبر من المتاح"):
            receive_export_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_export_delivery_books_cogs_and_accrues_export_costs(self):
        self._stock()
        shipment = self._export_shipment()
        receive_export_shipment(shipment.pk, company=self.company, actor=self.admin)
        deliver_export_shipment(shipment.pk, company=self.company, actor=self.admin, delivery_date=TODAY)
        shipment.refresh_from_db()
        self.assertIsNotNone(shipment.delivered_at)
        self.assertEqual(shipment.status, Shipment.Status.CLOSED)
        # التسليم يحمّل تكاليف التصدير مصروفًا على 2120؛ المخزون وتكلفة
        # المبيعات يتحركان بترحيل فاتورة التصدير (مسار البيع الوحيد هنا).
        self.assertEqual(self._balance(get_account(self.company, "6110")), Decimal("2000.00"))
        self.assertEqual(self._balance(get_account(self.company, "5000")), Decimal("0.00"))
        self.assertEqual(self._balance(get_account(self.company, "2120")), Decimal("-2000.00"))
        line = shipment.lines.first()
        self.assertEqual(line.delivered_quantity, Decimal("40"))
        self.assertEqual(line.delivered_cost_total, Decimal("20000.00"))

    def test_export_invoice_posts_revenue_in_shipment_currency_and_receivable(self):
        self._stock()
        shipment = self._export_shipment()
        receive_export_shipment(shipment.pk, company=self.company, actor=self.admin)
        deliver_export_shipment(shipment.pk, company=self.company, actor=self.admin, delivery_date=TODAY)
        invoice = create_export_invoice(shipment.pk, company=self.company, actor=self.admin, invoice_date=TODAY)
        self.assertEqual(invoice.customer_id, self.customer.pk)
        self.assertEqual(invoice.currency_id, self.usd.pk)
        submit_sales_invoice(invoice, user=self.admin)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.admin)
        invoice.refresh_from_db()
        # ترحيل الفاتورة هو حركة الصرف: تكلفة المبيعات بالتكلفة الفعلية 40 × 500.
        self.assertEqual(self._balance(get_account(self.company, "5000")), Decimal("20000.00"))
        # 40 × 20 دولار × 50 = 40,000 جنيه ذمة على العميل.
        self.assertEqual(self._balance(get_account(self.company, "1100")), Decimal("40000.00"))
        self.assertEqual(self._balance(get_account(self.company, "4000")), Decimal("-40000.00"))
        self.assertEqual(shipment.customer_id, self.customer.pk)

    def test_export_invoice_requires_delivery(self):
        self._stock()
        shipment = self._export_shipment()
        receive_export_shipment(shipment.pk, company=self.company, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "قبل تسليم"):
            create_export_invoice(shipment.pk, company=self.company, actor=self.admin)


class LetterOfCreditTests(TradeStructuralBase):
    """بند ٣٦ — الاعتماد المستندي بخزينة."""

    def setUp(self):
        super().setUp()
        self.import_shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            direction=Shipment.Direction.IMPORT,
            supplier=self.supplier,
            currency=self.usd,
            exchange_rate=Decimal("50"),
            reference="استيراد تجريبي",
            shipping_date=TODAY,
            arrival_date=TODAY,
            warehouse=self.warehouse,
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=self.import_shipment, product=self.product, quantity=Decimal("100"), unit_price=Decimal("10")
        )
        ShipmentCost.objects.create(
            shipment=self.import_shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000")
        )
        receive_shipment(self.import_shipment.pk, company=self.company, actor=self.admin, movement_date=TODAY)
        self.import_shipment.refresh_from_db()
        self.lc = LetterOfCredit.objects.create(
            company=self.company,
            branch=self.branch,
            number="LC-1",
            bank_name="البنك الأهلي",
            supplier=self.supplier,
            shipment=self.import_shipment,
            currency=self.usd,
            amount=Decimal("500"),
            status=LetterOfCredit.Status.DRAFT,
        )

    def test_open_moves_cash_from_bank_to_margin_account(self):
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        open_letter_of_credit(
            self.lc.pk,
            company=self.company,
            treasury_account=self.bank,
            margin_amount=Decimal("10000"),
            actor=self.admin,
        )
        self.lc.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(self.lc.status, LetterOfCredit.Status.OPEN)
        self.assertEqual(self.lc.margin_amount, Decimal("10000.00"))
        self.assertEqual(self.bank.current_balance, before - Decimal("10000"))
        self.assertEqual(self._balance(get_account(self.company, "1260")), Decimal("10000.00"))

    def test_settlement_closes_margin_against_supplier_and_bank(self):
        open_letter_of_credit(
            self.lc.pk,
            company=self.company,
            treasury_account=self.bank,
            margin_amount=Decimal("10000"),
            actor=self.admin,
        )
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        payment = settle_letter_of_credit(
            self.lc.pk,
            company=self.company,
            amount_fc=Decimal("1000"),
            rate=Decimal("50"),
            settlement_date=TODAY,
            actor=self.admin,
        )
        self.lc.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(payment.amount_base, Decimal("50000.00"))
        self.assertEqual(self.lc.status, LetterOfCredit.Status.SETTLED)
        self.assertEqual(self.lc.margin_balance, Decimal("0.00"))
        # البنك يتحمل 50,000 − 10,000 هامش.
        self.assertEqual(self.bank.current_balance, before - Decimal("40000"))
        # الهامش أُقفل بالكامل على المورد، والذمة صفر.
        self.assertEqual(self._balance(get_account(self.company, "1260")), Decimal("0.00"))
        self.assertEqual(self._balance(get_account(self.company, "2000")), Decimal("0.00"))
        self.assertEqual(shipment_supplier_balance(self.import_shipment)["remaining_fc"], Decimal("0.000"))

    def test_future_open_date_is_rejected(self):
        # «النهاردة» الحقيقية لا TODAY المثبت: لو اتحسبت من 2026-12-20
        # بقى +10 أيام تاريخًا ماضيًا مع تقادم التاريخ الثابت، فما بقى
        # في المستقبل شيء يرفضه الحارس.
        future = clock_today() + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "مستقب"):
            open_letter_of_credit(
                self.lc.pk,
                company=self.company,
                treasury_account=self.bank,
                margin_amount=Decimal("10000"),
                open_date=future,
                actor=self.admin,
            )

    def test_bank_in_another_branch_is_rejected(self):
        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        foreign_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=other_branch,
            name="بنك فرع آخر",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        with self.assertRaisesMessage(ValueError, "فرع آخر"):
            open_letter_of_credit(
                self.lc.pk,
                company=self.company,
                treasury_account=foreign_bank,
                margin_amount=Decimal("10000"),
                actor=self.admin,
            )

    def test_close_returns_remaining_margin_to_bank(self):
        open_letter_of_credit(
            self.lc.pk,
            company=self.company,
            treasury_account=self.bank,
            margin_amount=Decimal("10000"),
            actor=self.admin,
        )
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        close_letter_of_credit(self.lc.pk, company=self.company, actor=self.admin, close_date=TODAY)
        self.lc.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(self.lc.status, LetterOfCredit.Status.CANCELLED)
        self.assertEqual(self.bank.current_balance, before + Decimal("10000"))
        self.assertEqual(self._balance(get_account(self.company, "1260")), Decimal("0.00"))


class AccruedCostSettlementTests(TradeStructuralBase):
    """بند ٤٠ — سداد مستحقات التكاليف على 2120."""

    def setUp(self):
        super().setUp()
        self.shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            direction=Shipment.Direction.IMPORT,
            supplier=self.supplier,
            currency=self.usd,
            exchange_rate=Decimal("50"),
            reference="شحنة تكاليف",
            shipping_date=TODAY,
            arrival_date=TODAY,
            warehouse=self.warehouse,
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=self.shipment, product=self.product, quantity=Decimal("100"), unit_price=Decimal("10")
        )
        ShipmentCost.objects.create(shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("3000"))
        ShipmentCost.objects.create(shipment=self.shipment, kind=ShipmentCost.Kind.PORT, amount=Decimal("500"))
        receive_shipment(self.shipment.pk, company=self.company, actor=self.admin, movement_date=TODAY)
        self.shipment.refresh_from_db()

    def test_accrued_balance_closes_through_real_treasury(self):
        self.assertEqual(self._balance(get_account(self.company, "2120")), Decimal("-3500.00"))
        self.cash.refresh_from_db()
        before = self.cash.current_balance
        settlement = settle_accrued_costs(
            company=self.company,
            treasury_account=self.cash,
            amount=Decimal("3500"),
            settlement_date=TODAY,
            shipment=self.shipment,
            supplier=self.supplier,
            cost_kind=ShipmentCost.Kind.FREIGHT,
            actor=self.admin,
        )
        self.cash.refresh_from_db()
        self.assertTrue(settlement.number)
        self.assertEqual(self.cash.current_balance, before - Decimal("3500"))
        self.assertEqual(self._balance(get_account(self.company, "2120")), Decimal("0.00"))
        self.assertEqual(shipment_accrued_outstanding(self.shipment), Decimal("0.00"))
        self.assertTrue(AccruedCostSettlement.objects.filter(pk=settlement.pk).exists())

    def test_settlement_above_outstanding_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المستحق"):
            settle_accrued_costs(
                company=self.company,
                treasury_account=self.cash,
                amount=Decimal("9000"),
                settlement_date=TODAY,
                shipment=self.shipment,
                actor=self.admin,
            )

    def test_future_settlement_date_is_rejected(self):
        # «النهاردة» الحقيقية لا TODAY المثبت: لو اتحسبت من 2026-12-20
        # بقى +10 أيام تاريخًا ماضيًا مع تقادم التاريخ الثابت، فما بقى
        # في المستقبل شيء يرفضه الحارس.
        future = clock_today() + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "مستقب"):
            settle_accrued_costs(
                company=self.company,
                treasury_account=self.cash,
                amount=Decimal("1000"),
                settlement_date=future,
                shipment=self.shipment,
                actor=self.admin,
            )

    def test_settlement_can_link_customs_declaration(self):
        declaration = CustomsDeclaration.objects.create(
            shipment=self.shipment,
            declaration_no="DECL-1",
            duty_amount=Decimal("700"),
            paid_duty=Decimal("700"),
            status=CustomsDeclaration.Status.POSTED,
        )
        settlement = settle_accrued_costs(
            company=self.company,
            treasury_account=self.cash,
            amount=Decimal("3500"),
            settlement_date=TODAY,
            customs_declaration=declaration,
            actor=self.admin,
        )
        self.assertEqual(settlement.shipment_id, self.shipment.pk)
        self.assertEqual(settlement.customs_declaration_id, declaration.pk)
