"""تقرير ربحية السيارات: خسارة شطب التالف تُقرأ من الحساب المربوط لا 5200.

`vehicle_profitability` كان يجمع قيود `cartrade_vehicle_writeoff` بشرط
`line.account.code == "5200"`. شركة ربطت «فروق جرد المخزون» على كود آخر
(أو دليل مخصص لا يعرف 5200) كانت ترى خسارة الشطب صفرًا وتكلفة كاملة،
فتظهر العربية المشطوبة بربح وهمي في التقرير.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, seed_default_chart
from cartrade.services import create_vehicle, receive_vehicle_purchase, vehicle_profitability, write_off_damaged_vehicle
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product


class VehicleWriteoffVarianceLinkTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # الحركات مؤرخة 2026، فالترحيل يحتاج سنة مالية مفتوحة تغطيها.
        create_fiscal_year(self.company, 2026)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.product = Product.objects.create(
            company=self.company, name="شاحنة", sku="TRUCK", tracking_mode=Product.TrackingMode.SERIAL
        )

    def _damaged_vehicle(self, chassis):
        vehicle = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number=chassis,
            make="Mercedes",
            model_name="Actros",
            year=2020,
            user=self.user,
        )
        receive_vehicle_purchase(
            vehicle,
            supplier=self.supplier,
            purchase_date=datetime.date(2026, 1, 2),
            unit_cost=Decimal("500000"),
            user=self.user,
        )
        return vehicle

    def _row(self, vehicle):
        return next(row for row in vehicle_profitability(self.company) if row["vehicle_id"] == vehicle.pk)

    def test_writeoff_loss_is_read_from_the_linked_variance_account(self):
        ChartOfAccount.objects.filter(company=self.company, code="5200").update(code="9520")
        row = accounting_settings(self.company)
        row.stock_count_variance_account = ChartOfAccount.objects.get(company=self.company, code="9520")
        row.save(update_fields=["stock_count_variance_account"])

        vehicle = self._damaged_vehicle("LINK-1")
        write_off_damaged_vehicle(vehicle, reason="تلف", write_off_date=datetime.date(2026, 1, 5), user=self.user)

        row = self._row(vehicle)
        # تاريخ الشطب لا يُملأ إلا لو القيد اتطابق: السقوط إلى التكلفة الكاملة
        # كان يخفي العيب في مبلغ الخسارة، فالتاريخ هو الدليل القاطع.
        self.assertEqual(row["write_off_date"], "2026-01-05")
        self.assertEqual(row["write_off_loss"], "500000.00")
