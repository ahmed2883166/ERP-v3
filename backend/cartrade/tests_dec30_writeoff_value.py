"""بند ١١ (مسح الموديولات): قيمة الشطب = مدين سطر 5200 وحده.

قيمة العربية العائدة للمخزون كانت مجموع كل مدين في قيد الشطب. أي سطر مدين
إضافي (تسوية، فرق تكلفة) كان يضخّم قيمة المخزون العائد.
"""

from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import get_account
from cartrade.services import reverse_write_off_damaged_vehicle, write_off_damaged_vehicle
from retail.models import Stock

from . import tests_car_write_off as _write_off_base


class WriteOffValueTests(_write_off_base.VehicleWriteOffTests):
    def test_reversal_ignores_other_debit_lines_in_the_entry(self):
        damaged = self.receive("WV1", "240000")
        _vehicle, _written, entry = write_off_damaged_vehicle(damaged, reason="حادث", user=self.user)
        # سطر مدين إضافي على القيد نفسه (تسوية/فرق): لا يخص قيمة العربية.
        JournalLine.objects.create(
            entry=entry,
            account=get_account(self.company, "6300"),
            debit=Decimal("50000"),
            credit=Decimal("0"),
            description="فرق تسوية لا يخص قيمة العربية",
        )
        _, value = reverse_write_off_damaged_vehicle(damaged, reason="شطب بالخطأ", user=self.user)
        self.assertEqual(value, Decimal("240000.00"), "قيمة العربية لا تتضخم بسطر مدين آخر")
        stock = Stock.objects.get(company=self.company, product=self.product)
        self.assertEqual(stock.quantity, Decimal("1"))
