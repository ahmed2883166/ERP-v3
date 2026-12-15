#!/usr/bin/env python
"""توليد زوج مفاتيح الترخيص وإصدار تراخيص العملاء (أداة البائع، لا تُسلَّم).

مفتاحان مختلفان تمامًا:

  * المفتاح الخاص (signing key) — يبقى عند البائع، خارج المستودع وخارج أي
    حزمة تُسلَّم. فقدانه يعني إعادة إصدار كل التراخيص؛ تسريبه يعني أن أي أحد
    يستطيع إصدار ترخيص. احفظه في خزنة أو مدير كلمات سر.
  * المفتاح العام — يُكتب آليًا في backend/core/license_key.py ويُترجم داخل
    الخلفية، فلا يستطيع العميل تزوير ترخيص بتحرير ملف الترخيص.

الأوامر:

    # مرة واحدة عند بدء البيع (ثم أعد بناء الخلفية ليحمل المفتاح العام)
    python build/package/make_license.py init-keys --private-key D:/keys/admrail-license.pem

    # لكل عميل
    python build/package/make_license.py issue --private-key D:/keys/admrail-license.pem \\
        --customer "شركة النقل الثقيل" --expires 2027-12-31 --out license/license.json

    # فحص ترخيص قبل تسليمه
    python build/package/make_license.py show --file license/license.json

`--machine` يربط الترخيص بجهاز واحد: على ويندوز معرّف الجهاز هو MachineGuid
(يقرأه ملف التشغيل تلقائيًا). اتركه فارغًا لترخيص يعمل على أي جهاز للعميل.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import stat
import sys
from datetime import date
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
KEY_MODULE = ROOT / "backend" / "core" / "license_key.py"

KEY_MODULE_TEMPLATE = '''"""المفتاح العام للتحقق من تراخيص العملاء — لا يُحرَّر يدويًا.

يُكتب هذا الملف بـ`python build/package/make_license.py init-keys`، والمفتاح
الخاص المقابل يبقى خارج المستودع وعند البائع وحده. تغيير المفتاح هنا يعني أن
كل ترخيص قديم صادر بالمفتاح السابق يصبح غير صالح، فلا تغيّره إلا بقرار.

