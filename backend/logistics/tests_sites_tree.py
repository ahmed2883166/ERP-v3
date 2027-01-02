"""شجرة المواقع (محافظة ← مركز ← بلد) وشاشة الناقلين.

القواعد المفحوصة:
- الشجرة ثلاث مستويات: محافظة ← مركز ← بلد، والبلدان القديمة (بلا مركز)
  تظهر في مجموعة «بلاد بلا مركز» ولا تختفي.
- التكرار مرفوض: محافظة بنفس الاسم في الشركة، ومركز بنفس الاسم في المحافظة
  نفسها — ونفس اسم المركز في محافظة أخرى مسموح.
- الحذف محمي: محافظة عليها مراكز، ومركز عليه بلاد، وبلد مستخدم في مستند —
  كلها تُرفض 400 برسالة عربية بدل حذف صامت أو 500.
- الناقل: يُسجَّل بالاسم مباشرة (المورّد يُنشأ أو يُطابق)، ونوع العضوية أربعة
  (عضو/غير عضو/مقاول/جمعية)، وموقعه مركز أو بلد لا الاثنان.
- عربية عليها حركة (بوليصة/رحلة/مصروف رحلة) لا تُحذف — تُعلَّم «غير مفعّلة»،
  والمنع من الخادم لا من الشاشة.
"""

from decimal import Decimal

from partners.models import Supplier

from .models import Center, City, Governorate, OwnerProfile, Trip, Vehicle
from .tests import LogisticsBase


