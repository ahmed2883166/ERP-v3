"""المورّد والعملة على المصروف المقدم (قرار أحمد: M-009 + مورد وعملة).

حقلان اختياريان: المورّد (لمطابقة كشف حسابه) والعملة (عملة الالتزام). بلا
عملة = عملة الشركة. لا تحويل عملات هنا — القيد يُرحَّل بمبلغ المستند كما هو،
والفروق عملة شغل منفصل.
"""

from core.models import Currency, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.models import Supplier

from .models import Prepayment
from .tests import AccrualsTestBase


class PrepaymentSupplierCurrencyTests(AccrualsTestBase):
    def setUp(self):
        super().setUp()
        self.supplier = Supplier.objects.create(company=self.company, name="مورد الإيجار")
        self.usd = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار أمريكي"})[0]

    def test_prepayment_carries_supplier_and_company_currency(self):
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": "12000",
                "months": 12,
                "start_month": "2025-01-01",
                "description": "إيجار سنة",
                "treasury_account": self.cash.pk,
                "record_date": "2025-01-01",
                "supplier": self.supplier.pk,
                "currency": self.company.currency_id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["supplier"], self.supplier.pk)
        self.assertEqual(resp.data["supplier_name"], "مورد الإيجار")
        self.assertEqual(resp.data["currency"], self.company.currency_id)
        self.assertEqual(resp.data["currency_code"], self.company.currency.code)
        prep = Prepayment.objects.get(pk=resp.data["id"])
        self.assertEqual(prep.supplier_id, self.supplier.pk)
        self.assertEqual(prep.currency_id, self.company.currency_id)

    def test_foreign_currency_is_rejected_until_fx_is_supported(self):
        """مقدم بعملة غير عملة الشركة مرفوض: مسار الخزينة لا يحمل سعر تحويل."""
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": "12000",
                "months": 12,
                "start_month": "2025-01-01",
                "description": "إيجار بالدولار",
                "treasury_account": self.cash.pk,
                "record_date": "2025-01-01",
                "currency": self.usd.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سعر تحويل", str(resp.data))
        self.assertFalse(Prepayment.objects.filter(description="إيجار بالدولار").exists())

    def test_legacy_row_without_currency_shows_company_currency(self):
        data = self._record_prepayment(total="3000", months=3)
        Prepayment.objects.filter(pk=data["id"]).update(currency=None)
        row = self.client.get(f"/api/accruals/prepayments/{data['id']}/").data
        self.assertEqual(row["currency_code"], self.company.currency.code)

    def test_without_currency_defaults_to_company_currency(self):
        data = self._record_prepayment(total="6000", months=6)
        prep = Prepayment.objects.get(pk=data["id"])
        self.assertIsNone(prep.supplier_id)
        self.assertEqual(prep.currency_id, self.company.currency_id)
        self.assertEqual(data["currency_code"], self.company.currency.code)

    def test_supplier_from_another_company_is_rejected(self):
        other = create_company_with_setup(name=unique_company_name())
        foreign = Supplier.objects.create(company=other, name="مورد شركة تانية")
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": "1000",
                "months": 3,
                "start_month": "2025-01-01",
                "description": "مقدم",
                "treasury_account": self.cash.pk,
                "record_date": "2025-01-01",
                "supplier": foreign.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Prepayment.objects.filter(description="مقدم").exists())

    def test_existing_prepayments_keep_null_supplier(self):
        """السجلات القديمة تبقى صحيحة: مورّد فارغ وعملة الشركة."""
        data = self._record_prepayment(total="3000", months=3)
        self.assertIsNone(data["supplier"])
        self.assertEqual(data["currency_code"], self.company.currency.code)
        self.assertEqual(User.objects.filter(pk=self.user.pk).count(), 1)
