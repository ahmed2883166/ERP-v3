"""قائمة أسماء البلاد (إدراج البلد): لا يقبل التكرار — ولو اختلفت الكتابة."""

from .models import City, Shipment
from .normalization import normalize_city_name
from .tests import LogisticsBase
from core.services import create_company_with_setup


class CityListTests(LogisticsBase):
    url = "/api/logistics/cities/"

    def add(self, name, **extra):
        return self.client.post(self.url, {"name": name, **extra}, format="json")

    def test_new_city_accepted_and_stored_clean(self):
        resp = self.add("  القاهرة  ")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["name"], "القاهرة")
        stored = City.objects.get(pk=resp.data["id"])
        self.assertEqual(stored.normalized_name, normalize_city_name("القاهرة"))

    def test_same_name_twice_refused_with_arabic_message(self):
        self.assertEqual(self.add("القاهرة").status_code, 201)
        resp = self.add("القاهرة")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("موجود بالفعل", str(resp.data))
        self.assertEqual(City.objects.filter(company=self.company).count(), 1)

    def test_spelling_variants_count_as_duplicate(self):
        self.assertEqual(self.add("القاهرة").status_code, 201)
        for variant in ["القاهره", "  القاهرة  ", "القاهرة.", "القَاهِرة", "القـاهرة"]:
            resp = self.add(variant)
            self.assertEqual(resp.status_code, 400, (variant, resp.content))
        self.assertEqual(City.objects.count(), 1)

    def test_hamza_and_digit_variants_count_as_duplicate(self):
        self.assertEqual(self.add("٦ أكتوبر").status_code, 201)
        for variant in ["6 اكتوبر", "٦ اكتوبر", "6  أكتوبر"]:
            self.assertEqual(self.add(variant).status_code, 400, variant)
        self.assertEqual(City.objects.count(), 1)

    def test_latin_case_variants_count_as_duplicate(self):
        self.assertEqual(self.add("Cairo").status_code, 201)
        self.assertEqual(self.add("CAIRO").status_code, 400)
        self.assertEqual(self.add(" cairo ").status_code, 400)

    def test_blank_name_refused(self):
        self.assertEqual(self.add("   ").status_code, 400)
        self.assertEqual(City.objects.count(), 0)

    def test_same_name_allowed_in_another_company(self):
        self.assertEqual(self.add("القاهرة").status_code, 201)
        other = create_company_with_setup(name="شركة نقل ثانية")
        City.objects.create(company=other, name="القاهرة")
        self.assertEqual(City.objects.filter(normalized_name=normalize_city_name("القاهرة")).count(), 2)

    def test_rename_onto_existing_name_refused(self):
        self.assertEqual(self.add("القاهرة").status_code, 201)
        giza = self.add("الجيزة")
        self.assertEqual(giza.status_code, 201)
        resp = self.client.patch(f"{self.url}{giza.data['id']}/", {"name": "القاهره"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(City.objects.get(pk=giza.data["id"]).name, "الجيزة")

    def test_rename_keeping_same_name_allowed(self):
        city = self.add("طنطا")
        self.assertEqual(city.status_code, 201)
        resp = self.client.patch(f"{self.url}{city.data['id']}/", {"name": "طنطا "}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_list_is_scoped_to_company(self):
        self.assertEqual(self.add("القاهرة").status_code, 201)
        other = create_company_with_setup(name="شركة نقل ثالثة")
        City.objects.create(company=other, name="أسوان")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200, resp.content)
        names = (
            [row["name"] for row in resp.data["results"]] if "results" in resp.data else [r["name"] for r in resp.data]
        )
        self.assertEqual(names, ["القاهرة"])


class CityNormalizationTests(LogisticsBase):
    def test_variants_share_one_normalized_form(self):
        forms = ["القاهرة", "القاهره", " القاهرة ", "القَاهرة", "القــاهرة", "القاهرة."]
        self.assertEqual({normalize_city_name(f) for f in forms}, {"القاهره"})

    def test_digits_and_case_normalized(self):
        self.assertEqual(normalize_city_name("٦ أكتوبر"), normalize_city_name("6 اكتوبر"))
        self.assertEqual(normalize_city_name("Port SAID"), normalize_city_name("port said"))

    def test_different_names_stay_different(self):
        self.assertNotEqual(normalize_city_name("القاهرة"), normalize_city_name("الجيزة"))


class ShipmentCountryTests(LogisticsBase):
    """الشحنة: «من/إلى» من قائمة البلاد + المنتج وحالته الضريبية."""

    url = "/api/logistics/shipments/"

    def city(self, name):
        return City.objects.get_or_create(company=self.company, name=name)[0]

    def ship(self, **overrides):
        payload = {
            "customer": self.shipper.pk,
            "from_city": self.city("طنطا").pk,
            "to_city": self.city("الإسكندرية").pk,
            "product_name": "حديد تسليح",
            "price": "15000",
        }
        payload.update(overrides)
        return self.client.post(self.url, payload, format="json")

    def test_shipment_stores_cities_and_mirrors_names(self):
        resp = self.ship()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["from_city_name"], "طنطا")
        self.assertEqual(resp.data["to_city_name"], "الإسكندرية")
        self.assertEqual(resp.data["origin"], "طنطا")
        self.assertEqual(resp.data["destination"], "الإسكندرية")

    def test_same_city_from_and_to_refused(self):
        cairo = self.city("القاهرة")
        resp = self.ship(from_city=cairo.pk, to_city=cairo.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بلد وصول", str(resp.data))

    def test_product_name_required(self):
        resp = self.ship(product_name="")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اسم المنتج", str(resp.data))

    def test_city_from_another_company_refused(self):
        other = create_company_with_setup(name="شركة نقل رابعة")
        foreign = City.objects.create(company=other, name="أسوان")
        resp = self.ship(to_city=foreign.pk)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_no_tax_code_means_exempt(self):
        resp = self.ship()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(resp.data["is_tax_exempt"])
        self.assertEqual(resp.data["tax_status_display"], "معفى")

    def test_product_tax_code_sets_rate_on_shipment(self):
        from retail.models import Product
        from tax.models import TaxCode

        code = TaxCode.objects.create(company=self.company, code="VAT14", name="ضريبة عامة", rate="14")
        product = Product.objects.create(company=self.company, name="أسمنت", sku="CEM-1", tax_code=code)
        resp = self.ship(product=product.pk, product_name="")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["product_name"], "أسمنت")
        self.assertFalse(resp.data["is_tax_exempt"])
        self.assertEqual(str(resp.data["tax_rate"]), "14.00")
        self.assertIn("14", resp.data["tax_status_display"])


class RoutePricePeriodTests(LogisticsBase):
    """سعر الشركة على الخط: فترة سريان بلا تداخل لنفس الخط."""

    url = "/api/logistics/route-prices/"

    def city(self, name):
        return City.objects.get_or_create(company=self.company, name=name)[0]

    def price(self, **overrides):
        payload = {
            "shipper": self.shipper.pk,
            "from_city": self.city("طنطا").pk,
            "to_city": self.city("الإسكندرية").pk,
            "vehicle_type": "تريلا",
            "price": "9000",
            "effective_from": "2026-01-01",
            "effective_to": "2026-06-30",
        }
        payload.update(overrides)
        return self.client.post(self.url, payload, format="json")

    def test_price_stores_cities_and_mirrors_names(self):
        resp = self.price()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["origin"], "طنطا")
        self.assertEqual(resp.data["destination"], "الإسكندرية")

    def test_overlapping_period_refused(self):
        self.assertEqual(self.price().status_code, 201)
        resp = self.price(effective_from="2026-06-01", effective_to="2026-12-31")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سعر سارٍ", str(resp.data))

    def test_adjacent_period_allowed(self):
        self.assertEqual(self.price().status_code, 201)
        resp = self.price(effective_from="2026-07-01", effective_to=None)
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_open_ended_price_blocks_later_period(self):
        self.assertEqual(self.price(effective_to=None).status_code, 201)
        resp = self.price(effective_from="2027-01-01", effective_to=None)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_same_period_on_another_route_allowed(self):
        self.assertEqual(self.price().status_code, 201)
        resp = self.price(to_city=self.city("أسوان").pk)
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_end_before_start_refused(self):
        resp = self.price(effective_from="2026-06-01", effective_to="2026-01-01")
        self.assertEqual(resp.status_code, 400, resp.content)


