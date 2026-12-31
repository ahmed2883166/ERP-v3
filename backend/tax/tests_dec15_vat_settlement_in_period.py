"""إقرار القيمة المضافة: سداد/استرداد إقرار الشهر السابق داخل الشهر الحالي.

المعاينة كانت تقرأ 2100 قبل أول يوم في الشهر ثم تضيف ضريبة فواتير الشهر،
فتُغفل قيد السداد الواقع داخل الشهر فيُعاد إظهار المستحق المسدد:
إقرار يناير 1,000، سُدّد في فبراير 1,000، فواتير فبراير 300 → الصح 300
والمعاينة كانت تخرج 1,300.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import override_settings

from tax.services import create_vat_return, settle_vat_return, submit_vat_return, vat_preview
from tax.tests import VatReturnTests


def _next_month(day):
    year = day.year + (day.month // 12)
    month = day.month % 12 + 1
    start = datetime.date(year, month, 1)
    end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    return start, end


# الساعة مثبتة بعد شهرين من اليوم: التست بيسدّد إقرار ديسمبر في يناير
# التالي، ويوم أول يناير يُرفض تاريخ السداد كتاريخ مستقبلي.
LATE_CLOCK = datetime.date.today() + datetime.timedelta(days=70)


@override_settings(TEST_TODAY=LATE_CLOCK)
class VatSettlementInsidePeriodTests(VatReturnTests):
    def setUp(self):
        VatReturnTests.setUp(self)
        from retail.costing import receive_stock
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=self.month_start - datetime.timedelta(days=1),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("50"),
            created_by=self.user,
        )

    def _sales_invoice(self, invoice_date, unit_price, tax_rate="14", qty="1"):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                "lines": [
                    {"product": self.product.pk, "quantity": qty, "unit_price": unit_price, "tax_rate": tax_rate}
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_previous_month_settlement_inside_the_month_is_not_counted_twice(self):
        from partners.services import create_customer_with_opening

        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        # يناير: مخرجات 1,000 (فاتورة 7,142.86 × 14% ≈ 1,000) — نضبط بالضبط
        # عبر فاتورة صافية 7,142.86 لتكون الضريبة 1,000.00.
        self._sales_invoice(self.today, "7142.86")
        january = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(january.net_payable, Decimal("1000.00"))
        submit_vat_return(january, user=self.user)

        feb_start, feb_end = _next_month(self.month_end)
        # السداد الفعلي داخل فبراير.
        settle_vat_return(
            january,
            treasury_account=self.cash,
            settlement_date=feb_start + datetime.timedelta(days=9),
            user=self.user,
        )
        # فواتير فبراير: صافي ضريبة 300.
        self._sales_invoice(feb_start + datetime.timedelta(days=4), "2142.86")
        preview = vat_preview(self.company, feb_start, feb_end)
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("300.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("300.00"))
        february = create_vat_return(self.company, feb_start, feb_end, user=self.user)
        self.assertEqual(february.net_payable, Decimal("300.00"))

    def test_previous_credit_refund_inside_the_month_is_counted_once(self):
        # يناير: رصيد دائن 1,000 (مدخلات أكبر) يُسترد نقدًا في فبراير.
        self._post_purchase(unit_cost="7142.86", tax_rate="14")
        january = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(january.net_payable, Decimal("-1000.00"))
        submit_vat_return(january, user=self.user)
        feb_start, feb_end = _next_month(self.month_end)
        settle_vat_return(
            january,
            treasury_account=self.cash,
            settlement_date=feb_start + datetime.timedelta(days=9),
            user=self.user,
            allow_credit_refund=True,
        )
        from partners.services import create_customer_with_opening

        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self._sales_invoice(feb_start + datetime.timedelta(days=4), "2142.86")
        preview = vat_preview(self.company, feb_start, feb_end)
        # الرصيد الدائن استُرد نقدًا، فلا يبقى في الافتتاحي.
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("300.00"))
