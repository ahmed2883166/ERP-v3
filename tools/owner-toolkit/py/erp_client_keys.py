"""مفاتيح تشفير النسخ لكل عميل — توليد وتصدير وسجل عند المالك.

القاعدة التي بُني عليها (تعليمات أحمد، ٢٥/١٢/٢٠٢٦):
  - لكل عميل مفتاحه الخاص، يُولَّد لحظة بناء حزمة العميل ويُكتب في ملف
    مفاتيح داخل الحزمة (`system/keys/backup_encryption.key`) — بجوار
    النسخ محليًا حتى يسترجع العميل بلا تعب.
  - المفتاح **لا يُرفع أبدًا** مع النسخة إلى Google Drive أو أي وجهة
    خارجية: النسخة مشفّرة والمفتاح يبقى على جهاز العميل (ونسخة عند المالك).
  - المالك يحتفظ بسجل مفاتيح العملاء (عميل ← مفتاح ← تاريخ) في مكان
    مستقل عن الريبو، فيقدر يسترجع نسخ أي عميل بنفسه.
  - حزمة بُنيت قبل هذا التغيير (بلا مفتاح) — أول تشغيل يولّد مفتاحًا
    (init_backup_key)، ويسجّله المالك بـ`register`.

الاستخدام (يُنادى من أداة المالك، ويعمل أيضًا من سطر الأوامر):

    python erp_client_keys.py generate --customer "شركة النور" --package-dir D:\\ERP-Client-X
    python erp_client_keys.py list
    python erp_client_keys.py export --customer "شركة النور" --dest E:\\flash\\key.txt
    python erp_client_keys.py register --customer "شركة النور" --key-file C:\\key.txt
    python erp_client_keys.py show --customer "شركة النور"

كل مخرجات الأوامر JSON (للاتصال بأداة المالك) ورسائل الخطأ بالعربية.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path

KEY_DIR_NAME = "keys"
KEY_FILE_NAME = "backup_encryption.key"


class ClientKeyError(Exception):
    """خطأ واضح بالعربية — يُطبع ويُرجع بكود غير صفري."""


# ---------------------------------------------------------------------------
# المفاتيح
# ---------------------------------------------------------------------------


def generate_key() -> str:
    """مفتاح 32 بايت بصيغة base64url — نفس الشكل الذي يقبله crypto.py."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def validate_key(text: str) -> str:
    text = (text or "").strip()
    try:
        raw = base64.urlsafe_b64decode(text.encode("ascii"))
    except Exception:
        raise ClientKeyError("المفتاح ليس base64 صالحًا.") from None
    if len(raw) != 32:
        raise ClientKeyError(f"طول المفتاح بعد الفك {len(raw)} بايت — يجب 32.")
    return text


def key_id(text: str) -> str:
    """معرّف قصير للمفتاح (8 بايت) — للمطابقة بلا كشف المفتاح."""
    import hashlib

    raw = base64.urlsafe_b64decode(validate_key(text).encode("ascii"))
    return hashlib.sha256(b"erp-v3-backup-key-id" + raw).hexdigest()[:16]


def package_key_path(package_dir) -> Path:
    """مسار ملف مفتاح العميل داخل حزمته (نفس مسار crypto.key_file_path)."""
    return Path(package_dir) / "system" / KEY_DIR_NAME / KEY_FILE_NAME


def write_key_file(path, text: str) -> Path:
    """يكتب المفتاح في ملف بصلاحية 0600 (استبدال ذري). لا يُطبع أي سر."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    descriptor = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(validate_key(text) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def read_key_file(path) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ClientKeyError(f"تعذّرت قراءة ملف المفتاح: {exc}") from None
    return validate_key(text)


# ---------------------------------------------------------------------------
# سجل مفاتيح العملاء (عند المالك)
# ---------------------------------------------------------------------------


def default_registry_path() -> Path:
    """مكان السجل: خارج الريبو دائمًا (الريبو عام!).

    LOCALAPPDATA على ويندوز، وإلا مجلد المنزل. الملف 0600.
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        root = Path(base) / "Admrail ERP v3" / "OwnerToolkit"
    else:
        root = Path.home() / ".admrail-owner"
    return root / "client-keys.json"


