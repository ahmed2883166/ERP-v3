"""عزل الفروع في اللوجستيك: مستند فرعٍ لا يُقرأ ولا يُنشأ ولا يُعدّل من فرع آخر.

المراجع (عربية/سائق/بوليصة/فاتورة/حساب خزينة) والفرع النشط للفاعل كلها
من الفرع نفسه؛ ومستخدم فرع لا يرى ولا يمسّ مستندات فرع غيره، ومستخدم
شركة أخرى لا يرى مستندات هذه الشركة إطلاقًا.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice
from treasury.models import TreasuryAccount

from .models import (
    InsuranceRelease,
    OwnerSettlement,
    TransportInvoiceAdjustment,
    TransportInvoiceAdjustmentItem,
    Trip,
    Vehicle,
)
from .tests import LogisticsBase


class LogisticsBranchIsolationTests(LogisticsBase):
    """مستخدم محدود بفرع أول مقابل مستندات فرع ثانٍ في نفس الشركة."""

    def setUp(self):
        super().setUp()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.treasury2 = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch2,
            name="صندوق الفرع الثاني",
            kind="CASH",
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        self.limited = User.objects.create_user(
            username="logistics_branch_user",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, self.roles["accountant"], self.company, self.branch)
        self.limited_client = APIClient()
        self.limited_client.force_authenticate(user=self.limited)
        # مستندات الفرع الثاني تُنشأ بحساب يملك «كل الفروع» مع ترويسة الفرع.
        self.vehicle2 = self._admin_post(
            "/api/logistics/vehicles/",
            {"branch": self.branch2.pk, "owner": self.owner.pk, "plate_number": "ب ج د 456", "vehicle_type": "تريلا"},
        )
        self.driver2 = self._admin_post(
            "/api/logistics/drivers/",
            {
                "branch": self.branch2.pk,
                "owner": self.owner.pk,
                "vehicle": self.vehicle2["id"],
                "name": "سائق الفرع الثاني",
            },
        )
        self.trip2 = self._admin_post(
            "/api/logistics/trips/",
            {
                "branch": self.branch2.pk,
                "vehicle": self.vehicle2["id"],
                "driver": self.driver2["id"],
                "origin": "طنطا",
                "destination": "القاهرة",
            },
        )

    # ---- مساعدات ----
    def _admin_post(self, path, payload, branch=None):
        resp = self.client.post(
            path,
            payload,
            format="json",
            HTTP_X_BRANCH=str(branch or self.branch2.pk),
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _branch2_waybill(self):
        resp = self.client.post(
            "/api/logistics/waybills/",
            {
                "branch": self.branch2.pk,
                "shipper": self.shipper.pk,
                "owner": self.owner.pk,
                "vehicle": self.vehicle2["id"],
                "driver": self.driver2["id"],
                "origin": "طنطا",
                "destination": "القاهرة",
                "pickup_date": str(self.today),
                "client_price": "10000",
                "owner_price": "9000",
                "pricing_mode": "SPREAD",
            },
            format="json",
            HTTP_X_BRANCH=str(self.branch2.pk),
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _deliver_branch2(self, waybill_id):
        for action in ("confirm", "start-transit", "deliver"):
            resp = self.client.post(
                f"/api/logistics/waybills/{waybill_id}/{action}/",
                {},
                format="json",
                HTTP_X_BRANCH=str(self.branch2.pk),
            )
            self.assertEqual(resp.status_code, 200, resp.content)

    def _deliver_limited(self, waybill_id):
        for action in ("confirm", "start-transit", "deliver"):
            resp = self.limited_client.post(f"/api/logistics/waybills/{waybill_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)

    def _branch2_invoice_with_adjustment(self):
        wb = self._branch2_waybill()
        self._deliver_branch2(wb["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]]},
            format="json",
            HTTP_X_BRANCH=str(self.branch2.pk),
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        item = TransportInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.shipper,
            name="رسوم إدارية",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("0"),
        )
        adjustment = TransportInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=item,
            name="رسوم إدارية",
            kind="ADDITION",
            amount=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("0"),
        )
        return invoice, adjustment

    # ---- المركبات والسائقون وأسعار الخطوط ----
    def test_vehicle_create_fills_branch_and_refuses_another_branch(self):
        resp = self.limited_client.post(
            "/api/logistics/vehicles/", {"owner": self.owner.pk, "plate_number": "س ص ع 111"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

        resp = self.limited_client.post(
            "/api/logistics/vehicles/",
            {"branch": self.branch2.pk, "owner": self.owner.pk, "plate_number": "س ص ع 222"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_vehicle_list_detail_edit_delete_scoped(self):
        resp = self.limited_client.get("/api/logistics/vehicles/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in resp.data["results"]}, {self.vehicle["id"]})

        other = self.vehicle2["id"]
        self.assertEqual(self.limited_client.get(f"/api/logistics/vehicles/{other}/").status_code, 404)
        resp = self.limited_client.patch(f"/api/logistics/vehicles/{other}/", {"plate_number": "مقتحم"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        # الحذف مرفوض مبدئيًا لعدم وجود صلاحية delete لدور المحاسب — والنتيجة
        # في الحالتين رفض وأن المركبة باقية كما هي.
        self.assertIn(self.limited_client.delete(f"/api/logistics/vehicles/{other}/").status_code, (403, 404))
        self.assertTrue(Vehicle.objects.filter(pk=other, plate_number="ب ج د 456").exists())

    def test_vehicle_cannot_be_moved_to_another_branch(self):
        resp = self.limited_client.patch(
            f"/api/logistics/vehicles/{self.vehicle['id']}/", {"branch": self.branch2.pk}, format="json"
        )
        # نقل مستند إلى فرع آخر خارج النطاق رفض صلاحيات (403) من المساعد
        # المشترك default_branch_for_create، لا خطأ تحقق في الواجهة (400).
        self.assertEqual(resp.status_code, 403, resp.content)
        # إلغاء الفرع صراحةً يجعل المركبة ظاهرة في كل الفروع — مرفوض أيضًا.
        resp = self.limited_client.patch(
            f"/api/logistics/vehicles/{self.vehicle['id']}/", {"branch": None}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        vehicle = Vehicle.objects.get(pk=self.vehicle["id"])
        self.assertEqual(vehicle.branch_id, self.branch.pk)
        resp = self.limited_client.patch(
            f"/api/logistics/vehicles/{self.vehicle['id']}/", {"model": "موديل جديد"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_driver_and_route_price_create_scoped(self):
        resp = self.limited_client.post(
            "/api/logistics/drivers/", {"owner": self.owner.pk, "name": "سائق جديد"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

        resp = self.limited_client.post(
            "/api/logistics/drivers/",
            {"branch": self.branch2.pk, "owner": self.owner.pk, "name": "سائق فرع آخر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

        # سائق على فرع وعربية على فرع آخر: مرفوض عند الإنشاء.
        resp = self.limited_client.post(
            "/api/logistics/drivers/",
            {"owner": self.owner.pk, "vehicle": self.vehicle2["id"], "name": "سائق بعربية فرع آخر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self.limited_client.post(
            "/api/logistics/route-prices/",
            {
                "shipper": self.shipper.pk,
                "origin": "القاهرة",
                "destination": "المنصورة",
                "price": "5000",
                "effective_from": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

        resp = self.limited_client.post(
            "/api/logistics/route-prices/",
            {
                "branch": self.branch2.pk,
                "shipper": self.shipper.pk,
                "origin": "القاهرة",
                "destination": "المنصورة",
                "price": "5000",
                "effective_from": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    # ---- الرحلات ----
    def test_trip_scoped_and_aligned_with_vehicle_and_driver(self):
        resp = self.limited_client.post(
            "/api/logistics/trips/",
            {
                "vehicle": self.vehicle["id"],
                "driver": self.driver["id"],
                "origin": "القاهرة",
                "destination": "الإسكندرية",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

        # عربية/سائق فرع آخر مع فرع الفاعل (يُملأ تلقائيًا): مرفوض.
        resp = self.limited_client.post(
            "/api/logistics/trips/",
            {"vehicle": self.vehicle2["id"], "driver": self.driver2["id"], "origin": "طنطا", "destination": "القاهرة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        # فرع آخر صراحةً: مرفوض.
        resp = self.limited_client.post(
            "/api/logistics/trips/",
            {
                "branch": self.branch2.pk,
                "vehicle": self.vehicle2["id"],
                "origin": "طنطا",
                "destination": "القاهرة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

        resp = self.limited_client.get("/api/logistics/trips/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["branch"] for row in resp.data["results"]}, {self.branch.pk})
        self.assertEqual(self.limited_client.get(f"/api/logistics/trips/{self.trip2['id']}/").status_code, 404)

    # ---- بوالص ومطالبات ----
    def test_waybill_refuses_vehicle_and_driver_from_another_branch(self):
        resp = self.limited_client.post(
            "/api/logistics/waybills/",
            {
                "shipper": self.shipper.pk,
                "owner": self.owner.pk,
                "vehicle": self.vehicle2["id"],
                "origin": "القاهرة",
                "destination": "طنطا",
                "client_price": "1000",
                "owner_price": "900",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self.limited_client.post(
            "/api/logistics/waybills/",
            {
                "branch": self.branch2.pk,
                "shipper": self.shipper.pk,
                "owner": self.owner.pk,
                "origin": "القاهرة",
                "destination": "طنطا",
                "client_price": "1000",
                "owner_price": "900",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_claim_refuses_waybill_from_another_branch(self):
        wb2 = self._branch2_waybill()
        resp = self.limited_client.post(
            "/api/logistics/claims/",
            {
                "waybill": wb2["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "100",
                "reason": "عجز موثق",
                "deduction_source": "SETTLEMENT",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        wb1 = self.waybill()
        resp = self.limited_client.post(
            "/api/logistics/claims/",
            {
                "waybill": wb1["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "100",
                "reason": "عجز موثق",
                "deduction_source": "SETTLEMENT",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    # ---- إضافات فواتير النقل ----
    def test_transport_invoice_adjustment_scoped_to_invoice_branch(self):
        invoice, adjustment = self._branch2_invoice_with_adjustment()
        resp = self.limited_client.patch(
            f"/api/logistics/invoice-adjustments/{adjustment.pk}/", {"amount": "300"}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertIn(
            self.limited_client.delete(f"/api/logistics/invoice-adjustments/{adjustment.pk}/").status_code, (403, 404)
        )
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.amount, Decimal("500"))
        self.assertEqual(invoice.status, SalesInvoice.Status.DRAFT)

        resp = self.client.patch(
            f"/api/logistics/invoice-adjustments/{adjustment.pk}/",
            {"amount": "300"},
            format="json",
            HTTP_X_BRANCH=str(self.branch2.pk),
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.amount, Decimal("300"))

    # ---- الخزينة والدفعات والعهد والتأمين ----
    def test_advance_and_custody_refuse_another_branch_treasury(self):
        resp = self.limited_client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": "500",
                "advance_date": str(self.today),
                "treasury_account": self.treasury2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", resp.content.decode())

        resp = self.limited_client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": "500",
                "advance_date": str(self.today),
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

        wb = self.waybill()
        resp = self.limited_client.post(
            "/api/logistics/driver-custodies/",
            {
                "waybill": wb["id"],
                "driver": self.driver["id"],
                "owner": self.owner.pk,
                "amount": "300",
                "custody_date": str(self.today),
                "treasury_account": self.treasury2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", resp.content.decode())

        resp = self.limited_client.post(
            "/api/logistics/driver-custodies/",
            {
                "waybill": wb["id"],
                "driver": self.driver["id"],
                "owner": self.owner.pk,
                "amount": "300",
                "custody_date": str(self.today),
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_insurance_release_refuses_another_branch_treasury(self):
        resp = self.limited_client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "amount": "100",
                "release_date": str(self.today),
                "treasury_account": self.treasury2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", resp.content.decode())
        self.assertFalse(InsuranceRelease.objects.filter(branch=self.branch).exists())

    # ---- التسويات ----
    def test_settlement_other_branch_refused_before_any_effect(self):
        wb = self.waybill(client_price="10000", owner_price="9000")
        self._deliver_limited(wb["id"])
        balance_before = self.treasury.current_balance
        resp = self.limited_client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch2.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(OwnerSettlement.objects.filter(branch=self.branch2).exists())
        self.assertFalse(OwnerSettlement.objects.filter(branch=self.branch).exists())
        self.treasury.refresh_from_db()
        self.treasury2.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, balance_before)
        self.assertEqual(self.treasury2.current_balance, Decimal("50000"))

        # نفس الفرع لكن بخزينة فرع آخر: مرفوض أيضًا.
        resp = self.limited_client.post(
            "/api/logistics/owner-settlements/",
            {
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", resp.content.decode())

        # الاستخدام الطبيعي داخل الفرع نفسه يمرّ.
        resp = self.limited_client.post(
            "/api/logistics/owner-settlements/",
            {
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_reverse_denied_for_another_branch_document(self):
        wb2 = self._branch2_waybill()
        self._deliver_branch2(wb2["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch2.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb2["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury2.pk,
            },
            format="json",
            HTTP_X_BRANCH=str(self.branch2.pk),
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = OwnerSettlement.objects.get(pk=resp.data["id"])

        resp = self.limited_client.post(f"/api/logistics/owner-settlements/{settlement.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, OwnerSettlement.Status.POSTED)

        release = InsuranceRelease.objects.create(
            company=self.company,
            branch=self.branch2,
            owner=self.owner,
            amount=Decimal("100"),
            release_date=self.today,
            treasury_account=self.treasury2,
            created_by=self.admin,
        )
        resp = self.limited_client.post(f"/api/logistics/insurance-releases/{release.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        release.refresh_from_db()
        self.assertEqual(release.status, InsuranceRelease.Status.POSTED)

    # ---- الفوترة من البوالص ----
    def test_create_invoice_refuses_another_branch_waybills(self):
        wb2 = self._branch2_waybill()
        self._deliver_branch2(wb2["id"])
        invoices_before = SalesInvoice.objects.count()
        resp = self.limited_client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [wb2["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), invoices_before)
        wb2_row = self.client.get(
            f"/api/logistics/waybills/{wb2['id']}/", HTTP_X_BRANCH=str(self.branch2.pk), format="json"
        ).data
        self.assertIsNone(wb2_row["sales_invoice"])
        self.assertEqual(wb2_row["status"], "DELIVERED")

        wb1 = self.waybill(client_price="10000", owner_price="9000")
        self._deliver_limited(wb1["id"])
        resp = self.limited_client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [wb1["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)


class LogisticsOtherCompanyTests(LogisticsBase):
    """مستخدم شركة أخرى: لا قوائم ولا تفاصيل ولا إنشاء على مستندات هذه الشركة."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        other = create_company_with_setup(name="شركة نقل أخرى")
        seed_default_chart(other)
        activate_core_modules(other)
        activate_activity(other, "logistics")
        roles = seed_default_roles(other)
        branch = other.branches.filter(is_main=True).first()
        cls.other_admin = User.objects.create_user(
            username="other_company_admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=other,
            branch=branch,
        )
        assign_role(cls.other_admin, roles["admin"], other, branch)

    def setUp(self):
        super().setUp()
        self.other_client = APIClient()
        self.other_client.force_authenticate(user=self.other_admin)

    def test_lists_and_details_are_empty_for_another_company(self):
        for path in ("vehicles", "drivers", "trips", "waybills", "claims", "owner-settlements"):
            resp = self.other_client.get(f"/api/logistics/{path}/", format="json")
            self.assertEqual(resp.status_code, 200, (path, resp.content))
            self.assertEqual(resp.data["results"], [], path)
        for path, pk in (
            ("vehicles", self.vehicle["id"]),
            ("drivers", self.driver["id"]),
            ("waybills", self.waybill()["id"]),
        ):
            self.assertEqual(self.other_client.get(f"/api/logistics/{path}/{pk}/").status_code, 404, path)

    def test_create_with_another_company_references_refused(self):
        resp = self.other_client.post(
            "/api/logistics/vehicles/", {"owner": self.owner.pk, "plate_number": "ش ش ش 999"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.other_client.post(
            "/api/logistics/waybills/",
            {
                "shipper": self.shipper.pk,
                "owner": self.owner.pk,
                "origin": "القاهرة",
                "destination": "طنطا",
                "client_price": "1000",
                "owner_price": "900",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.other_client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": "100",
                "advance_date": str(self.today),
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class TripBranchModelTests(TestCase):
    """الرحلة تحمل فرعها فعليًا في القاعدة لا في الواجهة وحدها."""

    def test_trip_branch_column_exists(self):
        field = Trip._meta.get_field("branch")
        self.assertTrue(field.null)
        self.assertEqual(field.related_model.__name__, "Branch")