class ShipmentDeleteTests(LogisticsBase):
    """حذف شحنة: مسموح بلا بوليصة، مرفوع برسالة عربية لو عليها بوليصة."""

    url = "/api/logistics/shipments/"

    def make(self):
        tanta = City.objects.get_or_create(company=self.company, name="طنطا")[0]
        alex = City.objects.get_or_create(company=self.company, name="الإسكندرية")[0]
        resp = self.client.post(
            self.url,
            {"from_city": tanta.pk, "to_city": alex.pk, "product_name": "أسمنت", "price": "5000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_shipment_without_waybill_is_deleted(self):
        shipment_id = self.make()
        resp = self.client.delete(f"{self.url}{shipment_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Shipment.objects.filter(pk=shipment_id).exists())

    def test_shipment_with_waybill_is_refused(self):
        # العلاقة تُعرَّف على موديل البوليصة (Waybill.shipment). قبل دمج
        # ترحيلها لا يوجد حقل، فيُختبر الحارس بعد الدمج مباشرة.
        from logistics.models import Waybill

        if not any(f.name == "shipment" for f in Waybill._meta.get_fields()):
            self.skipTest("حقل Waybill.shipment لم يُدمج بعد — الحارس يُختبر بعد ترحيلة 0013.")
        shipment_id = self.make()
        Waybill.objects.create(
            company=self.company,
            shipper=self.shipper,
            owner=self.owner,
            origin="طنطا",
            destination="الإسكندرية",
            shipment_id=shipment_id,
        )
        resp = self.client.delete(f"{self.url}{shipment_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عليها بوليصة", str(resp.data))
        self.assertTrue(Shipment.objects.filter(pk=shipment_id).exists())
