"""تقرير النقل: أسماء الحقول التي تقرأها الشاشة + فصل أرصدة الشركة.

الشاشة تقرأ owner_balances (id، insurance_balance، claims_remaining،
custody_remaining، advances_remaining) وdriver_custody_balances؛ أي اختلاف
في الاسم يعرض خانات فاضية بلا أي خطأ، فالتست يثبّت العقد بين الطرفين.
"""

import datetime
from decimal import Decimal

from partners.models import Supplier

from .models import Driver, DriverCustody, Waybill
from .services import issue_driver_custody, logistics_reports
from .tests import LogisticsBase


class ReportBalanceKeysTests(LogisticsBase):
    def test_owner_and_custody_rows_carry_the_keys_the_screen_reads(self):
        wb = Waybill.objects.get(pk=self.waybill()["id"])
        driver = Driver.objects.get(pk=self.driver["id"])
        owner = Supplier.objects.get(pk=wb.owner_id)
        issue_driver_custody(
            company=self.company,
            branch=wb.branch,
            waybill=wb,
            driver=driver,
            owner=owner,
            amount="3000",
            custody_date=datetime.date.today(),
            treasury_account=self.treasury,
            actor=self.admin,
        )
        rep = logistics_reports(self.company, branch=self.branch)
        self.assertIn("driver_custody_balances", rep)
        self.assertNotIn("driver_custody", rep)
        # التقرير مقيّد بفرع: أقسامه مصفّاة بالفرع، فلا تُعنون «على مستوى الشركة».
        self.assertEqual(rep["company_level_sections"], [])
        row = next(r for r in rep["owner_balances"] if r["id"] == owner.pk)
        for key in ("owner_id", "insurance_balance", "claims_remaining", "custody_remaining", "advances_remaining"):
            self.assertIn(key, row)
        self.assertEqual(Decimal(row["custody_remaining"]), Decimal("3000.00"))
        self.assertEqual(Decimal(row["claims_remaining"]), Decimal(row["open_claims"]))
        custody_rows = rep["driver_custody_balances"]
        self.assertTrue(custody_rows)
        self.assertIn("balance", custody_rows[0])
        self.assertEqual(DriverCustody.objects.filter(owner=owner).count(), 1)