def load_registry(path=None) -> dict:
    target = Path(path) if path else default_registry_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "clients": []}
    except (OSError, json.JSONDecodeError) as exc:
        raise ClientKeyError(f"سجل مفاتيح العملاء تالف أو غير قابل للقراءة: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("clients"), list):
        raise ClientKeyError("سجل مفاتيح العملاء بصيغة غير معروفة.")
    return data


def save_registry(data: dict, path=None) -> Path:
    target = Path(path) if path else default_registry_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{secrets.token_hex(4)}")
    descriptor = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def register_client(customer: str, key_text: str, *, path=None, package_dir="", note="") -> dict:
    """يضيف/يحدّث مفتاح عميل في السجل. يعيد المدخل بلا كشف المفتاح."""
    customer = (customer or "").strip()
    if not customer:
        raise ClientKeyError("اسم العميل مطلوب لتسجيل مفتاحه.")
    key_text = validate_key(key_text)
    data = load_registry(path)
    entry = next((item for item in data["clients"] if item.get("customer") == customer), None)
    if entry is None:
        entry = {"customer": customer, "created_at": datetime.now().isoformat(timespec="seconds"), "history": []}
        data["clients"].append(entry)
    if entry.get("key_id") and entry.get("key_id") != key_id(key_text):
        # مفتاح جديد لنفس العميل (تدوير أو إعادة بناء): القديم يبقى في
        # التاريخ لأن نسخه القديمة تحتاجه.
        entry.setdefault("history", []).append(
            {
                "key": entry.get("key", ""),
                "key_id": entry.get("key_id", ""),
                "replaced_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    entry["key"] = key_text
    entry["key_id"] = key_id(key_text)
    entry["updated_at"] = datetime.now().isoformat(timespec="seconds")
    if package_dir:
        entry["package_dir"] = str(package_dir)
    if note:
        entry["note"] = note
    save_registry(data, path)
    return {k: v for k, v in entry.items() if k != "key"}


def find_client(customer: str, *, path=None) -> dict:
    data = load_registry(path)
    entry = next((item for item in data["clients"] if item.get("customer") == (customer or "").strip()), None)
    if entry is None or not entry.get("key"):
        raise ClientKeyError(f"لا يوجد مفتاح مسجَّل للعميل «{customer}».")
    return entry


# ---------------------------------------------------------------------------
# الأوامر
# ---------------------------------------------------------------------------


def command_generate(args) -> dict:
    """يولّد مفتاح العميل ويكتبه في حزمته ويسجّله عند المالك."""
    package_dir = Path(args.package_dir) if args.package_dir else None
    if package_dir is None:
        raise ClientKeyError("حدّد مجلد الحزمة (--package-dir) لكتابة مفتاح العميل داخلها.")
    target = package_key_path(package_dir)
    if target.exists() and not args.force:
        existing = read_key_file(target)
        entry = register_client(
            args.customer, existing, path=args.registry, package_dir=str(package_dir), note="مفتاح موجود في الحزمة"
        )
        return {
            "status": "existing",
            "key_file": str(target),
            "key_id": entry["key_id"],
            "message": "الحزمة فيها مفتاح بالفعل — سُجّل كما هو (بلا تغيير).",
        }
    text = generate_key()
    write_key_file(target, text)
    entry = register_client(
        args.customer, text, path=args.registry, package_dir=str(package_dir), note="وُلّد وقت بناء الحزمة"
    )
    return {
        "status": "created",
        "key_file": str(target),
        "key_id": entry["key_id"],
        "message": "وُلّد مفتاح للعميل وكُتب في الحزمة وسُجّل عند المالك.",
    }


def command_list(args) -> dict:
    data = load_registry(args.registry)
    clients = [
        {
            "customer": item.get("customer", ""),
            "key_id": item.get("key_id", ""),
            "created_at": item.get("created_at", ""),
            "updated_at": item.get("updated_at", ""),
            "package_dir": item.get("package_dir", ""),
            "has_previous": bool(item.get("history")),
        }
        for item in data["clients"]
    ]
    return {"count": len(clients), "clients": clients, "registry": str(args.registry or default_registry_path())}


def command_export(args) -> dict:
    """يكتب نسخة من مفتاح العميل في ملف يختاره المالك (فلاشة/مجلد)."""
    entry = find_client(args.customer, path=args.registry)
    destination = Path(args.dest)
    if destination.is_dir():
        safe_name = "".join(ch for ch in args.customer if ch.isalnum() or ch in "-_ ").strip() or "client"
        destination = destination / f"backup-encryption-{safe_name}.key"
    write_key_file(destination, entry["key"])
    return {
        "status": "exported",
        "path": str(destination),
        "key_id": entry["key_id"],
        "message": "احتفظ بالملف في مكان آمن بعيد عن الجهاز (فلاشة أو خزنة كلمات سر) — بدونه لا تُفتح نسخ هذا العميل.",
    }


def command_register(args) -> dict:
    text = read_key_file(args.key_file)
    entry = register_client(args.customer, text, path=args.registry, note="سُجّل يدويًا من ملف")
    return {"status": "registered", "customer": entry["customer"], "key_id": entry["key_id"]}


def command_show(args) -> dict:
    entry = find_client(args.customer, path=args.registry)
    return {
        "customer": entry["customer"],
        "key_id": entry["key_id"],
        "created_at": entry.get("created_at", ""),
        "updated_at": entry.get("updated_at", ""),
        "package_dir": entry.get("package_dir", ""),
        "previous_keys": len(entry.get("history") or []),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="مفاتيح تشفير نسخ العملاء")
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="توليد مفتاح عميل وكتابته في حزمته")
    generate.add_argument("--customer", required=True)
    generate.add_argument("--package-dir", required=True)
    generate.add_argument("--registry", default=None)
    generate.add_argument("--force", action="store_true", help="استبدال مفتاح موجود (يفقد قابلية فك نسخه القديمة!)")
    generate.set_defaults(func=command_generate)

    listing = sub.add_parser("list", help="قائمة العملاء ومفاتيحهم (بلا كشف المفتاح)")
    listing.add_argument("--registry", default=None)
    listing.set_defaults(func=command_list)

    export = sub.add_parser("export", help="تصدير مفتاح عميل إلى ملف")
    export.add_argument("--customer", required=True)
    export.add_argument("--dest", required=True)
    export.add_argument("--registry", default=None)
    export.set_defaults(func=command_export)

    register = sub.add_parser("register", help="تسجيل مفتاح عميل من ملف (حزمة قديمة)")
    register.add_argument("--customer", required=True)
    register.add_argument("--key-file", required=True)
    register.add_argument("--registry", default=None)
    register.set_defaults(func=command_register)

    show = sub.add_parser("show", help="بيانات مفتاح عميل (بلا كشفه)")
    show.add_argument("--customer", required=True)
    show.add_argument("--registry", default=None)
    show.set_defaults(func=command_show)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except ClientKeyError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
