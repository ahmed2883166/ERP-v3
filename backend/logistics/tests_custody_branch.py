"""عهدة السائق: فرع العهدة يجب أن يطابق فرع البوليصة.

العهدة على فرع مختلف تُخصم عند التسوية من فرع لا يخصّه، فالفرع المرجع
عند وجود بوليصة هو فرع البوليصة.
"""

import datetime

from core.models import Branch

from partners.models import Supplier

from .models import Driver, DriverCustody, Waybill
from .services import issue_driver_custody
from .tests import LogisticsBase


class CustodyBranchTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        driver = self.driver["id"] if isinstance(self.driver, dict) else self.driver
        self.driver_obj = driver if isinstance(driver, Driver) else Driver.objects.get(pk=driver)
        owner = self.owner["id"] if isinstance(self.owner, dict) else self.owner
        self.owner_obj = owner if isinstance(owner, Supplier) else Supplier.objects.get(pk=owner)
        self.wb = Waybill.objects.get(pk=self.waybill()["id"])

    def _issue(self, branch):
        return issue_driver_custody(
            company=self.company,
            branch=branch,
            waybill=self.wb,
            driver=self.driver_obj,
            owner=self.owner_obj,
            amount="3000",
            custody_date=datetime.date.today(),
            treasury_account=self.treasury,
            actor=self.admin,
        )

    def test_custody_on_another_branch_is_rejected(self):
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        with self.assertRaises(ValueError):
            self._issue(other)
        self.assertFalse(DriverCustody.objects.filter(waybill=self.wb).exists())

    def test_custody_on_the_waybill_branch_is_accepted(self):
        custody = self._issue(self.wb.branch)
        self.assertEqual(custody.branch_id, self.wb.branch_id)
        self.assertEqual(custody.waybill_id, self.wb.pk)
