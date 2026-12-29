"""تطابق أرقام تقرير ربح البوليصة: يطبع التقرير كاملًا (كل صف وكل إجمالي)
بصيغة JSON مرتبة المفاتيح لمقارنة النسخة القديمة بالجديدة على نفس البيانات.

يُشغَّل مرتين: مرة على الكود القديم ومرة على الجديد، ثم يُقارن الملفان حرفيًا.
مسار الخرج من المتغير PARITY_OUT (افتراضي /tmp/waybill_parity.json).
"""

import datetime
import json
import os
from decimal import Decimal

from accounting.services import get_account, post_journal
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice

from .models import Waybill
from .services import waybill_profit_report
from .tests import LogisticsBase


def _plain(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class WaybillProfitParityDump(LogisticsBase):
    def _extras_payment_entry(self, waybill, amount="150"):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="دفع إضافات بوليصة",
            lines=[
                {"account": get_account(self.company, "6100"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.admin,
            source_type="waybill_extras_payment",
            source_id=str(waybill["id"]),
        )

    def _invoice_with_delivery(self, first_id, second_id):
        customer = create_customer_with_opening(company=self.company, name="عميل فاتورة", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="نقل مفوتر",
            sku="TR-PARITY",
            purchase_price=Decimal("0"),
            sale_price=Decimal("10000"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-PARITY-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_price=Decimal("10000"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.admin)
        invoice.refresh_from_db()
        for waybill_id in (first_id, second_id):
            Waybill.objects.filter(pk=waybill_id).update(sales_invoice=invoice)
        delivery = post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="تسليم بوليصة (إيراد غير مفوتر)",
            lines=[
                {"account": get_account(self.company, "1230"), "debit": Decimal("6000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4010"), "debit": Decimal("0"), "credit": Decimal("6000")},
            ],
            created_by=self.admin,
            source_type="waybill_delivery",
            source_id=str(first_id),
        )
        Waybill.objects.filter(pk=first_id).update(unbilled_revenue_journal=delivery)

    def test_dump_report(self):
        first = self.waybill()
        second = self.waybill(owner_price="7500", pricing_mode="SPREAD")
        third = self.waybill(pricing_mode="COMMISSION", commission_rate="10", owner_price="9000", client_price="9000")
        fourth = self.waybill(pickup_date=str(self.today - datetime.timedelta(days=40)))

        self.add_addition(first["id"], bearer="CLIENT", amount="200")
        self.add_addition(first["id"], bearer="USER", amount="120", paid_by="OWNER")
        self.add_addition(third["id"], bearer="CLIENT", amount="75")
        self._extras_payment_entry(first)

        # سيناريو مفوتر ومسلَّم: يمرّ على توزيع إيراد الفاتورة على البوالص
        # ووزن قيد التسليم (weight_basis=ledger) لا على سعر المستند وحده.
        self._invoice_with_delivery(first["id"], second["id"])

        payloads = {
            "all": waybill_profit_report(self.company),
            "range": waybill_profit_report(
                self.company,
                date_from=self.today - datetime.timedelta(days=45),
                date_to=self.today,
            ),
            "branch": waybill_profit_report(self.company, branch=self.branch),
            "ids": [first["id"], second["id"], third["id"], fourth["id"]],
        }
        out = os.environ.get("PARITY_OUT", "/tmp/waybill_parity.json")
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(_plain(payloads), handle, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"\n[parity] wrote {out}")
