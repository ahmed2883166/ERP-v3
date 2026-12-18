"""تدوير مفتاح تشفير الحقول (FIELD_ENCRYPTION_KEY) بلا فقدان بيانات.

المشكلة: الرقم القومي والحساب البنكي مخزّنان بـFernet بمفتاح واحد. تغيير
المفتاح بلا تدوير يترك القيم غير قابلة للفك (فشل صريح بعد إصلاح
decrypt_value)، والمفتاح الضائع يعني بيانات لا تُستعاد.

الأمر يفكّ كل قيمة بالمنفتاح الحالي ويعيد تشفيرها بالمفتاح الجديد:

  python manage.py rotate_field_encryption_key --dry-run            # جرد فقط
  python manage.py rotate_field_encryption_key --new-key <KEY> --apply
  python manage.py rotate_field_encryption_key --write-key-file --apply

قواعد الأمان:
- بلا `--apply` لا يُكتب شيء (الافتراضي جرد).
- `--apply` يرفض المفتاح الجديد المولَّد ما لم يُحفظ (`--write-key-file`)
  أو يُمرَّر صراحةً (`--new-key`): تدوير بمفتاح غير محفوظ = فقدان البيانات.
- الصفوف التي لا تُفك بالمفتاح الحالي تُحصى وتُبلَّغ ولا تُلمس.
- `FIELD_ENCRYPTION_KEY_PREVIOUS` يسمح بالقراءة بالمفتاح القديم أثناء
  التدوير، فلا تتعطل الشاشات في منتصفه.
"""

import contextlib

from cryptography.fernet import Fernet, InvalidToken
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core import encryption_key
from core.fields import ENCRYPTED_PREFIX, EncryptedCharField, _fernet


def encrypted_fields():
    """كل الحقول المشفّرة في كل الموديلات: [(الموديل، الحقل)]."""
    found = []
    for model in apps.get_models():
        for field in model._meta.concrete_fields:
            if isinstance(field, EncryptedCharField):
                found.append((model, field))
    return found


def _encrypted_rows(model, field):
    """(المعرّف، القيمة المخزّنة) لكل صف يحمل قيمة مشفّرة."""
    table = model._meta.db_table
    column = field.column
    with connection.cursor() as cursor:
        cursor.execute(
            f'SELECT id, "{column}" FROM "{table}" WHERE "{column}" LIKE %s',  # noqa: S608 - أسماء من الموديل
            [ENCRYPTED_PREFIX + "%"],
        )
        return cursor.fetchall()


def _store(model, field, pk, value):
    table = model._meta.db_table
    column = field.column
    with connection.cursor() as cursor:
        cursor.execute(
            f'UPDATE "{table}" SET "{column}" = %s WHERE id = %s',  # noqa: S608
            [value, pk],
        )


class Command(BaseCommand):
    help = "تدوير مفتاح تشفير الحقول: يفكّ بالقيم القديمة ويعيد تشفيرها بالمفتاح الجديد."

    def add_arguments(self, parser):
        parser.add_argument("--new-key", default="", help="مفتاح Fernet الجديد (base64).")
        parser.add_argument(
            "--write-key-file",
            action="store_true",
            help="احفظ المفتاح الجديد في ملف المفتاح (0600) قبل التدوير.",
        )
        parser.add_argument("--apply", action="store_true", help="نفّذ التدوير فعلًا (الافتراضي جرد فقط).")

    def handle(self, *args, **options):
        old = _fernet()
        new_raw = (options["new_key"] or "").strip()
        generated = not new_raw
        if generated:
            new_raw = Fernet.generate_key().decode()
        try:
            new = Fernet(new_raw.encode())
        except Exception as exc:
            raise CommandError(f"المفتاح الجديد ليس مفتاح Fernet صالحًا: {exc}") from exc

        applied = bool(options["apply"])
        if applied and generated and not options["write_key_file"]:
            raise CommandError(
                "المفتاح الجديد مولَّد وغير محفوظ: نفّذ التدوير بمفتاح غير محفوظ يفقد البيانات. "
                "أضف --write-key-file لحفظه في ملف المفتاح، أو مرّر مفتاحًا تعرفه بـ--new-key."
            )

        if applied and options["write_key_file"]:
            path = encryption_key.key_file_path()
            encryption_key._write_key_file(path, new_raw)  # noqa: SLF001 - كاتب المفتاح الوحيد في المشروع
            self.stdout.write(self.style.WARNING(f"حُفظ المفتاح الجديد في {path} — انسخه مع النسخ الاحتياطية."))
            self.stdout.write(
                "اضبط FIELD_ENCRYPTION_KEY على المفتاح الجديد، وضع القديم في "
                "FIELD_ENCRYPTION_KEY_PREVIOUS حتى تنتهي من التدوير على كل النسخ."
            )

        targets = encrypted_fields()
        if not targets:
            self.stdout.write("لا توجد حقول مشفّرة في هذا الإصدار.")
            return

        total = rotated = failed = 0
        # التدوير في معاملة واحدة عند التنفيذ: نجاح جزئي يترك نصف القيم
        # بمفتاح ونصفًا بمفتاح آخر بلا سبب.
        with transaction.atomic() if applied else contextlib.nullcontext():
            for model, field in targets:
                rows = _encrypted_rows(model, field)
                for pk, stored in rows:
                    total += 1
                    try:
                        plain = old.decrypt(stored[len(ENCRYPTED_PREFIX) :].encode()).decode()
                    except InvalidToken:
                        failed += 1
                        self.stderr.write(f"صف لم يُفك بالمفتاح الحالي: {model._meta.label} #{pk}")
                        continue
                    if not applied:
                        rotated += 1
                        continue
                    _store(model, field, pk, ENCRYPTED_PREFIX + new.encrypt(plain.encode()).decode())
                    rotated += 1

        if not applied:
            self.stdout.write(
                f"جرد فقط: {total} قيمة مشفّرة، {rotated} قابلة للتدوير، {failed} لم تُفك. "
                "أعد التنفيذ مع --apply للتنفيذ."
            )
            return

        remaining = 0
        for model, field in targets:
            for _pk, stored in _encrypted_rows(model, field):
                try:
                    new.decrypt(stored[len(ENCRYPTED_PREFIX) :].encode())
                except Exception:
                    remaining += 1
        self.stdout.write(
            self.style.SUCCESS(f"اكتمل التدوير: {rotated} قيمة أُعيد تشفيرها، {failed} لم تُفك، {remaining} لم تُدوَّر.")
        )
        if failed or remaining:
            self.stderr.write(
                "تحذير: هناك قيم لم تُدوَّر. لا تحذف المفتاح القديم من FIELD_ENCRYPTION_KEY_PREVIOUS قبل حلّها."
            )
