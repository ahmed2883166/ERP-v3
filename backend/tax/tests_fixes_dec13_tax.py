"""بنود قائمة 13 ديسمبر — الضرائب (1، 2، 7، 8).

1) ضريبة فاتورة الزيارة الطبية ترحّل على 2100 وكانت خارج الإقرار.
2+7) تقرير خصم المنبع كان يتجاهل المرتجعات، فيختلف المستحق في التقرير
     عن رصيد 2130/1140 في الدفتر.
8) التسوية اليدوية للإقرار كانت تُدفع كاملة على 2100 فتُبقي بقية في
   الحساب بقيمة التسوية (وهي ليست قيدًا في الدفاتر).
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account
from medical.models import MedicalInvoiceAdjustmentItem, Patient
from medical.tests import MedicalBase
from reports.services import sales_tax
from tax.services import vat_preview, withholding_tax_report


def _period_of(day):
    start = day.replace(day=1)
    end = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    return start, end


def _balance(company, code):
    """رصيد حساب (مدين − دائن) من سطور القيود المرحّلة — صفر إن لم يُنشأ."""
    from accounting.models import ChartOfAccount

    account = ChartOfAccount.objects.filter(company=company, code=code).first()
    if account is None:
        return Decimal("0.00")
    lines = JournalLine.objects.filter(entry__company=company, account=account).select_related("entry")
    total = Decimal("0")
    for line in lines:
        if line.entry.status != "POSTED":
            continue
        total += (line.debit or Decimal("0")) - (line.credit or Decimal("0"))
    return total.quantize(Decimal("0.01"))


class MedicalInvoiceInVatReturnTests(MedicalBase):
    """بند 1: ضريبة الزيارة الطبية تدخل إقرار الشهر نفسه."""

    def setUp(self):
        super().setUp()
        patient = Patient.objects.get(pk=self.patient["id"])
        self.add_item = MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=patient,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )

    def _posted_invoice(self):
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "0", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/medical/visit-invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_visit_tax_reaches_the_return(self):
        invoice = self._posted_invoice()
        self.assertEqual(Decimal(invoice["tax_total"]), Decimal("70.00"))
        start, end = _period_of(datetime.date.fromisoformat(self.today))
        preview = vat_preview(self.company, start, end)
        # الضريبة 70 على 2100 — ولا بد أن تظهر مخرجات في الإقرار نفسه.
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("70.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("70.00"))
        by_code = preview["by_code"]
        medical_rows = [row for row in by_code["output"]["rows"] if row["name"] == "فواتير زيارات طبية"]
        self.assertEqual(len(medical_rows), 1)
        self.assertEqual(Decimal(medical_rows[0]["tax"]), Decimal("70.00"))
        self.assertEqual(Decimal(medical_rows[0]["base"]), Decimal("500.00"))
        # تفصيلة الأكواد تطابق إجمالي الإقرار (لا صفوف ضائعة ولا مضاعفة).
        self.assertEqual(Decimal(by_code["output"]["total_tax"]), Decimal("70.00"))
        # صافي الإقرار يطابق رصيد 2100 في الدفتر.
        self.assertEqual(_balance(self.company, "2100"), Decimal("-70.00"))

    def test_reversed_visit_invoice_leaves_the_return(self):
        invoice = self._posted_invoice()
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        start, end = _period_of(datetime.date.fromisoformat(self.today))
        preview = vat_preview(self.company, start, end)
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("0.00"))

    def test_sales_tax_monthly_carries_medical_tax(self):
        self._posted_invoice()
        start, end = _period_of(datetime.date.fromisoformat(self.today))
        summary = sales_tax(self.company, start, end)
        self.assertEqual(Decimal(summary["output"]["medical_tax"]), Decimal("70.00"))
        month = start.strftime("%Y-%m")
        row = next(r for r in summary["monthly"] if r["month"] == month)
        self.assertEqual(Decimal(row["output_tax"]), Decimal("70.00"))


class WithholdingReportReturnsTests(TestCase):
    """بندان 2 و7: تقرير خصم المنبع يخصم المرتجعات فيطابق الدفتر."""

    def setUp(self):
        from tax.tests import VatReturnTests

        VatReturnTests.setUp(self)

    def _post_purchase(self, *args, **kwargs):
        from tax.tests import VatReturnTests

        return VatReturnTests._post_purchase(self, *args, **kwargs)

    def _post_invoice_with_wht(self, wht_rate="3"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "wht_rate": wht_rate,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return invoice_id

    def _post_full_return(self, invoice_id):
        from purchasing.models import PurchaseInvoice

        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": invoice.pk,
            "return_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": "1",
                    "unit_cost": "1000",
                    "tax_rate": "14",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_return_nets_the_withholding_out(self):
        invoice_id = self._post_invoice_with_wht()
        report = withholding_tax_report(self.company, self.start_of_month, self.end_of_month)
        self.assertEqual(Decimal(report["totals"]["supplier_wht"]), Decimal("30.00"))
        self._post_full_return(invoice_id)
        report = withholding_tax_report(self.company, self.start_of_month, self.end_of_month)
        # الفاتورة 30 − المرتجع 30 = صفر، وهو رصيد 2130 بعد قيد المرتجع.
        self.assertEqual(Decimal(report["totals"]["supplier_wht"]), Decimal("0.00"))
        self.assertEqual(_balance(self.company, "2130"), Decimal("0.00"))

    def test_partial_return_nets_part_of_the_withholding(self):
        invoice_id = self._post_invoice_with_wht()
        from purchasing.models import PurchaseInvoice

        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": invoice.pk,
            "return_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": "0.4",
                    "unit_cost": "1000",
                    "tax_rate": "14",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        report = withholding_tax_report(self.company, self.start_of_month, self.end_of_month)
        self.assertEqual(Decimal(report["totals"]["supplier_wht"]), Decimal("18.00"))
        # 2130 دائن (30 − 12) = 18، والتقرير يقول 18.
        self.assertEqual(_balance(self.company, "2130"), Decimal("-18.00"))

    @property
    def start_of_month(self):
        return self.month_start

    @property
    def end_of_month(self):
        return self.month_end


class ManualVatAdjustmentSettlementTests(TestCase):
    """بند 8: التسوية اليدوية لا تترك بقية في 2100."""

    def setUp(self):
        from tax.tests import VatReturnTests

        VatReturnTests.setUp(self)

    def _post_purchase(self, *args, **kwargs):
        from tax.tests import VatReturnTests

        return VatReturnTests._post_purchase(self, *args, **kwargs)

    def test_adjustment_is_posted_apart_and_2100_closes(self):
        self._post_purchase()
        start, end = _period_of(self.today)
        resp = self.client.post(
            "/api/tax/vat-returns/",
            {"period_start": str(start), "period_end": str(end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        vat_id = resp.data["id"]
        resp = self.client.patch(
            f"/api/tax/vat-returns/{vat_id}/",
            {"adjustment": "40", "adjustment_reason": "تسوية يدوية"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["net_payable"]), Decimal("-100.00"))
        resp = self.client.post(f"/api/tax/vat-returns/{vat_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat_id}/settle/",
            {"treasury_account": self.cash.pk, "settlement_date": str(self.today), "allow_credit_refund": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # 2100 كان دائنًا 140 (ضريبة مدخلات) ويُقفل بالكامل.
        self.assertEqual(_balance(self.company, "2100"), Decimal("0.00"))
        # التسوية اليدوية ظهرت صريحة على 5990 (مدين 40).
        self.assertEqual(_balance(self.company, "5990"), Decimal("40.00"))
        self.cash.refresh_from_db()
        # قبض 100 (صافي الإقرار) لا 140.
        self.assertEqual(self.cash.current_balance, Decimal("100100.00"))

    def test_zero_adjustment_keeps_single_line_settlement(self):
        self._post_purchase()
        start, end = _period_of(self.today)
        vat = self.client.post(
            "/api/tax/vat-returns/",
            {"period_start": str(start), "period_end": str(end)},
            format="json",
        )
        vat_id = vat.data["id"]
        self.client.post(f"/api/tax/vat-returns/{vat_id}/submit/", {}, format="json")
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat_id}/settle/",
            {"treasury_account": self.cash.pk, "settlement_date": str(self.today), "allow_credit_refund": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_balance(self.company, "2100"), Decimal("0.00"))
        self.assertEqual(_balance(self.company, "5990"), Decimal("0.00"))
