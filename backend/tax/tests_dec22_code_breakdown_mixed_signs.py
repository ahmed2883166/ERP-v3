"""تفصيل ضريبة الأكواد عند اختلاط إشارات الأكواد — ٢٢ ديسمبر ٢٠٢٦.

السيناريو (بند مراجعة محاسبية عالي #١): فترة بها فاتورة بيع على كود 14%
(+100) وعكس فاتورة الشهر السابق على كود 5% (-200). مجموع الأساس سالب
(-100)، وكان `_code_breakdown` يقلب إشارة الأوزان كلها إلى [+100, +200]
ثم يوزّع -100 نسبيًا، فتخرج تفصيلة الأكواد -33.33 و-66.67 بدل
+100.00 و-200.00 — وتُحفظ اللقطة مع الإقرار المقدَّم بأرقام كود خاطئة.

الإصلاح: `_allocate_signed` تحفظ إشارة كل كود وتحوّل فرق التقريب وحده
على أكبر وزن مطلقًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product
from tax.services import seed_tax_codes, vat_by_code

PREV_INVOICE_DATE = datetime.date(2026, 11, 10)
PERIOD_START = datetime.date(2026, 12, 1)
PERIOD_END = datetime.date(2026, 12, 31)
CUR_INVOICE_DATE = datetime.date(2026, 12, 5)
REVERSAL_DATE = datetime.date(2026, 12, 6)


# الساعة مثبتة على آخر ديسمبر ٢٠٢٦: التست بيعكس فاتورة نوفمبر داخل ديسمبر
# ويقارن تفصيلة ديسمبر. يوم أول يناير ٢٠٢٧ يقع العكس في يناير فلا يظهر في
# تفصيلة ديسمبر، والفشل سببه يوم التشغيل لا سلوك التفصيلة.
@override_settings(TEST_TODAY=datetime.date(2026, 12, 31))
class CodeBreakdownMixedSignsTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        # السيناريو مؤرَّخ في نوفمبر/ديسمبر ٢٠٢٦، والشركة تُنشأ اليوم فتحصل على
        # سنة اليوم وحدها — تُفتح ٢٠٢٦ صريحًا كما كانت تُفتح قبل عبور السنة.
        create_fiscal_year(self.company, 2026)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل اختبار", opening_balance=Decimal("0")
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف اختبار",
            sku="MIX-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        codes = seed_tax_codes(self.company)
        self.code14 = codes.get(code="VAT-14")
        self.code5 = codes.get(code="VAT-5-SCHEDULE")
        self.assertEqual(get_account(self.company, "2100").code, "2100")

    def _post_invoice(self, invoice_date, unit_price, tax_code):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                # سعر البند أقل من قائمة الأسعار (200)، وقاعدة ٢٨/١٢ تطلب
                # سببًا مكتوبًا لأي تخفيض — التست يمرّر السبب ولا يغيّر أي تأكيد.
                "manual_price_discount_reason": "تخفيض سعر البند لاختبار أكواد ضريبة مختلطة الإشارة",
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": "1",
                        "unit_price": unit_price,
                        "tax_code": tax_code.pk,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return invoice_id

    def test_code_rows_keep_their_own_sign_when_period_nets_negative(self):
        # فاتورة الشهر السابق على كود 5% ثم عكسها في الشهر الحالي.
        prev_id = self._post_invoice(PREV_INVOICE_DATE, "200", self.code5)
        # فاتورة الشهر الحالي على كود 14%.
        self._post_invoice(CUR_INVOICE_DATE, "100", self.code14)
        resp = self.client.post(
            f"/api/retail/invoices/{prev_id}/reverse/",
            {"reason": "عكس فاتورة الشهر السابق داخل الشهر الحالي"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        breakdown = vat_by_code(self.company, PERIOD_START, PERIOD_END)
        rows = {row["code"]: row for row in breakdown["output"]["rows"]}

        # كل كود يحمل صافي حركته بإشارته: +100 على 14% و-200 على 5%.
        self.assertEqual(Decimal(rows["VAT-14"]["base"]), Decimal("100.00"))
        self.assertEqual(Decimal(rows["VAT-5-SCHEDULE"]["base"]), Decimal("-200.00"))
        self.assertEqual(Decimal(rows["VAT-14"]["tax"]), Decimal("14.00"))
        self.assertEqual(Decimal(rows["VAT-5-SCHEDULE"]["tax"]), Decimal("-10.00"))
        # ومجموع الصفوف يبقى مطابقًا لصافي الفترة (-100 أساس، +4 ضريبة).
        self.assertEqual(Decimal(breakdown["output"]["total_base"]), Decimal("-100.00"))
        self.assertEqual(Decimal(breakdown["output"]["total_tax"]), Decimal("4.00"))
