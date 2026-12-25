"""رسالة إنشاء الشركة تفرّق بين الاسم المكرر وأي قيد آخر.

كل IntegrityError كان يُترجم إلى «يوجد شركة بالاسم … بالفعل»، فقاعدة بلا
عملة مسجّلة (currency_id NOT NULL) كانت تُبلّغ المستخدم باسم مكرر وهو غير
موجود، وتوجّهه لمكان غلط تمامًا.
"""

import uuid
from unittest import mock

from django.test import TestCase

from core.services import create_company_with_setup


class CompanyCreationErrorMessageTests(TestCase):
    def test_duplicate_name_keeps_the_name_message(self):
        name = f"شركة مكررة {uuid.uuid4().hex[:6]}"
        create_company_with_setup(name=name)

        with self.assertRaises(ValueError) as caught:
            create_company_with_setup(name=name)

        self.assertIn("يوجد شركة بالاسم", str(caught.exception))

    def test_other_integrity_errors_do_not_claim_a_duplicate_name(self):
        # عملة غير مسجّلة ⇒ currency_id = NULL ⇒ IntegrityError ليست عن الاسم.
        with mock.patch("core.services.get_or_create_currency", return_value=None):
            with self.assertRaises(ValueError) as caught:
                create_company_with_setup(name=f"شركة بلا عملة {uuid.uuid4().hex[:6]}")

        message = str(caught.exception)
        self.assertNotIn("بالاسم", message, "رسالة الاسم المكرر كاذبة هنا")
        self.assertIn("تعذّر إنشاء الشركة", message)
