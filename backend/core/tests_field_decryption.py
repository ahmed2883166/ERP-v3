"""فشل فك تشفير الحقول بصوت عالي بدل إرجاع النص المشفّر.

بند تدقيق ١٨/١٢/٢٠٢٦: `decrypt_value` كانت تُرجع النص المشفّر نفسه عند
المفتاح الخطأ أو القيمة التالفة، فيظهر «enc:v1:…» في الشاشة ويضلّل البحث
بالرقم القومي بلا أي خطأ. الآن ترفع FieldDecryptionError برسالة واضحة.
"""

from cryptography.fernet import Fernet
from django.test import SimpleTestCase, override_settings

from core.fields import EncryptedCharField, FieldDecryptionError, decrypt_value, encrypt_value

KEY_ONE = Fernet.generate_key().decode()
KEY_TWO = Fernet.generate_key().decode()


@override_settings(FIELD_ENCRYPTION_KEY=KEY_ONE)
class FieldDecryptionTests(SimpleTestCase):
    def test_roundtrip_with_the_same_key(self):
        stored = encrypt_value("29801011234567")
        self.assertTrue(stored.startswith("enc:v1:"))
        self.assertEqual(decrypt_value(stored), "29801011234567")

    def test_plain_legacy_value_is_returned_as_is(self):
        self.assertEqual(decrypt_value("29801011234567"), "29801011234567")
        self.assertEqual(decrypt_value(""), "")

    @override_settings(FIELD_ENCRYPTION_KEY=KEY_TWO)
    def test_wrong_key_fails_loudly(self):
        stored = encrypt_value("29801011234567")  # شُفّرت بمفتاح آخر
        with override_settings(FIELD_ENCRYPTION_KEY=KEY_ONE):
            with self.assertRaises(FieldDecryptionError) as caught:
                decrypt_value(stored)
        self.assertIn("FIELD_ENCRYPTION_KEY", str(caught.exception))

    def test_corrupt_value_fails_loudly(self):
        with self.assertRaises(FieldDecryptionError):
            decrypt_value("enc:v1:not-a-real-token")

    def test_field_read_raises_instead_of_showing_ciphertext(self):
        field = EncryptedCharField(max_length=64)
        stored = encrypt_value("29801011234567")
        with override_settings(FIELD_ENCRYPTION_KEY=KEY_TWO):
            with self.assertRaises(FieldDecryptionError):
                field.from_db_value(stored, None, None)
        # وبالمفتاح الصحيح تُقرأ عادي.
        self.assertEqual(field.from_db_value(stored, None, None), "29801011234567")
