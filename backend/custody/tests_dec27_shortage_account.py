"""عجز العهدة يُقيَّد على حساب العجز (1155 أو المربوط) لا على سلف الموظفين.

الخلط كان يزوّد كشف السلف بمبلغ لم يكن سلفة، ويُبقي 1155 صفرًا للأبد،
ويُخفي العجز عند الخصم من المرتب (يُقيَّد دائن 1150 فيتصفّر مع سلف حقيقية).
"""

import datetime

from django.test import override_settings

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, get_account

from custody.tests import CustodyTestBase, gl_balance


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class ShortageAccountTests(CustodyTestBase):
    def _settle_with_shortage(self, shortage="1000"):
        data = self._issue(amount="5000")
        return (
            self._settle(
                data["id"],
                [self._line("6000", "4000")],
                returned="0",
            )
            if shortage is None
            else self.client.post(
                f"/api/custody/custodies/{data['id']}/settle/",
                {
                    "lines": [self._line("6000", "4000")],
                    "returned_amount": "0",
                    "treasury_account": self.cash.pk,
                    "settlement_date": "2027-01-20",
                    "shortage_amount": shortage,
                    "shortage_reason": "فقد غير موثق",
                },
                format="json",
            )
        )

    def test_shortage_posts_to_1155_not_employee_advances(self):
        resp = self._settle_with_shortage()
        self.assertIn(resp.status_code, (200, 201), resp.content)
        self.assertEqual(gl_balance(self.company, "1155"), 1000)
        self.assertEqual(gl_balance(self.company, "1150"), 0)

    def test_linked_settings_account_wins_over_1155(self):
        custom = ChartOfAccount.objects.create(
            company=self.company,
            code="1159",
            name_ar="عجز عهدة — حساب مخصص",
            kind=ChartOfAccount.Kind.ASSET,
        )
        settings_row = accounting_settings(self.company)
        settings_row.shortage_receivable_account = custom
        settings_row.save(update_fields=["shortage_receivable_account"])

        resp = self._settle_with_shortage()
        self.assertIn(resp.status_code, (200, 201), resp.content)
        self.assertEqual(gl_balance(self.company, "1159"), 1000)
        self.assertEqual(gl_balance(self.company, "1155"), 0)

    def test_api_rejection_names_the_shortage_account(self):
        data = self._issue(amount="5000")
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/settle/",
            {
                "lines": [self._line("6000", "4000")],
                "returned_amount": "0",
                "treasury_account": self.cash.pk,
                "settlement_date": "2027-01-20",
                "shortage_amount": "1000",
                "shortage_reason": "",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("1155", resp.content.decode("utf-8"))

    def test_missing_account_and_link_is_rejected_with_actionable_message(self):
        get_account(self.company, "1155").delete()
        resp = self._settle_with_shortage()
        self.assertEqual(resp.status_code, 400, resp.content)
        body = resp.content.decode("utf-8")
        self.assertIn("حساب عجز العهدة غير مربوط", body)
        self.assertIn("حساب عجز العهدة المحمَّل على الموظف", body)
