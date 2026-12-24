"""ربحية صاحب العربية — الإيراد وربح الشركة وصافي التسوية.

الأرقام من مستندات التست نفسه: بوليصة النقل وسطر التسوية. الإجمالي =
مجموع الصفوف، وصافي التسوية المحسوب من أعمدة المستند = الصافي المدفوع،
والبوليصة غير المسوّاة تظهر بقيمتها الاسمية بعددها.
"""

import datetime
from decimal import Decimal

from partners.models import Customer, Supplier
from reports.export_specs import REPORT_SPECS
from reports.services import owner_profitability_report
from logistics.models import OwnerSettlement, Waybill
from logistics.tests import LogisticsBase

D = Decimal
FEB = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


class OwnerProfitabilityTests(LogisticsBase):
    def setUp(self):
        self.owner = Supplier.objects.create(company=self.company, name="صاحب العربية الأول")
        self.shipper = Customer.objects.create(company=self.company, name="شركة مشحون لها")
        self.waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            owner=self.owner,
            origin="طنطا",
            destination="القاهرة",
            pickup_date=datetime.date(2027, 2, 3),
            delivery_date=datetime.date(2027, 2, 4),
            client_price=D("1200"),
            owner_price=D("1000"),
            profit_amount=D("200"),
            status=Waybill.Status.DELIVERED,
        )

    def _settlement(self, **overrides):
        values = {
            "company": self.company,
            "branch": self.branch,
            "owner": self.owner,
            "settlement_date": datetime.date(2027, 2, 10),
            "gross_entitlement": D("1000"),
            "commission_total": D("200"),
            "withholding_total": D("0"),
            "custody_total": D("0"),
            "claims_total": D("0"),
            "advances_total": D("0"),
            "owner_extras_total": D("0"),
            "net_paid": D("1000"),
            "status": OwnerSettlement.Status.POSTED,
        }
        values.update(overrides)
        return OwnerSettlement.objects.create(**values)

    def test_settlement_net_and_totals_are_derived_from_documents(self):
        settlement = self._settlement()

        report = owner_profitability_report(self.company, FEB[0], FEB[1])

        self.assertTrue(report["read_only"])
        self.assertEqual(report["count"], len(report["rows"]))
        row = next(item for item in report["rows"] if item["owner_id"] == self.owner.pk)
        self.assertEqual(D(row["settled_gross"]), settlement.gross_entitlement)
        self.assertEqual(D(row["commission_total"]), settlement.commission_total)
        # صافي التسوية يُعاد حسابه من أعمدة المستند نفسه.
        expected_net = (
            settlement.gross_entitlement
            - settlement.withholding_total
            - settlement.custody_total
            - settlement.claims_total
            - settlement.advances_total
            - settlement.owner_extras_total
        )
        self.assertEqual(D(row["net_computed"]), expected_net)
        self.assertEqual(D(row["net_paid"]), settlement.net_paid)
        self.assertEqual(D(row["settlement_difference"]), expected_net - settlement.net_paid)
        # الإجمالي = مجموع الصفوف في كل مفاتيح المال.
        for key in (
            "client_revenue",
            "owner_entitlement",
            "company_profit",
            "settled_gross",
            "withholding",
            "custody",
            "claims",
            "advances",
            "net_paid",
            "unsettled_nominal",
        ):
            self.assertEqual(
                D(report["totals"][key]),
                sum((D(item[key]) for item in report["rows"]), D("0")),
                key,
            )

    def test_unsettled_waybill_shows_by_count_and_nominal_value(self):
        report = owner_profitability_report(self.company, FEB[0], FEB[1])

        row = next(item for item in report["rows"] if item["owner_id"] == self.owner.pk)
        self.assertEqual(row["unsettled_waybills"], 1)
        self.assertEqual(D(row["unsettled_nominal"]), self.waybill.owner_price)
        self.assertEqual(report["totals"]["unsettled_waybills"], 1)

    def test_settlement_difference_is_declared_not_hidden(self):
        # صافي مدفوع أقل من المحسوب بمقدار معلن: الفرق يظهر في عموده.
        self._settlement(net_paid=D("900"))

        report = owner_profitability_report(self.company, FEB[0], FEB[1])

        row = next(item for item in report["rows"] if item["owner_id"] == self.owner.pk)
        self.assertEqual(D(row["settlement_difference"]), D("100"))

    def test_endpoint_and_export_spec_are_registered(self):
        from django.urls import reverse

        self.assertIn("owner-profitability", REPORT_SPECS)
        self.assertIsNotNone(REPORT_SPECS["owner-profitability"][1])
        self.assertTrue(reverse("owner-profitability").endswith("/owner-profitability/"))
