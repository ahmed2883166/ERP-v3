"""مصروفات البوليصة على صاحب العربية: تُخفّض التكلفة، ولا تُسجَّل إيرادًا.

المصروف الذي يتحمله صاحب العربية لم يدخل في مستحقه الإجمالي (owner_gross).
- دفعه هو بنفسه: لا يخرج من خزينتنا، فتكلفة الرحلة هي الصافي الذي ندفعه له،
  وتُثبت عند التسليم (قرار مراجعة ١٦/١٢، بند ٤٢) فيطابق ربح البوليصة
  ربح الدفتر ولا يتأجل تخفيض التكلفة إلى شهر التسوية.
- دفعناه نحن: خرج من الخزينة على التكلفة فعلًا، فيُسترد من مستحقه في
  التسوية ويُخفَّض به المصروف المسجل (LG-04).
في الحالتين لا يُقيَّد في 4200 كإيراد وهمي يضخّم الربح (LG-03).
"""

from decimal import Decimal

from accounting.models import JournalLine

from .tests import LogisticsBase


class OwnerBorneExtraTests(LogisticsBase):
    def test_owner_borne_extra_reduces_cost_and_never_4200(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(
            wb["id"],
            amount="300",
            bearer="OWNER",
            paid_by="OWNER",
            reimburse_to="NONE",
            description="ميزان دفعه صاحب العربية",
        )
        delivered = self.deliver(wb["id"])
        # أرقام البوليصة لا تتغير: المصروف على صاحب العربية ليس جزءًا من مستحقه.
        self.assertEqual(delivered["owner_gross"], "9000.00")
        self.assertEqual(delivered["grand_total"], "10000.00")
        # دفعه هو: تكلفة الرحلة 8,700 وربحها 1,300 من التسليم — لا 1,000.
        self.assertEqual(delivered["profit_amount"], "1300.00")
        self.assertEqual(self.gl("6100"), Decimal("8700.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        self.assertEqual(self.gl("2120"), Decimal("0.00"))

        self.treasury.refresh_from_db()
        before = self.treasury.current_balance
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # 9000 - 300 = 8700، وناقص خصم المنبع ١٪ على 9000 = 90 ⇒ 8610.
        # المصروف على صاحب العربية لم يصر إيرادًا.
        self.assertEqual(resp.data["net_paid"], "8610.00")
        self.assertEqual(resp.data["wht_amount"], "90.00")
        self.assertEqual(resp.data["owner_extras_total"], "300.00")
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("8700.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before - Decimal("8610"))

        for entry_id in JournalLine.objects.values_list("entry_id", flat=True).distinct():
            lines = JournalLine.objects.filter(entry_id=entry_id)
            self.assertEqual(
                sum((line.debit for line in lines), Decimal("0")),
                sum((line.credit for line in lines), Decimal("0")),
            )

        resp = self.client.get(f"/api/logistics/waybills/{wb['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["owner_gross"], "9000.00")
        self.assertEqual(resp.data["grand_total"], "10000.00")
        self.assertEqual(resp.data["profit_amount"], "1300.00")

    def test_owner_extra_paid_by_us_still_recovers_expense_only(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(wb["id"], amount="300", bearer="OWNER", paid_by="USER", reimburse_to="NONE")
        self.treasury.refresh_from_db()
        cash_before = self.treasury.current_balance
        self.deliver(wb["id"], treasury_account=self.treasury.pk)
        # دفعناها نحن: خرجت 300 من الخزينة فعلًا، والتكلفة 9000 + 300،
        # ولا يُفتح التزام في 2120 لأنه لا يوجد ما يُدفع لاحقًا (LG-04).
        self.assertEqual(self.gl("6100"), Decimal("9300.00"))
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, cash_before - Decimal("300"))
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["net_paid"], "8610.00")
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        # الخصم في التسوية يخفّض التكلفة إلى ما يتحمله هو فعلًا، و2120 يبقى صفرًا.
        self.assertEqual(self.gl("6100"), Decimal("9000.00"))
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        # ٣٠٠ خرجت عند التسليم (دفعناها نحن) + ٨٦١٠ صافي التسوية بعد خصم المنبع.
        self.assertEqual(self.treasury.current_balance, cash_before - Decimal("8910"))

    def test_delivery_refused_without_treasury_for_extras_we_paid(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(wb["id"], amount="300", bearer="OWNER", paid_by="USER", reimburse_to="NONE")
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/deliver/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # الرفض قبل أي قيد أو حركة خزينة: لا تكلفة ولا التزام ولا صرف.
        self.assertEqual(self.gl("6100"), Decimal("0.00"))
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
