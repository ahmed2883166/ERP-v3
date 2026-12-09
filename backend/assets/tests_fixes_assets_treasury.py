"""مسارات الأصول التي كانت تتخطى post_treasury_transaction.

الاقتناء النقدي، واستلام نقدية الاستبعاد أو تحصيل تعويض التأمين، وشراء
المكوّن البديل كانت تنشئ حركة خزينة وقيدًا وتعدّل الرصيد يدويًا، فتتخطى
ضوابط الخزينة: الحساب النشط، وتأكيد الرصيد السالب
(negative_treasury_confirmation_required)، وبوابة الاعتماد المالي، وفرع
حساب الخزينة، وتحديث الرصيد تحت قفل الحساب.
"""

import datetime
from decimal import Decimal
from unittest import mock

from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from assets.models import Asset, AssetComponent, AssetDisposal
from assets.services import approve_insurance_claim, collect_insurance_claim, create_insurance_claim
from assets.tests import AssetsTestBase, gl_balance
from core.models import Branch
from treasury.models import TreasuryAccount

D = Decimal


class AssetTreasuryControlsTests(AssetsTestBase):
    def _acquired(self, cost="120000"):
        self._fund(self.cash, "500000")
        data = self._create_asset(cost=cost)
        self._acquire_cash(data["id"])
        return data["id"]

    def _other_branch_cash(self):
        branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        account = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع الثاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=branch,
        )
        self._fund(account, "500000")
        return account

    def test_acquire_cash_insufficient_balance_requires_confirmation(self):
        self._fund(self.cash, "1000")
        data = self._create_asset()
        url = f"/api/assets/assets/{data['id']}/acquire_cash/?company={self.company.id}"
        resp = self.client.post(url, {"treasury_account": self.cash.id}, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.assertFalse(Asset.objects.get(pk=data["id"]).is_acquired)
        self.assertEqual(gl_balance(self.company, "1400"), D("0"))
        # التأكيد الصريح في الطلب نفسه يمرّ ويُنزل الرصيد سالبًا.
        resp = self.client.post(
            url, {"treasury_account": self.cash.id, "confirm_negative_treasury": True}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("-119000"))
        self.assertEqual(gl_balance(self.company, "1400"), D("120000"))

    def test_inactive_treasury_account_rejected(self):
        asset_id = self._acquired()
        self.cash.refresh_from_db()
        before = self.cash.current_balance
        self.cash.is_active = False
        self.cash.save(update_fields=["is_active"])
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose/?company={self.company.id}",
            {"disposal_date": "2027-02-10", "proceeds": "115000", "treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(AssetDisposal.objects.filter(asset_id=asset_id).exists())
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, before)
        data = self._create_asset()
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_cash/?company={self.company.id}",
            {"treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Asset.objects.get(pk=data["id"]).is_acquired)

    def test_treasury_account_of_another_branch_rejected(self):
        other_cash = self._other_branch_cash()
        data = self._create_asset()
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_cash/?company={self.company.id}",
            {"treasury_account": other_cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Asset.objects.get(pk=data["id"]).is_acquired)
        other_cash.refresh_from_db()
        self.assertEqual(other_cash.current_balance, D("500000"))

    def test_disposal_receipt_passes_through_approval_gate(self):
        asset_id = self._acquired()
        with mock.patch("approvals.services.assert_approval_gate", side_effect=ValueError("بوابة الاعتماد")) as gate:
            resp = self.client.post(
                f"/api/assets/assets/{asset_id}/dispose/?company={self.company.id}",
                {"disposal_date": "2027-02-10", "proceeds": "115000", "treasury_account": self.cash.id},
                format="json",
            )
        self.assertEqual(resp.status_code, 400, resp.content)
        gate.assert_called_once()
        self.assertEqual(gate.call_args.args[1], FinancialApprovalRequest.DocType.TREASURY_MOVEMENT)
        self.assertFalse(AssetDisposal.objects.filter(asset_id=asset_id).exists())
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("380000"))

    def test_replacement_cash_insufficient_balance_requires_confirmation(self):
        self._fund(self.cash, "500000")
        data = self._create_asset(
            cost="100000",
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "60000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ],
        )
        self._acquire_cash(data["id"])
        old = AssetComponent.objects.get(asset_id=data["id"], code="ENG")
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/replace_component/?company={self.company.id}",
            {
                "old_component": old.id,
                "replacement_date": "2027-02-15",
                "new_code": "ENG2",
                "new_name": "محرك جديد",
                "new_cost": "999999",
                "new_life_months": 12,
                "purchase_source": "CASH",
                "treasury_account": self.cash.id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        old.refresh_from_db()
        self.assertEqual(old.status, "ACTIVE")

    def test_journal_source_tags_preserved(self):
        asset_id = self._acquired()
        asset = Asset.objects.get(pk=asset_id)
        self.assertEqual(asset.acquisition_journal.source_type, "asset_acquisition")
        self.assertEqual(asset.acquisition_journal.source_id, str(asset.pk))
        self.assertEqual(asset.acquisition_treasury_transaction.journal_entry_id, asset.acquisition_journal_id)
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose/?company={self.company.id}",
            {"disposal_date": "2027-02-10", "proceeds": "115000", "treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        disposal = AssetDisposal.objects.get(asset_id=asset_id)
        self.assertEqual(disposal.journal_entry.source_type, "asset_disposal")
        self.assertEqual(disposal.journal_entry.source_id, str(asset_id))
        # القيد واحد كما كان: سطر النقدية وأسطر الاستبعاد في قيد واحد.
        codes = sorted(disposal.journal_entry.lines.values_list("account__code", flat=True))
        self.assertEqual(codes, ["1000", "1400", "1410", "4210"])

    def test_insurance_collection_tag_and_receipt(self):
        self._fund(self.cash, "500000")
        data = self._create_asset(cost="80000", life=60)
        self._acquire_cash(data["id"])
        asset = Asset.objects.get(pk=data["id"])
        claim = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=D("70000"),
            incident_type="ACCIDENT",
            description="حادث",
            damage_loss_amount=D("10000"),
            user=self.user,
        )
        claim = approve_insurance_claim(
            claim, approved_amount=D("60000"), approval_date=datetime.date(2027, 2, 5), user=self.approver
        )
        collection = collect_insurance_claim(
            claim,
            amount=D("60000"),
            collection_date=datetime.date(2027, 2, 10),
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        self.assertEqual(collection.journal_entry.source_type, "asset_insurance_collection")
        self.assertEqual(collection.journal_entry.source_id, str(claim.pk))
        self.assertEqual(collection.treasury_transaction.journal_entry_id, collection.journal_entry_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("480000"))
