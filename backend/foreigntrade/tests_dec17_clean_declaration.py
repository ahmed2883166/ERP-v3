"""بيان جمركي بلا مبالغ (إعفاء): يُرحَّل ويُفسح استلام الشحنة.

البيان الجمركي مستند فسح لا مستند مالي: إعفاء كامل يعني صفر ضريبة وصفر
فرق رسم، ولا شيء يُقيّد في الدفاتر — لكنه يظل بيانًا معتمدًا يجب أن
يُغلق، وإلا بقيت الشحنة لا تُستلم أبدًا (الاستلام يرفض بيانًا مسودة).
"""

import datetime
from decimal import Decimal

from foreigntrade.models import CustomsDeclaration
from foreigntrade.services import post_customs_declaration, receive_shipment

from .tests import CustomsTests


class CleanCustomsDeclarationTests(CustomsTests):
    def _clean_declaration(self, shipment):
        return CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-CLEAN",
            customs_office="الإسكندرية",
            declaration_date=datetime.date(2026, 12, 9),
            duty_amount=Decimal("0"),
            paid_duty=Decimal("0"),
            vat_amount=Decimal("0"),
        )

    def test_declaration_without_amounts_posts_without_journal(self):
        shipment = self.make_shipment()
        declaration = self._clean_declaration(shipment)

        declaration = post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        self.assertEqual(declaration.status, CustomsDeclaration.Status.POSTED)
        self.assertIsNone(declaration.journal_entry)
        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertIsNotNone(received.received_at)
