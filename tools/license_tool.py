#!/usr/bin/env python3
"""أداة إصدار تراخيص ERP-v3 — تُشغَّل على جهاز المرخِّص فقط.

    python tools/license_tool.py keygen
    python tools/license_tool.py issue --fingerprint fp.json --customer "شركة ..." --expires 2027-12-31 -o license.lic
    python tools/license_tool.py inspect --file license.lic

المفتاح الخاص لا يدخل المستودع ولا يُرسَل لأي عميل: من يحمله يستطيع إصدار
ترخيص لأي جهاز. المفتاح العام وحده هو ما يُبنى داخل البرنامج.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path


def _backend_dir() -> Path | None:
    """يجد مجلد `backend` (مصدر حزمة `licensing`) محليًا أو داخل حاوية البرنامج."""
    candidates = []
    override = os.environ.get("ERP_BACKEND_DIR", "").strip()
    if override:
        candidates.append(Path(override))
    candidates.append(Path(__file__).resolve().parents[1] / "backend")
    candidates.append(Path("/app"))
    for candidate in candidates:
        if (candidate / "licensing" / "verify.py").is_file():
            return candidate
    return None


_backend = _backend_dir()
if _backend is not None:
    sys.path.insert(0, str(_backend))

try:  # noqa: E402
    from licensing.verify import ALG, FORMAT, LicenseError, b64e, canonical_payload, verify_document
except ModuleNotFoundError:
    # تشغيل الأداة قبل تحديث البرنامج: توليد المفتاح وإصدار الترخيص يعملان،
    # وفحص الترخيص وحده يحتاج نسخة البرنامج المحدَّثة.
    import base64 as _base64

    ALG = "Ed25519"
    FORMAT = "erp-v3-license/1"

    class LicenseError(Exception):
        pass

    def canonical_payload(payload: dict) -> bytes:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def b64e(raw: bytes) -> str:
        return _base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def verify_document(document: dict, public_key_b64: str):
        raise LicenseError("فحص التراخيص يحتاج نسخة البرنامج المحدَّثة (backend/licensing).")


DEFAULT_DIR = Path.home() / ".erp-license"


def _load_private(path: Path):
    from cryptography.hazmat.primitives import serialization

    if not path.is_file():
        sys.exit(f"المفتاح الخاص غير موجود: {path}\nشغّل أولًا: python tools/license_tool.py keygen")
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def _public_b64(private) -> str:
    from cryptography.hazmat.primitives import serialization

    return b64e(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def cmd_keygen(args) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    out_dir = Path(args.out or DEFAULT_DIR).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    private_path = out_dir / "private_key.pem"
    public_path = out_dir / "public_key.pem"
    if private_path.exists() and not args.force:
        sys.exit(f"المفتاح موجود بالفعل: {private_path}\nلإصدار مفتاح جديد (يُبطل كل التراخيص السابقة): --force")
    private = Ed25519PrivateKey.generate()
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    private_path.write_bytes(pem)
    os.chmod(private_path, 0o600)
    public_path.write_bytes(
        private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    print(f"المفتاح الخاص: {private_path}  (احتفظ به — نسخة احتياطية على وسيط منفصل)")
    print(f"المفتاح العام: {public_path}")
    print()
    print("الصق السطر التالي في backend/licensing/public_key.py ثم أعد بناء الصورة:")
    print(f'PUBLIC_KEY_B64 = "{_public_b64(private)}"')


def cmd_issue(args) -> None:
    private = _load_private(Path(args.key or (DEFAULT_DIR / "private_key.pem")).expanduser())

    fingerprint_path = Path(args.fingerprint).expanduser()
    if not fingerprint_path.is_file():
        sys.exit(f"ملف البصمة غير موجود: {fingerprint_path}")
    fingerprint = json.loads(fingerprint_path.read_text(encoding="utf-8"))
    parts = {str(k): str(v) for k, v in (fingerprint.get("parts") or {}).items() if str(v or "").strip()}
    if not parts:
        sys.exit("ملف البصمة لا يحمل أي جزء — أعد تشغيل الأمر عند العميل: python manage.py license_fingerprint --json")
    threshold = max(1, min(int(fingerprint.get("threshold") or 2), len(parts)))

    issued = date.fromisoformat(args.issued) if args.issued else date.today()
    expires = date.fromisoformat(args.expires)
    if expires <= issued:
        sys.exit("تاريخ الانتهاء يجب أن يكون بعد تاريخ الإصدار.")

    payload = {
        "lic_id": args.lic_id or f"LIC-{issued.isoformat()}-{parts.get('uuid', '')[:6]}",
        "customer": args.customer,
        "edition": args.edition,
        "issued_on": issued.isoformat(),
        "expires_on": expires.isoformat(),
        "grace_days": int(args.grace),
        "max_users": int(args.max_users),
        "max_branches": int(args.max_branches),
        "fingerprint": {"threshold": threshold, "parts": parts},
        "features": [f for f in (args.features or "").split(",") if f],
        "notes": args.notes or "",
    }
    document = {
        "format": FORMAT,
        "alg": ALG,
        "key_id": args.key_id,
        "payload": payload,
        "signature": b64e(private.sign(canonical_payload(payload))),
    }
    output = Path(args.output).expanduser()
    output.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"تم إصدار الترخيص: {output}")
    print(f"  العميل: {payload['customer']} — ينتهي: {payload['expires_on']} (سماح {payload['grace_days']} يومًا)")
    print(f"  أجزاء البصمة: {len(parts)} — العتبة: {threshold}")
    print("التثبيت عند العميل: python manage.py license_install --file license.lic ثم أعد تشغيل الخدمة.")


def cmd_pub(args) -> None:
    private = _load_private(Path(args.key or (DEFAULT_DIR / "private_key.pem")).expanduser())
    print(f'PUBLIC_KEY_B64 = "{_public_b64(private)}"')


def cmd_inspect(args) -> None:
    try:
        document = json.loads(Path(args.file).expanduser().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        sys.exit(f"ملف الترخيص غير مقروء أو ليس JSON صالحًا: {args.file}")
    public_b64 = args.public_key or ""
    if not public_b64:
        key_path = Path(args.key or (DEFAULT_DIR / "private_key.pem")).expanduser()
        public_b64 = _public_b64(_load_private(key_path))
    try:
        info = verify_document(document, public_b64)
    except LicenseError as exc:
        sys.exit(f"ترخيص غير صالح: {exc}")
    print("ترخيص صالح التوقيع.")
    print(f"  المعرّف: {info.lic_id} — العميل: {info.customer}")
    print(f"  من {info.issued_on} إلى {info.expires_on} (سماح {info.grace_days} يومًا)")
    print(f"  الحدود: {info.max_users} مستخدمًا / {info.max_branches} فرعًا")
    print(f"  أجزاء البصمة: {sorted(info.parts)} — العتبة: {info.threshold}")


def main() -> None:
    parser = argparse.ArgumentParser(description="إصدار وفحص تراخيص ERP-v3.")
    sub = parser.add_subparsers(dest="command", required=True)

    keygen = sub.add_parser("keygen", help="يولّد زوج مفاتيح Ed25519 (مرة واحدة).")
    keygen.add_argument("--out", help=f"مجلد الحفظ (افتراضي: {DEFAULT_DIR})")
    keygen.add_argument("--force", action="store_true", help="يستبدل مفتاحًا موجودًا.")
    keygen.set_defaults(func=cmd_keygen)

    issue = sub.add_parser("issue", help="يصدر ملف ترخيص موقّعًا لبصمة جهاز.")
    issue.add_argument("--fingerprint", required=True, help="ملف JSON من: manage.py license_fingerprint --json")
    issue.add_argument("--customer", required=True, help="اسم العميل كما يظهر في الترخيص.")
    issue.add_argument("--expires", required=True, help="تاريخ الانتهاء YYYY-MM-DD.")
    issue.add_argument("--issued", help="تاريخ الإصدار YYYY-MM-DD (افتراضي: اليوم).")
    issue.add_argument("--grace", default=14, type=int, help="أيام سماح بعد الانتهاء (افتراضي 14).")
    issue.add_argument("--max-users", default=0, type=int, help="حد المستخدمين (0 = غير محدد).")
    issue.add_argument("--max-branches", default=0, type=int, help="حد الفروع (0 = غير محدد).")
    issue.add_argument("--features", help="قائمة ميزات مفصولة بفواصل (اختياري).")
    issue.add_argument("--lic-id", help="معرّف الترخيص (افتراضي: مشتق من التاريخ والبصمة).")
    issue.add_argument("--edition", default="standard", help="اسم الإصدار (standard/pro).")
    issue.add_argument("--key-id", default="erp-v3-local", help="معرّف المفتاح للتوثيق.")
    issue.add_argument("--notes", help="ملاحظة داخلية داخل الترخيص.")
    issue.add_argument("--key", help="مسار المفتاح الخاص.")
    issue.add_argument("-o", "--output", default="license.lic", help="ملف الإخراج (افتراضي license.lic).")
    issue.set_defaults(func=cmd_issue)

    pub = sub.add_parser("pub", help="يطبع المفتاح العام المشتق من المفتاح الخاص.")
    pub.add_argument("--key", help="مسار المفتاح الخاص.")
    pub.set_defaults(func=cmd_pub)

    inspect = sub.add_parser("inspect", help="يفحص ترخيصًا ويطبع بياناته.")
    inspect.add_argument("--file", required=True, help="ملف الترخيص.")
    inspect.add_argument("--public-key", help="المفتاح العام base64 (افتراضيًا من المفتاح الخاص).")
    inspect.add_argument("--key", help="مسار المفتاح الخاص لاشتقاق المفتاح العام.")
    inspect.set_defaults(func=cmd_inspect)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
