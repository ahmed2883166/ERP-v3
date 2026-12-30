"""٣٠ ديسمبر — ضريبة طلبات المطعم على حساب الضريبة المربوط.

العيب (دفعة ٢١٠٠، تقرير مراجعة ٢٩/١٢): `restaurant.services` كانت تُقيّد
ضريبة الطلب على ٢١٠٠ المحفور بينما إقرار الضريبة يُقرأ من ربط الشركة،
فشركة ربطت ضريبتها على حساب آخر تُرحّل ضريبة مطعمها على حساب لا يقرأه
الإقرار — وتبقى الضريبة المربوطة صفرًا.

القاعدة: `vat_account(company)` — الربط أولًا، و٢١٠٠ سقوط أخير.
"""

from decimal import Decimal

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import get_account
from restaurant.models import RestaurantOrder, RestaurantOrderLine
from restaurant.services import post_restaurant_order
from restaurant.tests import make_company
from django.test import TestCase


class RestaurantVatLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def _link_vat(self):
        account = ChartOfAccount.objects.create(
            company=self.company,
            code="2197",
            name_ar="ضريبة مطاعم مربوطة",
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = account
        settings_row.save(update_fields=["input_vat_account"])
        return account

    def _order(self):
        order = RestaurantOrder.objects.create(
            company=self.company,
            branch=self.branch,
            table_number="5",
            status=RestaurantOrder.Status.PAID,
        )
        RestaurantOrderLine.objects.create(
            order=order,
            description="طبق مشكل",
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        return order

    def _entry_rows(self, order):
        order.refresh_from_db()
        entry = order.treasury_transaction.journal_entry
        self.assertIsNotNone(entry)
        return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}

    def test_order_tax_goes_to_the_linked_vat_account(self):
        self._link_vat()
        order = self._order()

        post_restaurant_order(order, user=self.user)

        rows = self._entry_rows(order)
        self.assertEqual(rows.get("2197"), (Decimal("0.00"), Decimal("28.00")))
        self.assertNotIn("2100", rows)

    def test_order_tax_falls_back_to_2100_without_a_link(self):
        order = self._order()

        post_restaurant_order(order, user=self.user)

        rows = self._entry_rows(order)
        self.assertEqual(rows.get("2100"), (Decimal("0.00"), Decimal("28.00")))
        self.assertEqual(get_account(self.company, "2100").code, "2100")