بصمة المفتاح (SHA-256 لأول 12 بايت من DER): {fingerprint}
تاريخ التوليد: {created}
"""

PUBLIC_KEY_PEM = """{pem}"""
'''


def _fingerprint(public_key) -> str:
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    import hashlib

    return hashlib.sha256(der).hexdigest()[:24]


def _public_pem(public_key) -> str:
    return (
        public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
        .strip()
    )


def _resolve_private_source(value: str) -> tuple[Path | None, bytes | None]:
    """مصدر المفتاح الخاص: مسار ملف، أو محتواه (PEM أو base64 سطر واحد).

    الأداة تُشغَّل على جهاز المالك، والمفتاح الخاص لا يُحفظ في المستودع ولا
    في أي ملف داخل الحزمة. فيُقبل من متغير بيئة: محتوى PEM مباشرة
    (`ADMRAIL_LICENSE_PRIVATE_KEY`) أو مسار آمن (`ADMRAIL_LICENSE_KEY_FILE`)،
    ومن `--private-key` كمسار كما كان. القيمة قد تكون PEM متعدد الأسطر أو
    نفس PEM بترميز base64 على سطر واحد (كما يُحفظ في الخزنة).
    """
    if not value:
        value = (os.environ.get("ADMRAIL_LICENSE_KEY_FILE") or "").strip()
    if value:
        candidate = Path(value).expanduser()
        try:
            if candidate.is_file():
                return candidate, None
        except OSError:
            pass
    inline = (value or os.environ.get("ADMRAIL_LICENSE_PRIVATE_KEY") or "").strip()
    if not inline:
        raise SystemExit(
            "المفتاح الخاص مطلوب: --private-key <path>، أو ADMRAIL_LICENSE_KEY_FILE=<path>، "
            "أو ADMRAIL_LICENSE_PRIVATE_KEY=<PEM أو base64 لسطر واحد>."
        )
    if "BEGIN" in inline:
        return None, inline.encode("utf-8")
    try:
        decoded = base64.b64decode(inline, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SystemExit("قيمة المفتاح الخاص ليست مسارًا ولا PEM ولا base64 صالحًا.") from exc
    if b"BEGIN" not in decoded:
        raise SystemExit("المفتاح الخاص بعد فك base64 ليس PEM صالحًا.")
    return None, decoded


def _load_private(path: Path | None = None, data: bytes | None = None):
    try:
        raw = data if data is not None else path.read_bytes()
        key = serialization.load_pem_private_key(raw, password=None)
    except OSError as exc:
        raise SystemExit(f"لا يمكن قراءة المفتاح الخاص: {path} ({exc})") from exc
    except (ValueError, TypeError) as exc:
        raise SystemExit(f"ليس مفتاحًا خاصًا PEM صالحًا: {path or 'قيمة البيئة'} ({exc})") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise SystemExit("المفتاح الخاص ليس ECDSA — استخدم init-keys لتوليد مفتاح صالح.")
    return key


def cmd_init_keys(opts) -> int:
    private_path = Path(opts.private_key).expanduser().resolve()
    key_module = Path(opts.key_module).expanduser().resolve() if opts.key_module else KEY_MODULE
    if private_path.exists() and not opts.force:
        raise SystemExit(f"المفتاح الخاص موجود بالفعل: {private_path} — استخدم --force لتوليد مفتاح جديد.")
    private_path.parent.mkdir(parents=True, exist_ok=True)
    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    private_path.write_bytes(pem)
    try:
        os.chmod(private_path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass  # ويندوز لا يعرف صلاحيات POSIX — الحماية هناك بصلاحيات المجلد.
    public_pem = _public_pem(private.public_key())
    key_module.write_text(
        KEY_MODULE_TEMPLATE.format(
            pem=public_pem,
            fingerprint=_fingerprint(private.public_key()),
            created=date.today().isoformat(),
        ),
        encoding="utf-8",
    )
    print(f"المفتاح الخاص: {private_path} (احفظه خارج المستودع وبنسخة احتياطية آمنة)")
    print(f"المفتاح العام كُتب في: {key_module}")
    print("الخطوة التالية: أعد بناء الخلفية (build_backend.py) ثم جمّع الحزمة، وأصدر التراخيص بـissue.")
    return 0


def cmd_issue(opts) -> int:
    private_path, private_data = _resolve_private_source(opts.private_key or "")
    private = _load_private(private_path, private_data)
    customer = (opts.customer or "").strip()
    if not customer:
        raise SystemExit("اسم العميل مطلوب: --customer")
    claims = {
        "customer": customer,
        "edition": (opts.edition or "client").strip(),
        "issued": date.today().isoformat(),
        "expires": (opts.expires or "").strip(),
        "machine": (opts.machine or "").strip(),
    }
    if claims["expires"]:
        try:
            date.fromisoformat(claims["expires"])
        except ValueError as exc:
            raise SystemExit("تاريخ الانتهاء يجب أن يكون بصيغة YYYY-MM-DD (أو اتركه فارغًا لترخيص بلا انتهاء).") from exc
    if opts.notes:
        claims["notes"] = opts.notes.strip()
    # حدود العميل: الأنشطة المسموحة وعدد الفروع والمستخدمين (0 = بلا حد).
    activities = [a.strip() for a in (opts.activities or "").split(",") if a.strip()]
    if activities:
        claims["activities"] = activities
    if int(opts.branches or 0) > 0:
        claims["branches"] = int(opts.branches)
    if int(opts.users or 0) > 0:
        claims["users"] = int(opts.users)

    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    document = {
        "payload": payload,
        "signature": base64.b64encode(signature).decode("ascii"),
        "format": "admrail-license-v1",
    }
    out = Path(opts.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"الترخيص صدر: {out}")
    print(f"  العميل: {claims['customer']}")
    print(f"  ينتهي: {claims['expires'] or 'بلا انتهاء'}")
    print(f"  الجهاز: {claims['machine'] or 'أي جهاز'}")
    print(f"  الأنشطة: {', '.join(claims.get('activities', [])) or 'كل الأنشطة'}")
    print(f"  الفروع: {claims.get('branches', 0) or 'بلا حد'} — المستخدمون: {claims.get('users', 0) or 'بلا حد'}")
    return 0


def cmd_show(opts) -> int:
    """فحص ترخيص بالمفتاح العام الموجود في المستودع (لا يحتاج المفتاح الخاص)."""
    sys.path.insert(0, str(ROOT / "backend"))
    from core import licensing  # noqa: PLC0415  (مسار الخلفية يُضاف أعلاه)

    try:
        license_ = licensing.load_license_file(opts.file, machine_id=opts.machine or "")
    except licensing.LicenseError as exc:
        print(f"غير صالح: {exc}")
        return 2
    print(f"صالح: {license_.summary_ar()}")
    if license_.expires:
        print(f"  الأيام المتبقية: {license_.days_left(date.today())}")
    return 0


def _non_negative_int(value: str) -> int:
    """حد عددي للترخيص: صفر أو أكثر (0 = بلا حد) — والسالبة خطأ إدخال.

    القبول الضمني لسالب ثم إسقاطه من المطالبات كان يُخرج ترخيصًا بلا
    حد عند كتابة -1، أي أوسع من المطلوب بدل أن يرفض الإدخال.
    """
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("أدخل عددًا صحيحًا (0 = بلا حد).") from None
    if number < 0:
        raise argparse.ArgumentTypeError("الحد لا يكون سالبًا (0 = بلا حد).")
    return number


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="توليد مفاتيح الترخيص وإصدار تراخيص عملاء Admrail ERP v3.")
    sub = ap.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-keys", help="توليد مفتاح خاص جديد وكتابة المفتاح العام في الكود")
    p_init.add_argument("--private-key", required=True, help="مسار حفظ المفتاح الخاص (خارج المستودع)")
    p_init.add_argument("--key-module", default="", help="مسار license_key.py (افتراضيًا داخل المستودع)")
    p_init.add_argument("--force", action="store_true", help="استبدال مفتاح خاص موجود")
    p_init.set_defaults(func=cmd_init_keys)

    p_issue = sub.add_parser("issue", help="إصدار ملف ترخيص موقّع لعميل")
    p_issue.add_argument(
        "--private-key",
        default="",
        help="مسار المفتاح الخاص، أو اتركه فارغًا لقراءته من ADMRAIL_LICENSE_KEY_FILE أو "
        "ADMRAIL_LICENSE_PRIVATE_KEY (PEM أو base64 لسطر واحد).",
    )
    p_issue.add_argument("--customer", required=True)
    p_issue.add_argument("--expires", default="", help="YYYY-MM-DD أو فارغ لترخيص بلا انتهاء")
    p_issue.add_argument("--machine", default="", help="معرّف الجهاز (اختياري) لربط الترخيص بجهاز واحد")
    p_issue.add_argument("--edition", default="client")
    p_issue.add_argument("--notes", default="")
    p_issue.add_argument("--out", required=True)
    p_issue.add_argument("--activities", default="", help="أنشطة مفصولة بفاصلة — فارغ = كل الأنشطة")
    p_issue.add_argument("--branches", type=_non_negative_int, default=0, help="أقصى عدد فروع (0 = بلا حد)")
    p_issue.add_argument("--users", type=_non_negative_int, default=0, help="أقصى عدد مستخدمين (0 = بلا حد)")
    p_issue.set_defaults(func=cmd_issue)

    p_show = sub.add_parser("show", help="فحص ترخيص وطباعة بياناته")
    p_show.add_argument("--file", required=True)
    p_show.add_argument("--machine", default="")
    p_show.set_defaults(func=cmd_show)

    opts = ap.parse_args(argv)
    return opts.func(opts)


if __name__ == "__main__":
    raise SystemExit(main())
