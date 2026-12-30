"""٣٠ ديسمبر — ٢١٢٠/٦١٠٠/٦١١٠ من الربط في الموارد البشرية واللوجستيات.

العيب (تقرير مراجعة ٢٩/١٢، الصفوف ١٣–١٥): أدوار لها ربط في إعدادات
المحاسبة والكود بيتجاهله:
  - ٢١٢٠ «مصروفات مستحقة» (`accrued_expense_account`): رحلة عمل ومطالبة
    شاحن وتسوية صاحب عربية كانت تُقيَّد على ٢١٢٠ الجذر، فشركة ربطت
    مستحقاتها على حساب فرعي من شجرتها ترى التزاماتها على غير حسابها.
  - ٦١٠٠ «تكلفة النقل» (`transport_cost_account`) في
    `recognize_waybill_costs` — كان محفورًا رغم أن مسار التسليم نفسه يقرأ
    الربط.
  - ٦١١٠ «مصروفات التصدير» (`export_cost_account`) — يُبذر بالكود في
    `_bind_foreigntrade_defaults`.

القاعدة: الربط أولًا، والكود القياسي سقوط أخير — عبر `_control_account`.
"""

from decimal import Decimal
from types import SimpleNamespace

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import (
    accrued_expense_account,
    export_cost_account,
    transport_cost_account,
)
from core.models import Currency
from hr.models import BusinessTrip
from hr.tests import HrTestBase
from logistics.models import OwnerClaim
from logistics.services import _claim_destination_account
from modules.services import _bind_foreigntrade_defaults


def _linked(company, field, code, name, kind):
    account = ChartOfAccount.objects.create(company=company, code=code, name_ar=name, kind=kind)
    settings_row, _ = AccountingSettings.objects.get_or_create(company=company)
    setattr(settings_row, field, account)
    settings_row.save(update_fields=[field])
    return account


class AccruedExpenseLinkTests(HrTestBase):
    def _trip(self, emp, advance="10000"):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        resp = self.client.post(
            "/api/hr/business-trips/",
            {
                "employee": emp.pk,
                "destination": "دبي",
                "start_date": "2027-01-10",
                "end_date": "2027-01-12",
                "daily_allowance": "100",
                "currency": usd.pk,
                "exchange_rate": "50",
                "advance_amount": advance,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_trip_settlement_uses_the_linked_accrued_expense_account(self):
        """فرق المهمة المستحق للموظف على الحساب المربوط، و٢١٢٠ يبقى صفرًا."""
        custom = _linked(
            self.company,
            "accrued_expense_account",
            "2127",
            "مستحقات موظفين — رحلات",
            ChartOfAccount.Kind.LIABILITY,
        )
        emp = self._employee()
        self._fund("500000")
        trip_id = self._trip(emp)
        paid = self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(paid.status_code, 200, paid.content)
        settled = self.client.post(f"/api/hr/business-trips/{trip_id}/settle/", {"actual_amount": "360"}, format="json")
        self.assertEqual(settled.status_code, 200, settled.content)

        trip = BusinessTrip.objects.get(pk=trip_id)
        entry = trip.settlement_journal_entry
        rows = {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(rows.get("2127"), (Decimal("0.00"), Decimal("8000.00")))
        self.assertNotIn("2120", rows)
        self.assertEqual(accrued_expense_account(self.company).pk, custom.pk)

    def test_without_a_link_the_standard_2120_stays(self):
        self.assertEqual(accrued_expense_account(self.company).code, "2120")


class LogisticsAccruedLinkTests(HrTestBase):
    def test_shipper_claim_uses_the_linked_accrued_expense_account(self):
        custom = _linked(
            self.company,
            "accrued_expense_account",
            "2126",
            "مستحقات شاحنين",
            ChartOfAccount.Kind.LIABILITY,
        )
        claim = SimpleNamespace(destination=OwnerClaim.Destination.SHIPPER)

        self.assertEqual(_claim_destination_account(self.company, claim).pk, custom.pk)

    def test_owner_claim_keeps_other_income_4200(self):
        claim = SimpleNamespace(destination=OwnerClaim.Destination.USER)

        self.assertEqual(_claim_destination_account(self.company, claim).code, "4200")

    def test_transport_cost_account_reads_the_link(self):
        custom = _linked(
            self.company,
            "transport_cost_account",
            "6105",
            "تكلفة نقل — أسطول",
            ChartOfAccount.Kind.EXPENSE,
        )

        self.assertEqual(transport_cost_account(self.company).pk, custom.pk)


class ForeignTradeDefaultBindingTests(HrTestBase):
    def test_binding_uses_the_standard_export_cost_code(self):
        _bind_foreigntrade_defaults(self.company)

        settings_row = AccountingSettings.objects.get(company=self.company)
        self.assertEqual(settings_row.export_cost_account.code, "6110")
        self.assertEqual(export_cost_account(self.company).code, "6110")

    def test_binding_never_overwrites_a_manual_link(self):
        custom = _linked(
            self.company,
            "export_cost_account",
            "6115",
            "مصروفات تصدير مخصصة",
            ChartOfAccount.Kind.EXPENSE,
        )

        _bind_foreigntrade_defaults(self.company)

        settings_row = AccountingSettings.objects.get(company=self.company)
        self.assertEqual(settings_row.export_cost_account_id, custom.pk)
