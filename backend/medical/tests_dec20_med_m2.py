"""MED-M2 (عالي): حساب بند الإضافة/الخصم الطبي غير مقيد.

إضافة 1,000 على حساب 3200 كانت تُقيَّد دائنًا على حقوق الملكية: البند
يخرج من قائمة الدخل أصلًا ويزيد حقوق الملكية. الحارس: إضافة ⇒ إيراد
فقط (4xxx)، خصم ⇒ إيراد أو مصروف (4xxx/6xxx)، وأصول/خصوم/حقوق ملكية
ممنوعة في الاتنين — على السيرفر (مسلسل + خدمة الترحيل) لا في الشاشة.
"""

from decimal import Decimal

from accounting.services import get_account
from medical.models import MedicalInvoiceAdjustmentItem, Patient, VisitInvoice

from .tests import MedicalBase, journal_lines


class AdjustmentAccountWhitelistTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.patient_obj = Patient.objects.get(pk=self.patient["id"])
        self.equity = get_account(self.company, "3200")
        self.revenue = get_account(self.company, "4200")
        self.expense = get_account(self.company, "6100")
        self.medical_revenue = get_account(self.company, "4310")

    def _create_item(self, kind, account, name="بند"):
        return self.client.post(
            "/api/medical/invoice-adjustment-items/",
            {
                "patient": self.patient_obj.pk,
                "name": name,
                "kind": kind,
                "calc_type": "FIXED",
                "value": "1000",
                "account": account.pk,
            },
            format="json",
        )

    def test_addition_on_equity_account_is_refused(self):
        resp = self._create_item("ADDITION", self.equity)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("account", resp.data)
        self.assertFalse(MedicalInvoiceAdjustmentItem.objects.filter(patient=self.patient_obj).exists())

    def test_deduction_on_equity_account_is_refused(self):
        resp = self._create_item("DEDUCTION", self.equity)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("account", resp.data)

    def test_deduction_on_liability_account_is_refused(self):
        resp = self._create_item("DEDUCTION", get_account(self.company, "2100"))
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_addition_on_revenue_and_deduction_on_revenue_or_expense_accepted(self):
        self.assertEqual(self._create_item("ADDITION", self.revenue).status_code, 201)
        self.assertEqual(self._create_item("DEDUCTION", self.medical_revenue, name="خصم حملة").status_code, 201)
        self.assertEqual(self._create_item("DEDUCTION", self.expense, name="تكلفة محمّلة").status_code, 201)

    def test_patch_to_equity_account_is_refused(self):
        created = self._create_item("ADDITION", self.revenue)
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(
            f"/api/medical/invoice-adjustment-items/{created.data['id']}/",
            {"account": self.equity.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        item = MedicalInvoiceAdjustmentItem.objects.get(pk=created.data["id"])
        self.assertEqual(item.account_id, self.revenue.pk)

    def test_posting_refuses_item_created_outside_the_api(self):
        # بند قديم/مُدخل من الشل مباشرة يتجاوز المسلسل — الترحيل نفسه يرفضه.
        MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=self.patient_obj,
            name="إضافة على حقوق الملكية",
            kind=MedicalInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=MedicalInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("1000"),
            account=self.equity,
            apply_by_default=True,
        )
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "10000", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = VisitInvoice.objects.get(pk=resp.data["id"])
        posted = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, VisitInvoice.Status.DRAFT)
        self.assertIsNone(invoice.journal_entry_id)
        # لم يُقيَّد شيء على 3200 ولا على الإيراد.
        self.assertEqual(journal_lines(invoice.journal_entry) if invoice.journal_entry_id else {}, {})

    def test_whitelisted_item_posts_normally(self):
        MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=self.patient_obj,
            name="إضافة خدمة",
            kind=MedicalInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=MedicalInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("1000"),
            account=self.revenue,
            apply_by_default=True,
        )
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "10000", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = VisitInvoice.objects.get(pk=resp.data["id"])
        posted = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        invoice.refresh_from_db()
        lines = journal_lines(invoice.journal_entry)
        # الإضافة دائن إيراد 1,000 والإيراد الأساسي 10,000.
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertEqual(lines["4310"], (Decimal("0.00"), Decimal("10000.00")))
