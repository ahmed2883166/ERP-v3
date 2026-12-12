"""fixes29 wave6 — import_export: حماية zip bomb قبل load_workbook."""

import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from import_export.services import MAX_UNCOMPRESSED_SIZE, ValidationError, read_workbook


def _bomb_file():
    """xlsx صالح البنية لكن عضوه الداخلي ضخم جدًا بعد الفك."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"A" * (MAX_UNCOMPRESSED_SIZE + 1024))
    return SimpleUploadedFile(
        "bomb.xlsx", buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


class ZipBombTests(SimpleTestCase):
    def test_oversized_uncompressed_workbook_is_refused(self):
        upload = _bomb_file()
        self.assertLess(upload.size, 10 * 1024 * 1024)  # مضغوط صغير
        with self.assertRaises(ValidationError) as ctx:
            read_workbook(upload)
        self.assertIn("فك الضغط", str(ctx.exception))
