#!/usr/bin/env python3
"""تشفير وفك تشفير نسخ ERP-v3 الاحتياطية — من داخل أداة المالك.

لا يعيد هذا الملف كتابة صيغة التشفير: يحمّل ملف البرنامج نفسه
`backend/backup/crypto.py` ويستدعي دواله، فيبقى مصدر الحقيقة واحدًا
(أي تعديل في صيغة البرنامج يسري على الأداة تلقائيًا).

يعمل بلا Django: يُهيّئ بديلًا بسيطًا لـ`django.conf.settings` يقرأ
المفاتيح من متغيرات البيئة، فلا يحتاج قاعدة بيانات ولا اتصالًا بها.

الاستخدام:
    python erp_backup.py selftest
    python erp_backup.py init-key [path]
    python erp_backup.py info    <file>
    python erp_backup.py encrypt <in> <out>
    python erp_backup.py decrypt <in> <out>
    python erp_backup.py verify  <file>

المفاتيح من متغيرات البيئة: BACKUP_ENCRYPTION_KEY،
BACKUP_ENCRYPTION_KEY_PREVIOUS، SECRET_KEY، FIELD_ENCRYPTION_KEY.
كود الخروج 0 = نجاح، 1 = فشل (الرسالة العربية على stderr).
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path


def find_app_root(start: Path | None = None) -> Path:
    """جذر البرنامج: أول مجلد يحتوي backend/manage.py صعودًا من مكان الأداة."""
    here = (start or Path(__file__).resolve()).parent
    for candidate in [here, *here.parents]:
        if (candidate / "backend" / "manage.py").is_file():
            return candidate
    raise SystemExit("لم يُعثر على مجلد البرنامج (backend/manage.py) — ضع الأداة داخل مجلد ERP-v3.")


class _Settings:
    """بديل django.conf.settings — يقرأ المفاتيح من البيئة فقط."""

    BACKUP_ENCRYPTION_KEY = ""
    BACKUP_ENCRYPTION_KEY_PREVIOUS = ""
    BACKUP_ENCRYPTION_KEY_FILE = ""
    SECRET_KEY = ""
    FIELD_ENCRYPTION_KEY = ""

    def __getattr__(self, name: str):  # أي إعداد آخر غير معني بهذه الأداة
        return ""


def load_crypto_module(app_root: Path | None = None):
    """تحميل backup/crypto.py من البرنامج نفسه دون تشغيل Django."""
    root = app_root or find_app_root()
    path = root / "backend" / "backup" / "crypto.py"
    if not path.is_file():
        raise SystemExit(f"ملف تشفير النسخ غير موجود في البرنامج: {path}")

    settings = _Settings()
    settings.BACKUP_ENCRYPTION_KEY = os.environ.get("BACKUP_ENCRYPTION_KEY", "").strip()
    settings.BACKUP_ENCRYPTION_KEY_PREVIOUS = os.environ.get("BACKUP_ENCRYPTION_KEY_PREVIOUS", "").strip()
    settings.BACKUP_ENCRYPTION_KEY_FILE = os.environ.get("BACKUP_ENCRYPTION_KEY_FILE", "").strip()
    settings.SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
    settings.FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "").strip()

    if "django" not in sys.modules:
        django_stub = types.ModuleType("django")
        conf_stub = types.ModuleType("django.conf")
        conf_stub.settings = settings
        django_stub.conf = conf_stub
        sys.modules["django"] = django_stub
        sys.modules["django.conf"] = conf_stub

    spec = importlib.util.spec_from_file_location("erp_v3_backup_crypto", path)
    if spec is None or spec.loader is None:
        raise SystemExit("تعذّر تحميل وحدة تشفير النسخ من البرنامج.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_package_module(app_root: Path | None = None):
    """تحميل backup/package.py من البرنامج نفسه (قراءة الحزم، بلا Django)."""
    root = app_root or find_app_root()
    path = root / "backend" / "backup" / "package.py"
    if not path.is_file():
        raise SystemExit(f"ملف حزمة النسخة غير موجود في البرنامج: {path}")
    spec = importlib.util.spec_from_file_location("erp_v3_backup_package", path)
    if spec is None or spec.loader is None:
        raise SystemExit("تعذّر تحميل وحدة حزمة النسخ من البرنامج.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def cmd_selftest() -> int:
    crypto = load_crypto_module()
    try:
        current, keys = crypto.load_keys()
    except Exception as exc:  # noqa: BLE001 — رسالة البرنامج نفسها تُعرض كما هي
        return _fail(f"مفتاح النسخ غير صالح: {exc}")
    import tempfile

    with tempfile.TemporaryDirectory(prefix="erp-toolkit-selftest-") as work:
        src = Path(work) / "plain.bin"
        enc = Path(work) / "enc.bin"
        back = Path(work) / "back.bin"
        payload = os.urandom(3 * crypto.CHUNK_SIZE + 123)
        src.write_bytes(payload)
        crypto.encrypt_file(src, enc, current)
        if not crypto.is_encrypted_file(enc):
            return _fail("فشل الاختبار: الملف الناتج لا يحمل رأس التشفير.")
        crypto.verify_encrypted_file(enc, keys)
        crypto.decrypt_file(enc, back, keys)
        if back.read_bytes() != payload:
            return _fail("فشل الاختبار: المحتوى المفكوك لا يطابق الأصل.")
        tampered = Path(work) / "tampered.bin"
        raw = bytearray(enc.read_bytes())
        raw[-1] ^= 0xFF
        tampered.write_bytes(bytes(raw))
        try:
            crypto.verify_encrypted_file(tampered, keys)
        except Exception:  # noqa: BLE001 — أي رفض مقبول: المطلوب أن يُرفض
            pass
        else:
            return _fail("فشل الاختبار: ملف معدَّل قُبل بدلًا من رفضه.")
    print(f"OK تشفير النسخ يعمل: مفتاح معرّف {crypto.key_id(current).hex()}، ورفض الملف المعدَّل يعمل.")
    return 0


def cmd_init_key(args: list[str]) -> int:
    """تجهيز مفتاح تشفير النسخ في تثبيت جديد — بلا طباعة المفتاح نفسه."""
    crypto = load_crypto_module()
    root = find_app_root()
    target = Path(args[0]) if args else root / "backups" / "backup_encryption.key"
    try:
        _text, created = crypto.ensure_backup_key(path=target, env_path=root / ".env")
    except Exception as exc:  # noqa: BLE001 — رسالة البرنامج نفسها تُعرض كما هي
        return _fail(f"تعذّر تجهيز مفتاح النسخ: {exc}")
    if created:
        print(f"OK أُنشئ مفتاح نسخ في {target} — احتفظ به مع النسخ: بدونه لا تُستعاد.")
    else:
        print(f"OK مفتاح النسخ موجود وصالح في {target}.")
    return 0


def cmd_info(target: str) -> int:
    crypto = load_crypto_module()
    path = Path(target)
    if not path.is_file():
        return _fail(f"الملف غير موجود: {path}")
    size = path.stat().st_size
    if crypto.is_encrypted_file(path):
        try:
            _current, keys = crypto.load_keys()
        except Exception as exc:  # noqa: BLE001
            return _fail(f"نسخة مشفرة، لكن مفتاحها غير مضبوط: {exc}")
        header = path.read_bytes()[: crypto._PREAMBLE_LEN]
        kid = header[len(crypto.MAGIC) + 1 : len(crypto.MAGIC) + 9]
        matches = any(crypto.key_id(k) == kid for k in keys)
        print(f"مشفرة=True الحجم={size} مفتاح_معروف={matches} معرّف_المفتاح={kid.hex()}")
        return 0
    print(f"مشفرة=False الحجم={size} (نسخة قديمة غير مشفرة)")
    return 0


def cmd_encrypt(src: str, dst: str) -> int:
    crypto = load_crypto_module()
    source, dest = Path(src), Path(dst)
    if not source.is_file():
        return _fail(f"الملف غير موجود: {source}")
    try:
        current, _keys = crypto.load_keys()
        crypto.encrypt_file(source, dest, current)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"فشل التشفير: {exc}")
    print(str(dest))
    return 0


def cmd_decrypt(src: str, dst: str) -> int:
    """يفك التشفير ويكتب ملف pg_dump في dst — يفهم الحزم والنسخ القديمة.

    النسخة الجديدة حزمة كاملة (tar فيه database.dump + المرفقات + المفاتيح
    + الترخيص). تُستخرج الحزمة كلها في مجلد جانبي باسم ``<dst>.package``
    ويُكتب ملف قاعدة البيانات وحده في dst، فيبقى مسار pg_restore في أداة
    المالك كما هو، ويجد العميل مرفقاته ومفاتيحه بجواره. النسخة القديمة
    (pg_dump مباشرة) تُنسخ كما هي.
    """
    import shutil
    import tempfile

    crypto = load_crypto_module()
    source, dest = Path(src), Path(dst)
    if not source.is_file():
        return _fail(f"الملف غير موجود: {source}")
    if not crypto.is_encrypted_file(source):
        try:
            shutil.copyfile(source, dest)
        except OSError as exc:
            return _fail(f"فشل نسخ الملف: {exc}")
        print(str(dest))
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="erp-v3-decrypt-"))
    try:
        payload = work / "payload.bin"
        try:
            _current, keys = crypto.load_keys()
            crypto.decrypt_file(source, payload, keys)
        except Exception as exc:  # noqa: BLE001
            return _fail(f"فشل فك التشفير: {exc}")
        package = load_package_module()
        try:
            manifest = package.read_manifest(payload)
        except package.PackageError:
            manifest = None
        if manifest is None:
            # نسخة قديمة: النص المفكوك هو pg_dump نفسه.
            shutil.copyfile(payload, dest)
            print(str(dest))
            return 0
        extracted = Path(str(dest) + ".package")
        try:
            package.extract(payload, extracted)
            shutil.copyfile(extracted / package.DB_MEMBER, dest)
        except Exception as exc:  # noqa: BLE001
            return _fail(f"فشل استخراج الحزمة: {exc}")
        summary = package.summary(manifest)
        print(str(dest))
        print(f"الحزمة استُخرجت في: {extracted}", file=sys.stderr)
        print(
            "المحتوى: قاعدة البيانات + المرفقات ({0} ملف) + المفاتيح + الترخيص".format(
                summary["parts"].get("media", {}).get("files", 0)
            ),
            file=sys.stderr,
        )
        warning = package.warning_text(summary)
        if warning:
            print(warning, file=sys.stderr)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_verify(src: str) -> int:
    crypto = load_crypto_module()
    path = Path(src)
    if not path.is_file():
        return _fail(f"الملف غير موجود: {path}")
    try:
        if crypto.is_encrypted_file(path):
            _current, keys = crypto.load_keys()
            crypto.verify_encrypted_file(path, keys)
            print("OK النسخة المشفرة سليمة ومفتاحها متاح.")
        else:
            print("OK الملف غير مشفر (نسخة قديمة).")
    except Exception as exc:  # noqa: BLE001
        return _fail(f"النسخة غير صالحة: {exc}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return _fail("الاستخدام: erp_backup.py <selftest|info|encrypt|decrypt|verify> [...]")
    command, args = argv[1], argv[2:]
    if command == "selftest":
        return cmd_selftest()
    if command == "init-key" and len(args) <= 1:
        return cmd_init_key(args)
    if command == "info" and len(args) == 1:
        return cmd_info(args[0])
    if command == "encrypt" and len(args) == 2:
        return cmd_encrypt(args[0], args[1])
    if command == "decrypt" and len(args) == 2:
        return cmd_decrypt(args[0], args[1])
    if command == "verify" and len(args) == 1:
        return cmd_verify(args[0])
    return _fail(f"أمر غير معروف أو ناقص: {command}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
