"""هـ١٥ — جهات اتصال متعددة على العميل والمورد.

الطرف الواحد له جهة اتصال رئيسية واحدة وأي عدد من الجهات الأخرى. جهة
الاتصال تتبع عميلًا أو موردًا واحدًا فقط (قيد قاعدة بيانات)، وإعادة إدخال
نفس الرقم على نفس الطرف مرفوضة فلا تتكرر الجهة بصمت.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from partners.models import Customer, PartnerContact, Supplier
from purchasing.tests import make_company


class PartnerContactTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.customer = Customer.objects.create(company=self.company, name="عميل جهات اتصال")
        self.supplier = Supplier.objects.create(company=self.company, name="مورد جهات اتصال")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, **payload):
        base = {"customer": self.customer.pk, "name": "محاسب العميل", "phone": "01000000001"}
        base.update(payload)
        return self.client.post("/api/partners/contacts/", base, format="json")

    def test_multiple_contacts_on_one_customer(self):
        first = self._create(name="محاسب", phone="01000000001")
        second = self._create(name="مسؤول المشتريات", phone="01000000002")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(PartnerContact.objects.filter(customer=self.customer).count(), 2)
        listed = self.client.get(f"/api/partners/contacts/?customer={self.customer.pk}")
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.json()
        if isinstance(rows, dict):
            rows = rows.get("results", [])
        names = sorted(row["name"] for row in rows)
        self.assertEqual(names, ["محاسب", "مسؤول المشتريات"])

    def test_only_one_primary_per_partner(self):
        first = self._create(name="أولى", phone="01000000011", is_primary=True)
        second = self._create(name="تانية", phone="01000000012", is_primary=True)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        primaries = PartnerContact.objects.filter(customer=self.customer, is_primary=True)
        self.assertEqual(primaries.count(), 1)
        self.assertEqual(primaries.first().name, "تانية")

    def test_duplicate_phone_on_same_partner_is_refused(self):
        self._create(phone="01000000021")
        again = self._create(name="نفس الرقم", phone="01000000021")
        self.assertEqual(again.status_code, 400, again.content)
        self.assertEqual(PartnerContact.objects.filter(customer=self.customer).count(), 1)

    def test_same_phone_on_another_partner_is_allowed(self):
        self._create(phone="01000000031")
        other = self._create(supplier=self.supplier.pk, customer=None, name="مندوب المورد", phone="01000000031")
        self.assertEqual(other.status_code, 201, other.content)

    def test_contact_must_belong_to_exactly_one_partner(self):
        both = self._create(supplier=self.supplier.pk, phone="01000000041")
        self.assertEqual(both.status_code, 400, both.content)
        neither = self.client.post(
            "/api/partners/contacts/", {"name": "بلا طرف", "phone": "01000000042"}, format="json"
        )
        self.assertEqual(neither.status_code, 400, neither.content)

    def test_contact_needs_a_way_to_reach(self):
        response = self.client.post(
            "/api/partners/contacts/", {"customer": self.customer.pk, "name": "بلا وسيلة"}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_cannot_move_contact_to_another_partner(self):
        created = self._create(phone="01000000051")
        contact_id = created.json()["id"]
        moved = self.client.patch(
            f"/api/partners/contacts/{contact_id}/",
            {"supplier": self.supplier.pk, "customer": None},
            format="json",
        )
        self.assertEqual(moved.status_code, 400, moved.content)
        contact = PartnerContact.objects.get(pk=contact_id)
        self.assertEqual(contact.customer_id, self.customer.pk)

    def test_other_company_partner_is_refused(self):
        from core.models import Company

        other_company = Company.objects.create(name="شركة تانية لجهات الاتصال", currency=self.company.currency)
        foreign = Customer.objects.create(company=other_company, name="عميل شركة تانية")
        response = self._create(customer=foreign.pk, phone="01000000061")
        self.assertEqual(response.status_code, 400, response.content)
