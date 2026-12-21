"""تشفير حزمة تصدير الشركة بكلمة سر يحددها المشغّل.

الحزمة تحمل بيانات الشركة كاملة (حسابات وقيود وموظفين ومرفقات) — بلا
كلمة سر قاعدة بيانات ولا مفاتيح، فتلك مستثناة من التصدير أصلًا — فكتابة
ZIP مفتوح على فلاشة أو إرساله في إيميل = تسريب بيانات الشركة كلها. هنا
تُشفَّر الحزمة كاملة بكلمة سر يعطيها المشغّل وقت التصدير، ولا تُحفظ ولا تُطبع في أي سجل.

الصيغة (قابلة للفك بأدوات .NET المدمجة على ويندوز، بلا مكتبات إضافية):

    ADMRAIL-EXP1\\n            سطر تعريف ثابت
    {json}\\n                   الترويسة: kdf, iterations, salt, iv, mac, ...
    <ciphertext>               AES-256-CBC على ملف ZIP كامل

المفتاح = PBKDF2-HMAC-SHA256(كلمة السر, salt, iterations) بطول ٦٤ بايت:
٣٢ للمفتاح و٣٢ لمفتاح MAC. التشفير ثم المصادقة (encrypt-then-MAC) على
الترويسة والنص المشفر معًا، فأي تعديل بايت واحد يُرفض قبل أي فك.

لماذا CBC+HMAC لا GCM: PowerShell 5.1 (.NET Framework 4.x) لا يوفر `AesGcm`،
والعميل أو أداة المالك يجب أن تستطيع فك الحزمة بأدوات ويندوز المدمجة.
CBC+HMAC هو البناء الموصى به في هذه الحالة (RFC 8018) وهو آمن متى كانت
المصادقة قبل الفك.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b"ADMRAIL-EXP1\n"
FORMAT_VERSION = 1
KDF_NAME = "pbkdf2-hmac-sha256"
KDF_ITERATIONS = 240_000
# بند ١٣٠: عدد التكرارات يأتي من ترويسة الملف. بلا سقف، ترويسة معدَّلة
# بـ«مليار تكرار» تُشغّل الخادم دقائق/ساعات على طلب واحد (حجب خدمة بملف
# واحد). السقف أعلى من أي قيمة واقعية بكثير، فالنسخ الحقيقية لا تتأثر.
MAX_KDF_ITERATIONS = 2_000_000
MIN_KDF_ITERATIONS = 10_000
SALT_BYTES = 16
IV_BYTES = 16
KEY_BYTES = 32
MIN_PASSWORD_LENGTH = 12


class ExportCryptoError(Exception):
    """كلمة سر خاطئة، أو حزمة معدّلة/مقطوعة، أو صيغة غير معروفة."""


def _derive(password: str, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    material = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=KEY_BYTES * 2)
    return material[:KEY_BYTES], material[KEY_BYTES:]


def check_password_strength(password: str) -> None:
    """يرفض كلمة سر قصيرة أو فارغة — الحزمة تحمل أسرارًا كاملة."""
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise ExportCryptoError(f"كلمة سر الحزمة يجب أن تكون {MIN_PASSWORD_LENGTH} حرفًا على الأقل.")
    if len(set(password)) < 4:
        raise ExportCryptoError("كلمة سر الحزمة ضعيفة جدًا — استخدم كلمة سر أقوى.")


def encrypt_bytes(data: bytes, password: str) -> bytes:
    """يشفّر البيانات ويعيد الحاوية كاملة (ترويسة + نص مشفر)."""
    check_password_strength(password)
    salt = os.urandom(SALT_BYTES)
    iv = os.urandom(IV_BYTES)
    key, mac_key = _derive(password, salt, KDF_ITERATIONS)

    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()

    header = {
        "format": "admrail-export",
        "version": FORMAT_VERSION,
        "kdf": KDF_NAME,
        "iterations": KDF_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "cipher": "aes-256-cbc",
        # اسم خوارزمية المصادقة جزء من الترويسة الموقّعة؛ "mac" نفسها للبصمة.
        "mac_algorithm": "hmac-sha256",
        "plaintext_sha256": hashlib.sha256(data).hexdigest(),
        "plaintext_size": len(data),
    }
    header_bytes = json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8")
    mac = hmac.new(mac_key, header_bytes + b"\n" + ciphertext, hashlib.sha256).digest()
    header["mac"] = base64.b64encode(mac).decode("ascii")
    header_bytes = json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return MAGIC + header_bytes + b"\n" + ciphertext


def is_encrypted(data: bytes) -> bool:
    return data.startswith(MAGIC)


def decrypt_bytes(blob: bytes, password: str) -> bytes:
    """يفك الحاوية. يرفض كلمة سر خاطئة أو أي تعديل قبل أن يفك بايتًا."""
    if not is_encrypted(blob):
        raise ExportCryptoError("الملف ليس حزمة مشفرة بصيغة Admrail (ADMRAIL-EXP1).")
    body = blob[len(MAGIC) :]
    newline = body.find(b"\n")
    if newline < 0:
        raise ExportCryptoError("ترويسة الحزمة ناقصة أو مقطوعة.")
    try:
        header = json.loads(body[:newline].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportCryptoError("ترويسة الحزمة غير مقروءة.") from exc
    ciphertext = body[newline + 1 :]
    if header.get("format") != "admrail-export" or header.get("kdf") != KDF_NAME:
        raise ExportCryptoError("صيغة الحزمة غير معروفة — حدّث البرنامج.")
    try:
        salt = base64.b64decode(header["salt"])
        iv = base64.b64decode(header["iv"])
        expected_mac = base64.b64decode(header["mac"])
        iterations = int(header["iterations"])
    except (KeyError, ValueError) as exc:
        raise ExportCryptoError("ترويسة الحزمة ناقصة.") from exc
    if not MIN_KDF_ITERATIONS <= iterations <= MAX_KDF_ITERATIONS:
        # القيمة من الملف لا منّا: تُرفض قبل أي اشتقاق مفتاح.
        raise ExportCryptoError(
            "عدد تكرارات فك التشفير في ترويسة الحزمة خارج المدى المقبول "
            f"({iterations}) — الحزمة غير سليمة أو معدَّلة، ولم يُنفَّذ أي اشتقاق."
        )

    key, mac_key = _derive(password, salt, iterations)
    unsigned = {k: v for k, v in header.items() if k != "mac"}
    unsigned_bytes = json.dumps(unsigned, ensure_ascii=False, sort_keys=True).encode("utf-8")
    actual_mac = hmac.new(mac_key, unsigned_bytes + b"\n" + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_mac, actual_mac):
        raise ExportCryptoError("كلمة السر غير صحيحة، أو الحزمة تغيّرت بعد تصديرها.")

    try:
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        padded = decryptor.update(ciphertext) + decryptor.finalize()
        unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
        plaintext = unpadder.update(padded) + unpadder.finalize()
    except ValueError as exc:
        raise ExportCryptoError("تعذّر فك الحزمة — الملف تالف أو مقطوع.") from exc

    if hashlib.sha256(plaintext).hexdigest() != header.get("plaintext_sha256"):
        raise ExportCryptoError("محتوى الحزمة لا يطابق بصمتها — الملف تالف.")
    return plaintext


def describe_header(blob: bytes) -> dict:
    """ترويسة الحزمة بلا كلمة سر — للعرض والتشخيص فقط (بلا فك)."""
    if not is_encrypted(blob):
        raise ExportCryptoError("الملف ليس حزمة مشفرة بصيغة Admrail.")
    body = blob[len(MAGIC) :]
    newline = body.find(b"\n")
    if newline < 0:
        raise ExportCryptoError("ترويسة الحزمة ناقصة.")
    header = json.loads(body[:newline].decode("utf-8"))
    header.pop("mac", None)
    return header


_CHUNK = 1024 * 1024


def _parse_header(header):
    if header.get("format") != "admrail-export" or header.get("kdf") != KDF_NAME:
        raise ExportCryptoError("صيغة الحزمة غير معروفة — حدّث البرنامج.")
    try:
        salt = base64.b64decode(header["salt"])
        iv = base64.b64decode(header["iv"])
        expected_mac = base64.b64decode(header["mac"])
        iterations = int(header["iterations"])
    except (KeyError, ValueError) as exc:
        raise ExportCryptoError("ترويسة الحزمة ناقصة.") from exc
    if not MIN_KDF_ITERATIONS <= iterations <= MAX_KDF_ITERATIONS:
        raise ExportCryptoError(
            "عدد تكرارات فك التشفير في ترويسة الحزمة خارج المدى المقبول "
            f"({iterations}) — الحزمة غير سليمة أو معدَّلة، ولم يُنفَّذ أي اشتقاق."
        )
    return salt, iv, expected_mac, iterations


def encrypt_file(src, dst, password: str) -> None:
    """تشفير متدفق ملف→ملف بنفس صيغة encrypt_bytes (بند 19).

    الذاكرة بقدر قطعة واحدة مهما كبرت الحزمة: مرور أول لبصمة النص
    الصريح وحجمه (يلزمان الترويسة)، ثم تشفير قطعة قطعة إلى ملف مؤقت
    مع MAC تدريجي، ثم تجميع الترويسة + النص المشفر نسخًا متدفقًا.
    """
    check_password_strength(password)
    src, dst = Path(src), Path(dst)
    digest = hashlib.sha256()
    size = 0
    with src.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
            size += len(chunk)
    salt = os.urandom(SALT_BYTES)
    iv = os.urandom(IV_BYTES)
    key, mac_key = _derive(password, salt, KDF_ITERATIONS)
    header = {
        "format": "admrail-export",
        "version": FORMAT_VERSION,
        "kdf": KDF_NAME,
        "iterations": KDF_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "cipher": "aes-256-cbc",
        "mac_algorithm": "hmac-sha256",
        "plaintext_sha256": digest.hexdigest(),
        "plaintext_size": size,
    }
    unsigned = json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8")
    mac = hmac.new(mac_key, unsigned + b"\n", hashlib.sha256)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".export-enc-", dir=str(dst.parent))
    try:
        padder = padding.PKCS7(algorithms.AES.block_size).padder()
        encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        with src.open("rb") as handle, os.fdopen(fd, "wb") as cipher_out:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                out = encryptor.update(padder.update(chunk))
                if out:
                    mac.update(out)
                    cipher_out.write(out)
            out = encryptor.update(padder.finalize()) + encryptor.finalize()
            mac.update(out)
            cipher_out.write(out)
        header["mac"] = base64.b64encode(mac.digest()).decode("ascii")
        header_bytes = json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8")
        fd2, final_name = tempfile.mkstemp(prefix=".export-enc-", dir=str(dst.parent))
        try:
            with os.fdopen(fd2, "wb") as out_handle, open(tmp_name, "rb") as cipher_in:
                out_handle.write(MAGIC + header_bytes + b"\n")
                for chunk in iter(lambda: cipher_in.read(_CHUNK), b""):
                    out_handle.write(chunk)
                out_handle.flush()
                os.fsync(out_handle.fileno())
            os.replace(final_name, dst)
        except BaseException:
            Path(final_name).unlink(missing_ok=True)
            raise
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def decrypt_file(src, dst, password: str) -> None:
    """فك متدفق ملف→ملف بنفس صيغة decrypt_bytes (بند 19).

    MAC يُتحقق بمرور كامل على النص المشفر قبل فك أي بايت (encrypt-then-MAC
    كما في الصيغة)، ثم الفك قطعة قطعة والتحقق من بصمة النص الصريح؛
    أي فشل يحذف الناتج فلا يبقى ملف نصف مفكوك.
    """
    src, dst = Path(src), Path(dst)
    with src.open("rb") as handle:
        magic = handle.read(len(MAGIC))
        if magic != MAGIC:
            raise ExportCryptoError("الملف ليس حزمة مشفرة بصيغة Admrail (ADMRAIL-EXP1).")
        header_line = handle.readline(1024 * 1024)
        if not header_line.endswith(b"\n"):
            raise ExportCryptoError("ترويسة الحزمة ناقصة أو مقطوعة.")
        cipher_offset = handle.tell()
    try:
        header = json.loads(header_line[:-1].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportCryptoError("ترويسة الحزمة غير مقروءة.") from exc
    salt, iv, expected_mac, iterations = _parse_header(header)
    key, mac_key = _derive(password, salt, iterations)
    unsigned = {k: v for k, v in header.items() if k != "mac"}
    unsigned_bytes = json.dumps(unsigned, ensure_ascii=False, sort_keys=True).encode("utf-8")
    mac = hmac.new(mac_key, unsigned_bytes + b"\n", hashlib.sha256)
    with src.open("rb") as handle:
        handle.seek(cipher_offset)
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            mac.update(chunk)
    if not hmac.compare_digest(expected_mac, mac.digest()):
        raise ExportCryptoError("كلمة السر غير صحيحة، أو الحزمة تغيّرت بعد تصديرها.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".export-dec-", dir=str(dst.parent))
    try:
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
        digest = hashlib.sha256()
        with src.open("rb") as handle, os.fdopen(fd, "wb") as out_handle:
            handle.seek(cipher_offset)
            try:
                for chunk in iter(lambda: handle.read(_CHUNK), b""):
                    plain = unpadder.update(decryptor.update(chunk))
                    if plain:
                        digest.update(plain)
                        out_handle.write(plain)
                plain = unpadder.update(decryptor.finalize()) + unpadder.finalize()
            except ValueError as exc:
                raise ExportCryptoError("تعذّر فك الحزمة — الملف تالف أو مقطوع.") from exc
            if plain:
                digest.update(plain)
                out_handle.write(plain)
            out_handle.flush()
            os.fsync(out_handle.fileno())
        if digest.hexdigest() != header.get("plaintext_sha256"):
            raise ExportCryptoError("محتوى الحزمة لا يطابق بصمتها — الملف تالف.")
        os.replace(tmp_name, dst)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
