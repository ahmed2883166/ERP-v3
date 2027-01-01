"""اختبارات الاستيراد والتصدير: التكلفة الواقعة، الاستلام، الجمارك، البيع، والعزل.

الأرقام مقصودة ومكتوبة صراحةً في كل اختبار — لا حساب داخل الاختبار:
شحنة ١٠٠ وحدة بعشرة دولارات وسعر صرف ٥٠ + شحن ١٬٠٠٠ + جمارك ٥٠٠ تعني
تكلفة وحدة واقعة ٥١٥ جنيهًا وقيمة مخزون ٥١٬٥٠٠.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, get_or_create_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.costing import stock_value
from retail.models import Product, SalesInvoice
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount

from .models import CustomsDeclaration, LetterOfCredit, Shipment, ShipmentCost, ShipmentLine
from .services import (
    allocate_costs,
    arrive_shipment,
    cancel_shipment,
    create_invoice_from_shipment,
    post_customs_declaration,
    receive_shipment,
    shipment_profitability,
)


def _balances(company, code):
    """مدين/دائن حساب بالكود داخل شركة."""
    row = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))


class TradeBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة استيراد الاختبار")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        # بيانات التجارة الخارجية مؤرَّخة في ديسمبر ٢٠٢٦، والشركة تُنشأ اليوم
        # فتحصل على سنة اليوم وحدها — تُفتح ٢٠٢٦ صريحًا كما كانت تُفتح قبل
        # عبور السنة.
        create_fiscal_year(self.company, 2026)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        # حساب أصل عابر مربوط على الشركة للرسوم الجمركية — بدونه البيان يُرفض
        # بقصد، فالرسم ما يمرّش على حساب مصروف ويشوّه قائمة الدخل.
        self.transit = get_or_create_account(self.company, "1230")
        self.company.customs_transit_account = self.transit
        self.company.save(update_fields=["customs_transit_account"])
        # رصيد نقدي افتتاحي: سداد الجمارك صار يُقيَّد نقدًا (بند مراجعة التجارة
        # الخارجية ١)، وترحيل مدين للنقدية على رصيد صفري يرفضه حارس الخزينة.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 12, 1),
            description="رصيد نقدي افتتاحي للاختبارات",
            lines=[
                {
                    "account": get_account(self.company, "1000"),
                    "debit": Decimal("100000"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_account(self.company, "3000"),
                    "debit": Decimal("0"),
                    "credit": Decimal("100000"),
                },
            ],
        )
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        # المحاسب لا يأخذ صلاحيات الموديول افتراضيًا — تُمنح هنا لاختبار المنطق.
        for permission in Permission.objects.filter(module__code="foreigntrade"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.branch = self.company.branches.filter(is_main=True).first()
        # خزينة الصندوق: البيان الجمركي يسدد من حساب محدد على المستند،
        # ولا يوجد حساب سداد افتراضي مخمَّن في الخدمة.
        # الرصيد التشغيلي يطابق قيد الرصيد الافتتاحي أعلاه: بلا تهيئته
        # كان حارس الخزينة يرى صفرًا بينما الدفتر 100,000 — والسداد والجمارك
        # صارا يمرّان على الخزينة (بند ٥) فيلزم أن يكون الرصيد صحيحًا.
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الجمارك",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        self.admin = User.objects.create_user(
            username="trade-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.accountant = User.objects.create_user(
            username="trade-accountant",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, self.roles["accountant"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد الصين")
        self.customer = Customer.objects.create(company=self.company, name="عميل الاستيراد")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مستورد",
            sku="IMP-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    # ---- أدوات بناء الشحنة ----

    def make_shipment(self, *, quantity="100", unit_price="10", rate="50", status=None, company=None, branch=None):
        company = company or self.company
        shipment = Shipment.objects.create(
            company=company,
            branch=branch if branch is not None else self.branch,
            supplier=self.supplier if company == self.company else None,
            reference="شحنة اختبار",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            bill_of_lading_no="BL-001",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal(rate),
            status=status or Shipment.Status.ARRIVED,
        )
        product = self.product
        if company != self.company:
            product = Product.objects.create(company=company, name="صنف الشركة الثانية", sku="OTH-1")
        ShipmentLine.objects.create(
            shipment=shipment,
            product=product,
            quantity=Decimal(quantity),
            unit_price=Decimal(unit_price),
        )
        return shipment

    def add_cost(self, shipment, kind, amount):
        return ShipmentCost.objects.create(shipment=shipment, kind=kind, amount=Decimal(amount))


class LandedCostTests(TradeBase):
    def test_receipt_posts_landed_cost_into_inventory_and_balanced_journal(self):
        shipment = self.make_shipment()
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        line = shipment.lines.get()
        # ١٠٠ × ١٠ دولار × ٥٠ = ٥٠٬٠٠٠ + ١٬٥٠٠ تكاليف = ٥١٬٥٠٠ ← ٥١٥ للوحدة.
        self.assertEqual(line.landed_unit_cost, Decimal("515.0000"))
        self.assertEqual(line.landed_total, Decimal("51500.00"))
        self.assertEqual(shipment.landed_total, Decimal("51500.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("51500.00"))
        self.assertIsNotNone(shipment.received_at)
        self.assertTrue(shipment.number.startswith("SHP-"))

        entry = shipment.journal_entry
        self.assertIsNotNone(entry)
        debits = entry.lines.aggregate(total=Sum("debit"))["total"]
        credits = entry.lines.aggregate(total=Sum("credit"))["total"]
        self.assertEqual(debits, credits)
        self.assertEqual(_balances(self.company, "1200"), Decimal("51500.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-50000.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1500.00"))

    def test_receipt_twice_is_refused(self):
        shipment = self.make_shipment()
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "استُلمت بالفعل"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_receipt_before_arrival_is_refused(self):
        shipment = self.make_shipment(status=Shipment.Status.DRAFT)
        with self.assertRaisesMessage(ValueError, "قبل وصول الشحنة"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_cost_allocation_by_value_and_remainder(self):
        shipment = self.make_shipment(quantity="10", unit_price="10", rate="10", status=Shipment.Status.DRAFT)
        second = Product.objects.create(company=self.company, name="صنف غالي", sku="IMP-2")
        ShipmentLine.objects.create(shipment=shipment, product=second, quantity=Decimal("10"), unit_price=Decimal("30"))
        self.add_cost(shipment, ShipmentCost.Kind.INSURANCE, "400")

        totals = allocate_costs(shipment)

        first_line, second_line = list(shipment.lines.order_by("id"))
        # قيمة البندين ١٬٠٠٠ و٣٬٠٠٠ — التوزيع بنسبة القيمة: ١٠٠ و٣٠٠.
        self.assertEqual(first_line.allocated_cost, Decimal("100.00"))
        self.assertEqual(second_line.allocated_cost, Decimal("300.00"))
        self.assertEqual(first_line.landed_unit_cost, Decimal("110.0000"))
        self.assertEqual(second_line.landed_unit_cost, Decimal("330.0000"))
        self.assertEqual(totals["landed_total"], Decimal("4400.00"))

    def test_allocation_by_quantity_method(self):
        shipment = self.make_shipment(quantity="10", unit_price="10", rate="10", status=Shipment.Status.DRAFT)
        shipment.allocation_method = Shipment.AllocationMethod.QUANTITY
        shipment.save(update_fields=["allocation_method"])
        second = Product.objects.create(company=self.company, name="صنف رخيص", sku="IMP-3")
        ShipmentLine.objects.create(shipment=shipment, product=second, quantity=Decimal("30"), unit_price=Decimal("10"))
        self.add_cost(shipment, ShipmentCost.Kind.INLAND, "400")

        allocate_costs(shipment)

        first_line, second_line = list(shipment.lines.order_by("id"))
        self.assertEqual(first_line.allocated_cost, Decimal("100.00"))
        self.assertEqual(second_line.allocated_cost, Decimal("300.00"))


class CustomsTests(TradeBase):
    def _declaration(self, shipment, *, duty="500", paid="450", vat="1000"):
        return CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-1",
            customs_office="الإسكندرية",
            declaration_date=datetime.date(2026, 12, 9),
            duty_amount=Decimal(duty),
            paid_duty=Decimal(paid),
            vat_amount=Decimal(vat),
            treasury_account=self.treasury,
        )

    # بند مراجعة التجارة الخارجية ١ (حرج): المدفوع فعلًا كان لا يُقيَّد نقدًا،
    # وفرق الرسم كان يُرحَّل مصروفًا فوق رسملته، فيبقى 2120 دائنًا بلا مقابل.
    def test_customs_posting_records_cash_paid_and_remaining_liability(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment)  # مستحق 500، مدفوع 450، ضريبة 1000 غير مدفوعة

        declaration = post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        self.assertEqual(declaration.status, CustomsDeclaration.Status.POSTED)
        entry = declaration.journal_entry
        self.assertEqual(
            entry.lines.aggregate(total=Sum("debit"))["total"],
            entry.lines.aggregate(total=Sum("credit"))["total"],
        )
        # ٤٥٠ نقدًا خرجت فعلًا (الرصيد الافتتاحي ١٠٠٬٠٠٠ ← ٩٩٬٥٥٠).
        self.assertEqual(_balances(self.company, "1000"), Decimal("99550.00"))
        # ضريبة المدخلات كاملة ١٠٠٠ مدين على 2100 — لا تُقاصّ بالالتزام.
        self.assertEqual(_balances(self.company, "2100"), Decimal("1000.00"))
        # الرسم لا يلمس 2120 وقت البيان: مدين على الحساب العابر 6100 (يُقاصّه
        # الاستلام)، والالتزام على 2120 هو غير المدفوع فقط: ٥٠ رسم + ١٠٠٠ ضريبة.
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1050.00"))
        self.assertEqual(_balances(self.company, "1230"), Decimal("500.00"))
        # لا شيء على 5990: الرسم لا يُرحَّل مصروفًا ثم يُرسمل مرة أخرى.
        self.assertEqual(_balances(self.company, "5990"), Decimal("0.00"))

        # بعد الاستلام: الرسم كله دخل المخزون، والباقي غير المدفوع (٥٠ رسمًا
        # + ١٠٠٠ ضريبة) يبقى ظاهرًا دائنًا على 2120 — لا يختفي.
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1050.00"))
        self.assertEqual(_balances(self.company, "2100"), Decimal("1000.00"))
        # الحساب العابر صفر بعد الاستلام — الرسم انتقل للمخزون مرة واحدة.
        self.assertEqual(_balances(self.company, "1230"), Decimal("0.00"))

    def test_fully_paid_declaration_leaves_no_liability_after_receipt(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, paid="500", vat="1000")
        declaration.paid_vat = Decimal("1000")
        declaration.save(update_fields=["paid_vat"])
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        self.assertEqual(_balances(self.company, "1000"), Decimal("98500.00"))
        self.assertEqual(_balances(self.company, "2100"), Decimal("1000.00"))

        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        # بعد الاستلام: الرسم كله رسمل داخل المخزون ولا يبقى التزام جمركي،
        # والحساب العابر يُقاصّ فيرجع صفرًا.
        self.assertEqual(_balances(self.company, "2120"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "1230"), Decimal("0.00"))

    def test_unpaid_declaration_posts_no_cash_and_full_liability(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, duty="500", paid="0", vat="1000")
        declaration.paid_vat = Decimal("0")
        declaration.save(update_fields=["paid_vat"])

        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        # لا نقد خرج: الرصيد الافتتاحي كما هو.
        self.assertEqual(_balances(self.company, "1000"), Decimal("100000.00"))
        # الالتزام على 2120: غير مدفوع ١٥٠٠ (٥٠٠ رسم + ١٠٠٠ ضريبة) — والرسم
        # مدين على الحساب العابر 6100 لا على 2120.
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1500.00"))
        self.assertEqual(_balances(self.company, "1230"), Decimal("500.00"))
        # ضريبة المدخلات كاملة مدينًا على 2100.
        self.assertEqual(_balances(self.company, "2100"), Decimal("1000.00"))

    def test_duty_is_posted_to_2120_once_across_declaration_and_receipt(self):
        """الرسم على 2120 مرة واحدة: كان يُدائن وقت البيان ووقت الاستلام معًا،
        فيتضاعف المستحق على المخلص بضعف الرسم."""
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, duty="500", paid="0", vat="0")
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        # بعد البيان: التزام ٥٠٠ فقط، والحساب العابر شايل الرسم.
        self.assertEqual(_balances(self.company, "2120"), Decimal("-500.00"))
        self.assertEqual(_balances(self.company, "1230"), Decimal("500.00"))

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        # بعد الاستلام: المخزون شايل ٥٠٠، والالتزام ٥٠٠ كما هو (مش ١٠٠٠)،
        # والحساب العابر صفر.
        self.assertEqual(_balances(self.company, "2120"), Decimal("-500.00"))
        self.assertEqual(_balances(self.company, "1230"), Decimal("0.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50500.00"))
        entry = shipment.journal_entry
        self.assertEqual(
            entry.lines.aggregate(total=Sum("debit"))["total"],
            entry.lines.aggregate(total=Sum("credit"))["total"],
        )

    def test_transit_account_keeps_duty_out_of_the_income_statement(self):
        """الرسم على حساب أصل عابر: قائمة الدخل ما تتغيرش بين البيان والاستلام."""
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, duty="500", paid="0", vat="1000")
        declaration.paid_vat = Decimal("0")
        declaration.save(update_fields=["paid_vat"])
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        # قبل الاستلام: الرسم على 1230 (أصل)، ومفيش أي مصروف جمركي في قائمة الدخل.
        self.assertEqual(_balances(self.company, "1230"), Decimal("500.00"))
        self.assertEqual(_balances(self.company, "6100"), Decimal("0.00"))

        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        # بعد الاستلام: الحساب العابر صفر (اتصفّر بالمبلغ المرحّل فعلًا)، والمخزون شايل الرسم.
        self.assertEqual(_balances(self.company, "1230"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "6100"), Decimal("0.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50500.00"))

    def test_declaration_refused_when_transit_account_is_not_linked(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment)
        self.company.customs_transit_account = None
        self.company.save(update_fields=["customs_transit_account"])

        with self.assertRaises(ValueError) as ctx:
            post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)
        self.assertIn("العابر", str(ctx.exception))
        declaration.refresh_from_db()
        self.assertEqual(declaration.status, CustomsDeclaration.Status.DRAFT)

    def test_receipt_without_declaration_accrues_the_duty_once(self):
        """بلا بيان: الرسم صفر، فمفيش أي أثر على الحساب العابر ولا التزام مزدوج."""
        shipment = self.make_shipment()
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")

        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        # بلا بيان الرسم صفر، فالتكاليف ١٥٠٠ (شحن ١٠٠٠ + جمرك ٥٠٠) تُستحق مرة واحدة على 2120.
        self.assertEqual(_balances(self.company, "1230"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1500.00"))

    def test_paid_above_assessed_is_refused(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, duty="500", paid="600")
        with self.assertRaisesMessage(ValueError, "أكبر من المستحق"):
            post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

    def test_customs_posted_twice_is_refused(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment)
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "مرحّل بالفعل"):
            post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

    def test_assessed_duty_is_part_of_landed_cost(self):
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, paid="500")
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        # ٥٠٬٠٠٠ بضاعة + ٥٠٠ رسم مستحق = ٥٠٬٥٠٠ ← ٥٠٥ للوحدة.
        self.assertEqual(shipment.lines.get().landed_unit_cost, Decimal("505.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50500.00"))

    def test_receipt_refused_while_declaration_is_draft(self):
        shipment = self.make_shipment()
        self._declaration(shipment)
        with self.assertRaisesMessage(ValueError, "اعتمد البيان الجمركي"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)


class IsolationTests(TradeBase):
    def test_shipment_of_another_company_is_refused_by_services(self):
        other = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other)
        activate_core_modules(other)
        activate_activity(other, "foreigntrade")
        foreign = self.make_shipment(company=other, branch=other.branches.filter(is_main=True).first())
        with self.assertRaisesMessage(ValueError, "لا تتبع الشركة النشطة"):
            receive_shipment(foreign.pk, company=self.company, actor=self.admin)

    def test_list_only_shows_own_company_shipments(self):
        self.make_shipment()
        other = create_company_with_setup(name="شركة ثالثة")
        seed_default_chart(other)
        activate_core_modules(other)
        activate_activity(other, "foreigntrade")
        self.make_shipment(company=other, branch=other.branches.filter(is_main=True).first())

        response = self.client.get("/api/foreigntrade/shipments/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        self.assertEqual(len(rows), 1)

    def test_branch_scope_refuses_other_branch(self):
        other_branch = self.company.branches.create(name="فرع ثانٍ")
        shipment = self.make_shipment(branch=other_branch)
        with self.assertRaisesMessage(ValueError, "من فرع آخر"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin, branch_scope=self.branch)

    def test_user_without_permission_is_refused(self):
        outsider = User.objects.create_user(
            username="trade-outsider",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        client = APIClient()
        client.force_authenticate(user=outsider)
        self.assertEqual(client.get("/api/foreigntrade/shipments/").status_code, 403)


class SalesAndProfitabilityTests(TradeBase):
    def _received_shipment(self):
        shipment = self.make_shipment()
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_invoice_from_shipment_and_profitability(self):
        shipment = self._received_shipment()
        line = shipment.lines.get()

        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[{"shipment_line": line.pk, "quantity": "40", "unit_price": "700"}],
            actor=self.admin,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 15),
        )

        self.assertEqual(invoice.status, SalesInvoice.Status.DRAFT)
        self.assertEqual(invoice.subtotal, Decimal("28000.00"))
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.admin)

        report = shipment_profitability(shipment)
        self.assertEqual(report["revenue"], "28000.00")
        self.assertEqual(report["cogs"], "20600.00")  # ٤٠ × ٥١٥
        self.assertEqual(report["gross_profit"], "7400.00")
        self.assertEqual(report["remaining_quantity"], "60.000")

    def test_invoice_above_remaining_quantity_is_refused(self):
        shipment = self._received_shipment()
        line = shipment.lines.get()
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            create_invoice_from_shipment(
                shipment.pk,
                company=self.company,
                lines=[{"shipment_line": line.pk, "quantity": "120", "unit_price": "700"}],
                actor=self.admin,
                customer=self.customer,
            )

    def test_invoice_before_receipt_is_refused(self):
        shipment = self.make_shipment()
        line = shipment.lines.get()
        with self.assertRaisesMessage(ValueError, "لم تُستلم"):
            create_invoice_from_shipment(
                shipment.pk,
                company=self.company,
                lines=[{"shipment_line": line.pk, "quantity": "1", "unit_price": "700"}],
                actor=self.admin,
                customer=self.customer,
            )


class LetterOfCreditTests(TradeBase):
    def test_letter_of_credit_has_no_journal_entry(self):
        shipment = self.make_shipment()
        before = JournalEntry.objects.filter(company=self.company).count()
        LetterOfCredit.objects.create(
            company=self.company,
            branch=self.branch,
            number="LC-2026-1",
            bank_name="بنك مصر",
            supplier=self.supplier,
            shipment=shipment,
            amount=Decimal("10000"),
            open_date=datetime.date(2026, 12, 1),
            expiry_date=datetime.date(2027, 3, 1),
            status=LetterOfCredit.Status.OPEN,
        )
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before)

    def test_letter_of_credit_needs_number(self):
        shipment = self.make_shipment()
        letter = LetterOfCredit(
            company=self.company, branch=self.branch, number="  ", bank_name="بنك مصر", shipment=shipment
        )
        with self.assertRaisesMessage(Exception, "رقم الاعتماد"):
            letter.full_clean()


class ApiFlowTests(TradeBase):
    def test_dispatch_arrive_receive_through_api(self):
        shipment = self.make_shipment(status=Shipment.Status.DRAFT)
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1000")

        response = self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/dispatch/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/arrive/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/receive/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], Shipment.Status.CLEARED)

        # الاستلام الثاني يرد 400 برسالة عربية لا 500.
        response = self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/receive/", {}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_line_cannot_be_added_to_received_shipment(self):
        shipment = self.make_shipment()
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        response = self.client.post(
            "/api/foreigntrade/shipment-lines/",
            {"shipment": shipment.pk, "product": self.product.pk, "quantity": "1", "unit_price": "10"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_cancel_received_shipment_is_refused(self):
        shipment = self.make_shipment()
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "لا تُلغى"):
            cancel_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_arrive_records_date_and_status(self):
        shipment = self.make_shipment(status=Shipment.Status.DRAFT)
        shipment = arrive_shipment(
            shipment.pk, company=self.company, actor=self.admin, arrival_date=datetime.date(2026, 12, 12)
        )
        self.assertEqual(shipment.status, Shipment.Status.ARRIVED)
        self.assertEqual(shipment.arrival_date, datetime.date(2026, 12, 12))