class SitesTreeTests(LogisticsBase):
    gov_url = "/api/logistics/governorates/"
    center_url = "/api/logistics/centers/"
    city_url = "/api/logistics/cities/"
    tree_url = "/api/logistics/locations/tree/"

    def add_gov(self, name="الغربية"):
        return self.client.post(self.gov_url, {"name": name}, format="json")

    def add_center(self, governorate, name="طنطا"):
        return self.client.post(self.center_url, {"governorate": governorate, "name": name}, format="json")

    def add_city(self, name="سمنود", center=None):
        payload = {"name": name}
        if center is not None:
            payload["center"] = center
        return self.client.post(self.city_url, payload, format="json")

    def test_tree_returns_three_levels(self):
        gov = self.add_gov()
        self.assertEqual(gov.status_code, 201, gov.content)
        center = self.add_center(gov.data["id"])
        self.assertEqual(center.status_code, 201, center.content)
        city = self.add_city("سمنود", center.data["id"])
        self.assertEqual(city.status_code, 201, city.content)
        self.assertEqual(city.data["center_name"], "طنطا")
        self.assertEqual(city.data["governorate_name"], "الغربية")

        tree = self.client.get(self.tree_url)
        self.assertEqual(tree.status_code, 200, tree.content)
        governorates = tree.data["governorates"]
        self.assertEqual(len(governorates), 1)
        self.assertEqual(governorates[0]["name"], "الغربية")
        self.assertEqual(len(governorates[0]["centers"]), 1)
        self.assertEqual(governorates[0]["centers"][0]["name"], "طنطا")
        self.assertEqual(
            [c["name"] for c in governorates[0]["centers"][0]["cities"]],
            ["سمنود"],
        )

    def test_old_city_without_center_stays_visible(self):
        """بلد قديم (قبل الشجرة) لا يختفي: يظهر في «بلاد بلا مركز»."""
        self.assertEqual(self.add_city("المحلة").status_code, 201)
        tree = self.client.get(self.tree_url)
        self.assertEqual(tree.status_code, 200, tree.content)
        self.assertEqual([c["name"] for c in tree.data["unassigned_cities"]], ["المحلة"])
        self.assertEqual(tree.data["governorates"], [])

    def test_duplicate_governorate_refused(self):
        self.assertEqual(self.add_gov().status_code, 201)
        resp = self.add_gov("الغربيه")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("موجودة بالفعل", str(resp.data))
        self.assertEqual(Governorate.objects.filter(company=self.company).count(), 1)

    def test_center_name_unique_inside_its_governorate_only(self):
        first = self.add_gov("الغربية").data["id"]
        second = self.add_gov("الدقهلية").data["id"]
        self.assertEqual(self.add_center(first, "طنطا").status_code, 201)
        duplicate = self.add_center(first, "طنطا")
        self.assertEqual(duplicate.status_code, 400, duplicate.content)
        self.assertIn("موجود بالفعل", str(duplicate.data))
        self.assertEqual(self.add_center(second, "طنطا").status_code, 201)
        self.assertEqual(Center.objects.filter(company=self.company).count(), 2)

    def test_same_city_name_allowed_in_two_centers(self):
        """قرار ٢ يناير: نفس اسم البلد في مركزين مختلفين مسموح، وفي المركز نفسه مرفوض."""
        gov = self.add_gov().data["id"]
        tanta = self.add_center(gov, "طنطا").data["id"]
        mahalla = self.add_center(gov, "المحلة").data["id"]
        self.assertEqual(self.add_city("كفر", tanta).status_code, 201)
        self.assertEqual(self.add_city("كفر", mahalla).status_code, 201)
        self.assertEqual(City.objects.filter(company=self.company, name="كفر").count(), 2)
        duplicate = self.add_city("كفر", tanta)
        self.assertEqual(duplicate.status_code, 400, duplicate.content)
        self.assertIn("نفس المركز", str(duplicate.data))
        self.assertEqual(City.objects.filter(company=self.company, name="كفر").count(), 2)

    def test_city_without_center_stays_unique_across_the_company(self):
        self.assertEqual(self.add_city("المحلة").status_code, 201)
        self.assertEqual(self.add_city("المحله").status_code, 400)

    def test_center_must_belong_to_same_company(self):
        from core.services import create_company_with_setup

        other = create_company_with_setup(name="شركة مواقع أخرى")
        foreign = Governorate.objects.create(company=other, name="أسيوط")
        resp = self.add_center(foreign.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Center.objects.filter(company=self.company).count(), 0)

    def test_governorate_with_centers_is_not_deleted(self):
        gov = self.add_gov().data["id"]
        self.add_center(gov)
        resp = self.client.delete(f"{self.gov_url}{gov}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عليها 1 مركز", str(resp.data))
        self.assertTrue(Governorate.objects.filter(pk=gov).exists())

    def test_center_with_cities_is_not_deleted(self):
        gov = self.add_gov().data["id"]
        center = self.add_center(gov).data["id"]
        self.add_city("سمنود", center)
        resp = self.client.delete(f"{self.center_url}{center}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عليه 1 بلد", str(resp.data))
        self.assertTrue(Center.objects.filter(pk=center).exists())

    def test_empty_governorate_and_center_are_deleted(self):
        gov = self.add_gov().data["id"]
        center = self.add_center(gov).data["id"]
        self.assertEqual(self.client.delete(f"{self.center_url}{center}/").status_code, 204)
        self.assertEqual(self.client.delete(f"{self.gov_url}{gov}/").status_code, 204)

    def test_city_used_by_a_shipment_is_not_deleted(self):
        city = City.objects.create(company=self.company, name="طنطا")
        from .models import Shipment

        Shipment.objects.create(
            company=self.company,
            customer=self.shipper,
            from_city=city,
            to_city=city,
            origin="طنطا",
            destination="طنطا",
        )
        resp = self.client.delete(f"{self.city_url}{city.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا يُحذف", str(resp.data))
        self.assertTrue(City.objects.filter(pk=city.pk).exists())


