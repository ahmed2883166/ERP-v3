"""مسار فشل إنشاء إقرار القيمة المضافة: رسالة عربية لا استثناء برمجي.

الثغرة: لو فشل الحفظ بـIntegrityError لسبب غير قيد (company, period_key)،
كان الكود يقرأ الإقرار المفترض فيجده None ثم ينفجر على `obj.get_status_display()`
بـAttributeError — خطأ 500 غامض بدل رسالة يفهمها المحاسب.
"""

from unittest import mock

from django.db import IntegrityError

from tax.models import VatReturn
from tax.services import create_vat_return
from tax.tests import VatReturnTests


class VatReturnCreateErrorPathTests(VatReturnTests):
    def test_integrity_failure_without_existing_return_raises_arabic_value_error(self):
        preview = {
            "period_key": "2026-11",
            "opening_balance": "0.00",
            "output_tax": "0.00",
            "input_tax": "0.00",
            "net_payable": "0.00",
            "other_movements": "0.00",
        }
        with mock.patch("tax.services.vat_preview", return_value=preview):
            with mock.patch.object(VatReturn.objects, "get_or_create", side_effect=IntegrityError("boom")):
                with mock.patch.object(VatReturn.objects, "filter") as filtered:
                    filtered.return_value.first.return_value = None
                    with self.assertRaisesMessage(ValueError, "تعذّر إنشاء إقرار"):
                        create_vat_return(self.company, self.month_start, self.month_end, user=self.user)

    def test_existing_return_still_reports_its_status(self):
        first = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        with self.assertRaisesMessage(ValueError, "يوجد إقرار بالفعل"):
            create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(VatReturn.objects.filter(pk=first.pk).count(), 1)
