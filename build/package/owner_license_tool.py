#!/usr/bin/env python
"""أداة المالك لإصدار التراخيص — تعمل عند المالك فقط، ولا تُحزَّم للعميل.

المفتاح الخاص لا يُحفظ في المستودع ولا في الحزمة: يُخزَّن مشفّرًا بكلمة سر
يحددها المالك (Fernet مع PBKDF2-SHA256 ومِلح عشوائي لكل ملف)، والأداة
تفكّه في الذاكرة وقت الإصدار فقط.

    # مرة واحدة: زوج مفاتيح جديد (العام يُكتب في backend/core/license_key.py)
    python build/package/owner_license_tool.py init-keys \\
        --key-file D:/keys/admrail-license.pem --vault build/package/owner-license-key.enc

    # إصدار ترخيص: مدة (شهر/سنة) أو تاريخ مخصص أو بلا انتهاء
    export ADMRAIL_KEY_PASSPHRASE='...'
    python build/package/owner_license_tool.py issue \\
        --customer "شركة النقل الثقيل" --duration year \\
        --branches 3 --users 10 --out license/license.json

الحقول: الشركة، الفروع (0 = بلا حد)، المستخدمون (0 = بلا حد)، تاريخ الانتهاء
(أو بلا انتهاء)، machine_id اختياري، والأنشطة اختياريًا.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import stat
from datetime import date
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
KEY_MODULE = ROOT / "backend" / "core" / "license_key.py"
DEFAULT_VAULT = HERE / "owner-license-key.enc"
PASSPHRASE_ENV = "ADMRAIL_KEY_PASSPHRASE"
ITERATIONS = 480_000

# الملف مستقل: لا يعتمد على أي ملف آخر في المستودع — يُنسخ ويُشغَّل على
# جهاز المالك وحده. المكتبات المطلوبة: Python 3.10+ و`cryptography` فقط.


def _fingerprint(public_key) -> str:
    """بصمة المفتاح العام: SHA-256 لأول 24 حرفًا من DER (للتعريف فقط)."""
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()[:24]


def _non_negative_int(value: str) -> int:
    """حد عددي للترخيص: صفر أو أكثر (0 = بلا حد) — والسالبة خطأ إدخال."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("أدخل عددًا صحيحًا (0 = بلا حد).") from None
    if number < 0:
        raise argparse.ArgumentTypeError("الحد لا يكون سالبًا (0 = بلا حد).")
    return number


KEY_MODULE_TEMPLATE = '''"""المفتاح العام للتحقق من تراخيص العملاء — لا يُحرَّر يدويًا."""

PUBLIC_KEY_PEM = """{pem}"""
'''


def _passphrase(required: bool = True, *, confirm: bool = False) -> str:
    """كلمة سر المفتاح الخاص: يدخلها المالك بنفسه (getpass) أو من متغير بيئة.

    المتغير `ADMRAIL_KEY_PASSPHRASE` للاختبار الآلي فقط؛ التشغيل العادي
    يسأل المالك على الطرفية فلا تظهر الكلمة في سجل الأوامر ولا في ملف.
    """
    value = (os.environ.get(PASSPHRASE_ENV) or "").strip()
    if value or not required:
        return value
    first = getpass.getpass("كلمة سر المفتاح الخاص: ")
    if not first.strip():
        raise SystemExit("كلمة السر مطلوبة — بدونها لا يمكن تشفير المفتاح أو إصدار ترخيص.")
    if confirm:
        second = getpass.getpass("تأكيد كلمة السر: ")
        if first != second:
            raise SystemExit("كلمتا السر غير متطابقتين.")
    return first


def _fernet(passphrase: str, salt: bytes) -> Fernet:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8"))))


def store_private(private_pem: bytes, vault_path: Path, passphrase: str) -> None:
    """حفظ المفتاح الخاص مشفّرًا (المِلح داخل الملف، والكلمة في البيئة فقط)."""
    salt = os.urandom(16)
    token = _fernet(passphrase, salt).encrypt(private_pem)
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "kdf": "pbkdf2-sha256",
        "iterations": ITERATIONS,
        "salt": base64.b64encode(salt).decode(),
        "token": token.decode(),
    }
    vault_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(vault_path, stat.S_IRUSR | stat.S_IWUSR)


