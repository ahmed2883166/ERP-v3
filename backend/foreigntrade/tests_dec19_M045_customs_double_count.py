"""M-045 — الرسم الجمركي يُحسب مرتين: بند تكلفة «رسوم جمركية» + بيان جمركي.

`Shipment.costs_total` يجمع كل بنود التكلفة بما فيها بند نوعه CUSTOMS،
و`Shipment.customs_duty` يضيف رسم البيان الجمركي المستحق فوقها. فشحنة
بند تكلفتها «رسوم جمركية ٥٠٠» وبيانها «رسم مستحق ٥٠٠» كانت تُرسمل
١٬٠٠٠ جمارك في المخزون — الرسم الواحد مرتين — بلا تحذير.

الصواب: مصدر واحد للرسم. بند تكلفة CUSTOMS مع بيان برسم مستحق يُرفض
وقت التوزيع/الاستلام وعند ترحيل البيان، ويُترك للمستخدم يختار واحدًا.
شحنة بلا بيان تبقى تسجّل الجمارك بند تكلفة كما هي.

الاختبارات الثلاثة الأولى تفشل على الكود القديم: لا شيء يرفض.
"""

from decimal import Decimal

from retail.costing import stock_value

from .models import CustomsDeclaration, Shipment, ShipmentCost
from .services import allocate_costs, post_customs_declaration, receive_shipment
from .tests import TradeBase


class CustomsDoubleCountTests(TradeBase):
    def _declaration(self, shipment, *, duty="500"):
        return CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-DUP",
            customs_office="الإسكندرية",
            declaration_date=shipment.arrival_date,
            duty_amount=Decimal(duty),
            paid_duty=Decimal(duty),
            vat_amount=Decimal("0"),
            # ترحيل البيان بقى يشترط حساب السداد صراحةً (المدفوع يُقيَّد نقدًا).
            treasury_account=self.treasury,
        )

    def test_allocate_refused_when_duty_is_recorded_twice(self):
        shipment = self.make_shipment(status=Shipment.Status.DRAFT)
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")
        self._declaration(shipment, duty="500")

        with self.assertRaisesMessage(ValueError, "الرسم الجمركي مسجَّل مرتين"):
            allocate_costs(shipment)

    def test_receipt_refused_when_duty_is_recorded_twice(self):
        """البيان اترحّل الأول، وبعده اتضاف بند تكلفة جمارك — الاستلام يرفض."""
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, duty="500")
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.CUSTOMS, amount=Decimal("500"))

        with self.assertRaisesMessage(ValueError, "الرسم الجمركي مسجَّل مرتين"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertIsNone(shipment.lines.get().landed_unit_cost or None)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0"))

    def test_posting_declaration_refused_when_customs_cost_line_exists(self):
        shipment = self.make_shipment()
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")
        declaration = self._declaration(shipment, duty="500")

        with self.assertRaisesMessage(ValueError, "الرسم الجمركي مسجَّل مرتين"):
            post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

    def test_declaration_alone_still_capitalizes_duty_once(self):
        """المسار المشروع لم يُغلق: البيان وحده مصدر الرسم — ٥٠٬٥٠٠ لا ٥١٬٠٠٠."""
        shipment = self.make_shipment()
        declaration = self._declaration(shipment, duty="500")
        post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertEqual(shipment.lines.get().landed_unit_cost, Decimal("505.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50500.00"))
