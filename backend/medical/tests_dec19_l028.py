"""L-028: كشف ازدواج ملف المريض وتحقق العمر/الميلاد.

قبل الإصلاح: ملفان لنفس المريض بنفس الرقم القومي (أو نفس الاسم والهاتف)
يُقبلان بلا أي تنبيه، وتاريخ ميلاد مستقبلي أو عمر يخالف تاريخ الميلاد يمرّ.

القرار: الكشف بالتنبيه لا بالمنع — الهاتف قد يكون مشتركًا (أسرة) والمريض
قد يُعاد تسجيله؛ فيُعرض `duplicate_candidates` ليقرر المستخدم.
"""

from django.utils import timezone

from medical.models import Patient
from medical.tests import MedicalBase


class PatientDuplicateTests(MedicalBase):
    def _create(self, **overrides):
        payload = {
            "name": "محمد أحمد",
            "phone": "01099990001",
            "date_of_birth": "1990-05-10",
            "national_id": "30001011234567",
            "gender": "MALE",
        }
        payload.update(overrides)
        return self.client.post("/api/medical/patients/", payload, format="json")

    def test_duplicate_national_id_is_flagged(self):
        first = self._create()
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.data["duplicate_candidates"], [])
        second = self._create(name="اسم تاني", phone="01199990002")
        self.assertEqual(second.status_code, 201, second.content)
        ids = [row["id"] for row in second.data["duplicate_candidates"]]
        self.assertEqual(ids, [first.data["id"]])

    def test_same_name_and_phone_is_flagged(self):
        first = self._create()
        second = self._create(national_id="30201011234569")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual([row["id"] for row in second.data["duplicate_candidates"]], [first.data["id"]])

    def test_same_phone_different_name_not_flagged(self):
        # هاتف الأسرة مشترك — لا تنبيه على مجرد تطابق الهاتف.
        self.assertEqual(self._create().status_code, 201)
        other = self._create(name="سارة أحمد", national_id="30101011234568")
        self.assertEqual(other.status_code, 201, other.content)
        self.assertEqual(other.data["duplicate_candidates"], [])

    def test_future_birth_date_refused(self):
        future = timezone.localdate().replace(year=timezone.localdate().year + 1)
        resp = self._create(date_of_birth=str(future), national_id="30301011234570")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("date_of_birth", resp.data)

    def test_age_conflicting_with_birth_date_refused(self):
        resp = self._create(age=50, national_id="30401011234571")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("age", resp.data)

    def test_age_matching_birth_date_accepted(self):
        today = timezone.localdate()
        birth = today.replace(year=today.year - 35)
        resp = self._create(age=35, date_of_birth=str(birth), national_id="30501011234572")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(Patient.objects.filter(national_id="30501011234572").exists())
