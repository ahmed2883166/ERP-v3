"""عكس تبديل المورّد بتاريخ واحد للطرفين (١ يناير).

`reverse_supplier_exchange` كان يمرّر `entry_date` لعكس فاتورة البديل وحده،
وعكس مرتجع الشراء يقع بتاريخ اليوم. فطرفا التبديل يقعان في فترتين مختلفتين
ويختلف التقرير بينهما رغم أنهما مستند واحد.

التاريخ لا يختلف عن اليوم في الاختبار (لا يُرحَّل مستند بتاريخ مستقبلي،
وفترة الأمس مقفلة بعد عبور السنة)، فيُثبت التمرير نفسه: تاريخ العكس يجب
أن يصل لعكس المرتجع كما وصل لعكس الفاتورة.
"""

from unittest.mock import patch

from django.utils import timezone
from purchasing import services as purchasing_services
from purchasing.services import post_supplier_exchange, reverse_supplier_exchange
from purchasing.tests_supplier_exchange import SupplierExchangeTests


class ExchangeReversalEntryDateTests(SupplierExchangeTests):
    def test_the_reversal_date_reaches_both_sides(self):
        exchange = post_supplier_exchange(self._exchange(), created_by=self.user)
        today = timezone.localdate()
        captured = {}
        real = purchasing_services.reverse_purchase_return

        def spy(pr, user=None, *, entry_date=None):
            captured["entry_date"] = entry_date
            return real(pr, user=user, entry_date=entry_date)

        with patch.object(purchasing_services, "reverse_purchase_return", side_effect=spy):
            reverse_supplier_exchange(exchange, created_by=self.user, reason="تصحيح تاريخ", entry_date=today)

        self.assertEqual(
            captured.get("entry_date"),
            today,
            "تاريخ العكس لازم يوصل لعكس مرتجع الشراء زي ما وصل لعكس فاتورة البديل",
        )
