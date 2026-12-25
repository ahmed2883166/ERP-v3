"""بند ١٣٠ (عالية): عدد تكرارات فك التشفير كان يُقرأ من الترويسة بلا سقف.

`decrypt_bytes` كان بياخد `iterations` من ترويسة الحزمة ثم يشتق المفتاح
بها مباشرة. ترويسة معدَّلة بقيمة مليار تُشغّل الخادم دقائق أو ساعات على
ملف واحد — حجب خدمة بملف واحد يُرفع عبر نقطة استرجاع.

الإصلاح: مدى مقبول (10 آلاف إلى مليونين) يُفحص **قبل** أي اشتقاق مفتاح.
النسخ الحقيقية تُكتب بـ240 ألف، فالسقف أعلى منها بثمانية أضعاف.
"""

import json

from django.test import SimpleTestCase

from backup import export_crypto

PASSWORD = "Export-Pass-123456"


def _tamper(blob, iterations):
    """يعيد بناء الحاوية بعد تغيير `iterations` في ترويسة غير موقّعة."""
    body = blob[len(export_crypto.MAGIC) :]
    newline = body.find(b"\n")
    header = json.loads(body[:newline].decode("utf-8"))
    ciphertext = body[newline + 1 :]
    header["iterations"] = iterations
    return (
        export_crypto.MAGIC
        + json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8")
        + b"\n"
        + ciphertext
    )


class IterationCapTests(SimpleTestCase):
    def setUp(self):
        self.blob = export_crypto.encrypt_bytes(b"company package", PASSWORD)

    def test_real_package_still_decrypts(self):
        self.assertEqual(export_crypto.decrypt_bytes(self.blob, PASSWORD), b"company package")

    def test_huge_iteration_count_is_refused_before_deriving(self):
        hostile = _tamper(self.blob, 10**9)
        with self.assertRaises(export_crypto.ExportCryptoError) as caught:
            export_crypto.decrypt_bytes(hostile, PASSWORD)
        self.assertIn("عدد تكرارات", str(caught.exception))

    def test_zero_or_tiny_iteration_count_is_refused(self):
        for value in (0, 1, 10):
            with self.subTest(iterations=value):
                with self.assertRaises(export_crypto.ExportCryptoError):
                    export_crypto.decrypt_bytes(_tamper(self.blob, value), PASSWORD)

    def test_cap_is_well_above_the_written_value(self):
        self.assertGreater(export_crypto.MAX_KDF_ITERATIONS, export_crypto.KDF_ITERATIONS * 4)
        self.assertGreaterEqual(export_crypto.KDF_ITERATIONS, export_crypto.MIN_KDF_ITERATIONS)
