"""بند ٢٣ — أعمار العملاء والموردين تُسقط الرصيد الافتتاحي المؤرخ ١ يناير.

العيب: `_opening_effective_date` كان يعتبر **أي** تاريخ قيد مساوٍ لبداية
سنة مالية تاريخًا افتراضيًا، ويستبدله بتاريخ إنشاء ملف الشريك. فشركة
تُزرع بأثر رجعي (ملفات الشركاء أُنشئت الآن، والافتتاحيات مؤرخة ٢٠٢٠-٠١-٠١)
كان يختفي رصيدها الافتتاحي من أعمار **كل** السنوات: تاريخ السريان صار
تاريخ الإنشاء (٢٠٢٦) وهو بعد كل تاريخ تقرير.

الحل: التاريخ الصريح يُحفظ على الشريك (`Customer.opening_date` /
`Supplier.opening_date`) ويُقرأ قبل أي استنتاج، فلا يضيع ١ يناير.

أرقام السيناريو: عميل ١٢,٠٠٠ ومورّد ٦,٠٠٠ اختفيا من أعمار ٢٠٢٠–٢٠٢٥.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.models import FiscalYear
from partners.models import Customer, Supplier
from partners.services import create_customer_with_opening, create_supplier_with_opening
from reports.services import ap_aging, ar_aging
from reports.tests_ap_aging import make_company


class OpeningJanuaryAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        fiscal_year = FiscalYear.objects.filter(company=self.company).order_by("start_date").first()
        self.assertIsNotNone(fiscal_year, "الشركة تُنشأ بسنة مالية — تاريخ ١ يناير يحتاجها")
        self.year_start = fiscal_year.start_date
        # ملف الشريك أُنشئ «الآن» — بعد تاريخ التقرير، كما في الزرع بأثر رجعي.
        self.file_created = timezone.now()

    def _age_file(self, partner):
        type(partner).objects.filter(pk=partner.pk).update(created_at=self.file_created)

    def test_customer_opening_dated_january_first_stays_in_aging(self):
        customer = create_customer_with_opening(
            company=self.company,
            name="عميل افتتاحي ١ يناير",
            opening_balance=Decimal("12000"),
            opening_date=self.year_start,
        )
        self.assertEqual(customer.opening_date, self.year_start)
        self._age_file(customer)

        as_of = self.year_start + datetime.timedelta(days=60)
        aging = ar_aging(self.company, as_of)
        self.assertEqual(aging["total"], "12000.00")
        self.assertEqual([row["customer_name"] for row in aging["customers"]], ["عميل افتتاحي ١ يناير"])

    def test_supplier_opening_dated_january_first_stays_in_aging(self):
        supplier = create_supplier_with_opening(
            company=self.company,
            name="مورّد افتتاحي ١ يناير",
            opening_balance=Decimal("6000"),
            opening_date=self.year_start,
        )
        self.assertEqual(supplier.opening_date, self.year_start)
        self._age_file(supplier)

        as_of = self.year_start + datetime.timedelta(days=60)
        aging = ap_aging(self.company, as_of)
        self.assertEqual(aging["total"], "6000.00")
        self.assertEqual([row["supplier_name"] for row in aging["suppliers"]], ["مورّد افتتاحي ١ يناير"])

    def test_opening_without_explicit_date_keeps_creation_date_rule(self):
        """بلا تاريخ صريح: التاريخ الافتراضي (أول السنة المالية) لا يُعتمد —
        العمر يبدأ من إنشاء الملف كما كان (L-034). الرصيد لا يسقط."""
        customer = create_customer_with_opening(
            company=self.company, name="عميل بلا تاريخ", opening_balance=Decimal("5000")
        )
        self.assertIsNone(customer.opening_date)
        self._age_file(customer)

        # تاريخ محلي لا UTC: `_opening_effective_date` يقارن بتاريخ محلي،
        # و`timezone.now().date()` يعطي يوم الأمس بين منتصف الليل المحلي
        # وتوقيت UTC — فيسقط الرصيد من تقرير «يوم الإنشاء» ليلًا.
        created_date = timezone.localtime(self.file_created).date()
        before = ar_aging(self.company, created_date - datetime.timedelta(days=1))
        self.assertEqual(before["total"], "0.00")
        after = ar_aging(self.company, created_date)
        self.assertEqual(after["total"], "5000.00")

    def test_explicit_date_other_than_january_is_unchanged(self):
        """تاريخ صريح لا يوافق أول سنة مالية: نفس السلوك قبل الإصلاح وبعده."""
        march = self.year_start + datetime.timedelta(days=59)
        customer = create_customer_with_opening(
            company=self.company,
            name="عميل مارس",
            opening_balance=Decimal("7000"),
            opening_date=march,
        )
        self._age_file(customer)

        self.assertEqual(ar_aging(self.company, march - datetime.timedelta(days=1))["total"], "0.00")
        self.assertEqual(ar_aging(self.company, march)["total"], "7000.00")

    def test_customer_without_opening_date_column_keeps_legacy_behaviour(self):
        """صف قديم (عمود `opening_date` فارغ) لا يتغير حكمه."""
        customer = Customer.objects.create(company=self.company, name="عميل قديم", opening_balance=Decimal("3000"))
        self._age_file(customer)
        as_of = timezone.localtime(self.file_created).date()
        self.assertEqual(ar_aging(self.company, as_of)["total"], "3000.00")
        supplier = Supplier.objects.create(company=self.company, name="مورّد قديم", opening_balance=Decimal("2000"))
        self._age_file(supplier)
        self.assertEqual(ap_aging(self.company, as_of)["total"], "2000.00")