def load_private(vault_path: Path, passphrase: str):
    try:
        payload = json.loads(vault_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"ملف المفتاح المشفّر غير موجود: {vault_path} ({exc})") from exc
    salt = base64.b64decode(payload["salt"])
    try:
        pem = _fernet(passphrase, salt).decrypt(payload["token"].encode())
    except InvalidToken as exc:
        raise SystemExit("كلمة السر لا تفتح المفتاح الخاص — تحقق من " + PASSPHRASE_ENV) from exc
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise SystemExit("المفتاح المخزَّن ليس ECDSA.")
    return key


def cmd_init_keys(opts) -> int:
    key_file = Path(opts.key_file).expanduser().resolve() if opts.key_file else None
    vault_path = Path(opts.vault).expanduser().resolve()
    if vault_path.exists() and not opts.force:
        raise SystemExit(f"ملف مفتاح مشفّر موجود بالفعل: {vault_path} — استخدم --force للاستبدال.")
    if key_file is not None:
        key_file.parent.mkdir(parents=True, exist_ok=True)
    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    store_private(pem, vault_path, _passphrase(confirm=True))
    if key_file is not None:
        key_file.unlink(missing_ok=True)  # لا يبقى المفتاح في ملف غير مشفّر
    public_pem = (
        private.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    fingerprint = _fingerprint(private.public_key())
    key_module = Path(opts.key_module).expanduser().resolve() if opts.key_module else None
    if key_module is not None:
        key_module.write_text(
            KEY_MODULE_TEMPLATE.format(pem=public_pem),
            encoding="utf-8",
        )
    public_out = Path(opts.public_out).expanduser().resolve() if opts.public_out else None
    if public_out is not None:
        public_out.parent.mkdir(parents=True, exist_ok=True)
        public_out.write_text(public_pem, encoding="utf-8")
    print(f"المفتاح الخاص محفوظ مشفّرًا في: {vault_path}")
    print(f"بصمة المفتاح العام: {fingerprint}")
    if key_module is not None:
        print(f"المفتاح العام كُتب في: {key_module}")
    if public_out is not None:
        print(f"المفتاح العام (يُرسل للمورّد فقط) في: {public_out}")
    print("المفتاح العام (انسخه وأرسله — هذا ليس سرًّا):")
    print(public_pem)
    print("احتفظ بكلمة السر في مكان آمن — بدونها لا يمكن إصدار ترخيص.")
    return 0


def _expiry(opts) -> str:
    if opts.no_expiry:
        if opts.expires or opts.duration:
            raise SystemExit("--no-expiry لا يُجمع مع --duration أو --expires.")
        return ""
    if opts.expires:
        try:
            return date.fromisoformat(opts.expires).isoformat()
        except ValueError as exc:
            raise SystemExit("--expires يجب أن يكون YYYY-MM-DD.") from exc
    duration = (opts.duration or "year").strip().lower()
    today = date.today()
    if duration in ("month", "شهر", "1m"):
        month = today.month + 1
        year = today.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        day = min(today.day, 28)
        return date(year, month, day).isoformat()
    if duration in ("year", "سنة", "1y"):
        return date(today.year + 1, today.month, min(today.day, 28)).isoformat()
    raise SystemExit("--duration يقبل month أو year (أو استخدم --expires/--no-expiry).")


def cmd_store_key(opts) -> int:
    """استيراد مفتاح خاص موجود إلى المخزن المشفّر (هجرة من ملف إلى خزنة)."""
    source = Path(opts.key_file).expanduser().resolve()
    vault_path = Path(opts.vault).expanduser().resolve()
    try:
        pem = source.read_bytes()
    except OSError as exc:
        raise SystemExit(f"لا يمكن قراءة المفتاح الخاص: {source} ({exc})") from exc
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise SystemExit("المفتاح ليس ECDSA.")
    store_private(pem, vault_path, _passphrase())
    print(f"تم تشفير المفتاح الخاص في: {vault_path}")
    print(f"بصمته العامة: {_fingerprint(key.public_key())}")
    return 0


def cmd_show_public(opts) -> int:
    """طباعة المفتاح العام المقابل للمفتاح المشفّر (يُرسل للمورّد)."""
    vault_path = Path(opts.vault).expanduser().resolve()
    private = load_private(vault_path, _passphrase())
    public_pem = (
        private.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    print(f"بصمة المفتاح العام: {_fingerprint(private.public_key())}")
    print(public_pem)
    return 0


def cmd_issue(opts) -> int:
    vault_path = Path(opts.vault).expanduser().resolve()
    private = load_private(vault_path, _passphrase())
    customer = (opts.customer or "").strip()
    if not customer:
        raise SystemExit("اسم الشركة مطلوب: --customer")
    claims = {
        "customer": customer,
        "edition": (opts.edition or "client").strip(),
        "issued": date.today().isoformat(),
        "expires": _expiry(opts),
        "machine": (opts.machine or "").strip(),
        "branches": opts.branches,
        "users": opts.users,
        "notes": (opts.notes or "").strip(),
    }
    if opts.activities:
        claims["activities"] = [a.strip() for a in opts.activities.split(",") if a.strip()]
    if int(opts.branches or 0) <= 0:
        claims.pop("branches", None)
    if int(opts.users or 0) <= 0:
        claims.pop("users", None)
    payload = json.dumps(claims, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    signature = private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    # نفس صيغة make_license.py بالضبط: payload نصّي موقّع + format معروف.
    document = {
        "payload": payload,
        "signature": base64.b64encode(signature).decode("ascii"),
        "format": "admrail-license-v1",
    }
    out = Path(opts.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    limits = f"فروع {opts.branches or 'بلا حد'} / مستخدمون {opts.users or 'بلا حد'}"
    expiry = claims["expires"] or "بلا انتهاء"
    print(f"تم إصدار الترخيص: {out} — {customer} — {limits} — ينتهي: {expiry}")
    if claims["machine"]:
        print(f"مرتبط بالجهاز: {claims['machine']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="أداة المالك: تخزين المفتاح الخاص مشفّرًا وإصدار تراخيص Admrail ERP v3.")
    sub = ap.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-keys", help="توليد زوج مفاتيح جديد وحفظ الخاص مشفّرًا")
    p_init.add_argument("--key-file", default="", help="مسار مؤقت للمفتاح الخاص (اختياري) — يُحذف بعد التشفير")
    p_init.add_argument("--vault", default=str(DEFAULT_VAULT), help="ملف المفتاح المشفّر (يبقى عند المالك)")
    p_init.add_argument("--key-module", default="", help="مسار backend/core/license_key.py إن كنت داخل المستودع")
    p_init.add_argument("--public-out", default="", help="مسار كتابة المفتاح العام (PEM) لإرساله للمورّد")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init_keys)

    p_show = sub.add_parser("show-public", help="طباعة المفتاح العام المقابل للمخزن المشفّر")
    p_show.add_argument("--vault", default=str(DEFAULT_VAULT))
    p_show.set_defaults(func=cmd_show_public)

    p_store = sub.add_parser("store-key", help="تشفير مفتاح خاص موجود في المخزن")
    p_store.add_argument("--key-file", required=True)
    p_store.add_argument("--vault", default=str(DEFAULT_VAULT))
    p_store.set_defaults(func=cmd_store_key)

    p_issue = sub.add_parser("issue", help="إصدار license.json موقّع")
    p_issue.add_argument("--vault", default=str(DEFAULT_VAULT))
    p_issue.add_argument("--customer", required=True)
    p_issue.add_argument("--duration", default="", help="month أو year (افتراضيًا year)")
    p_issue.add_argument("--expires", default="", help="تاريخ انتهاء مخصص YYYY-MM-DD")
    p_issue.add_argument("--no-expiry", action="store_true", help="ترخيص بلا انتهاء")
    p_issue.add_argument("--machine", default="")
    p_issue.add_argument("--branches", type=_non_negative_int, default=0)
    p_issue.add_argument("--users", type=_non_negative_int, default=0)
    p_issue.add_argument("--activities", default="")
    p_issue.add_argument("--edition", default="client")
    p_issue.add_argument("--notes", default="")
    p_issue.add_argument("--out", required=True)
    p_issue.set_defaults(func=cmd_issue)

    opts = ap.parse_args(argv)
    return opts.func(opts)


if __name__ == "__main__":
    raise SystemExit(main())