class CarrierTests(LogisticsBase):
    url = "/api/logistics/owner-profiles/"

    def create(self, **payload):
        return self.client.post(self.url, payload, format="json")

    def test_carrier_created_by_name_with_membership_and_place(self):
        gov = Governorate.objects.create(company=self.company, name="الغربية")
        center = Center.objects.create(company=self.company, governorate=gov, name="طنطا")
        resp = self.create(
            carrier_name="ناقل جديد",
            membership_type="CONTRACTOR",
            center=center.pk,
            membership_date="2026-01-01",
            freeze_date="2026-12-31",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["owner_name"], "ناقل جديد")
        self.assertEqual(resp.data["membership_type_display"], "مقاول")
        self.assertEqual(resp.data["center_name"], "طنطا")
        self.assertEqual(resp.data["location_label"], "طنطا — الغربية")
        self.assertTrue(Supplier.objects.filter(company=self.company, name="ناقل جديد").exists())
        self.assertEqual(OwnerProfile.objects.filter(company=self.company).count(), 1)

    def test_membership_choices_are_four(self):
        choices = OwnerProfile._meta.get_field("membership_type").choices
        self.assertEqual(
            [label for _value, label in choices],
            ["عضو", "غير عضو", "مقاول", "جمعية"],
        )

    def test_carrier_with_center_and_city_is_refused(self):
        gov = Governorate.objects.create(company=self.company, name="الغربية")
        center = Center.objects.create(company=self.company, governorate=gov, name="طنطا")
        city = City.objects.create(company=self.company, name="سمنود", center=center)
        resp = self.create(carrier_name="ناقل بموقعين", center=center.pk, city=city.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا الاثنين", str(resp.data))

    def test_duplicate_carrier_name_refused(self):
        self.assertEqual(self.create(carrier_name="ناقل مكرر").status_code, 201)
        resp = self.create(carrier_name="ناقل مكرر")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مسجَّل بالفعل", str(resp.data))

    def test_renaming_the_carrier_renames_the_party(self):
        created = self.create(carrier_name="ناقل قديم")
        resp = self.client.patch(f"{self.url}{created.data['id']}/", {"carrier_name": "ناقل جديد"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["owner_name"], "ناقل جديد")
        self.assertTrue(Supplier.objects.filter(pk=created.data["owner"], name="ناقل جديد").exists())


class VehicleDeleteGuardTests(LogisticsBase):
    """العربية اللي عليها شغل ما تتشالش — تتعلّم «غير مفعّلة» بس."""

    def make_vehicle(self, plate="ن ص 9001"):
        return Vehicle.objects.create(
            company=self.company,
            owner=self.owner,
            branch=self.branch,
            plate_number=plate,
            vehicle_type="تريلا",
            capacity_kg=Decimal("25000"),
        )

    def test_vehicle_with_a_trip_is_not_deleted(self):
        vehicle = self.make_vehicle()
        Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=vehicle,
            origin="طنطا",
            destination="الإسكندرية",
        )
        resp = self.client.delete(f"/api/logistics/vehicles/{vehicle.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("غير مفعّلة", str(resp.data))
        self.assertIn("رحلات", str(resp.data))
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())

    def test_vehicle_without_movements_is_deleted(self):
        vehicle = self.make_vehicle("ن ص 9002")
        resp = self.client.delete(f"/api/logistics/vehicles/{vehicle.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Vehicle.objects.filter(pk=vehicle.pk).exists())

    def test_vehicle_row_reports_whether_it_has_movements(self):
        used = self.make_vehicle("ن ص 9003")
        free = self.make_vehicle("ن ص 9004")
        Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=used,
            origin="طنطا",
            destination="القاهرة",
        )
        profile = self.client.post(
            "/api/logistics/owner-profiles/",
            {"owner": self.owner.pk, "country": "EG"},
            format="json",
        )
        self.assertEqual(profile.status_code, 201, profile.content)
        rows = {v["plate_number"]: v for v in profile.data["vehicles"]}
        self.assertTrue(rows[used.plate_number]["has_movements"])
        self.assertFalse(rows[free.plate_number]["has_movements"])
