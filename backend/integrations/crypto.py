"""التوقيع والتشفير للفاتورة الإلكترونية — بلا أي اتصال شبكي.

كل ما هنا دوال خالصة (نص داخل، نص خارج) تعمل أوفلاين تمامًا، حتى تُختبر
بلا شبكة وحتى تُستعمل في المعاينة قبل وجود شهادة حقيقية:

* ZATCA (السعودية) — المرحلة الثانية:
  - بصمة SHA-256 على مستند UBL بعد تجريده من كتل التوقيع.
  - توقيع ECDSA (secp256k1) بالمفتاح الخاص على البصمة.
  - الختم التشفيري: حقن ``ext:UBLExtensions`` يحوي ``ds:Signature``
    (SignedInfo/DigestValue/SignatureValue/KeyInfo) كأول عنصر في الفاتورة.
  - QR المرحلة الثانية: وسوم TLV من 1 إلى 9 (اسم البائع، الرقم الضريبي،
    الطابع الزمني، الإجمالي، الضريبة، بصمة الفاتورة، التوقيع، المفتاح
    العام، ختم التوقيع).

* ETA (مصر):
  - الختم الإلكتروني على مستند JSON: توقيع المفتاح الخاص على البايتات
    المضغوطة (compact) للمستند، ثم base64.

تحذير مقصود: التطبيع (canonicalization) هنا مبسّط — ترتيب السمات ونزع
المسافات بين الوسوم — وليس C14N 1.1 الكامل الذي تشترطه ZATCA في القبول
النهائي. الشهادة الحقيقية والتحقق النهائي عند الجهة يبقيان شرطًا للاعتماد،
والدليل على ذلك في ``docs/tax-integration-ar.md``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from xml.sax.saxutils import escape


from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import NameOID
from core.clock import today as clock_today

CENT = Decimal("0.01")

# مساحات الأسماء الرسمية — تُسجّل عند التطبيع حتى تبقى البادئات كما هي.
_NAMESPACES = {
    "": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "ext": "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2",
    "sig": "urn:oasis:names:specification:ubl:schema:xsd:CommonSignatureComponents-2",
    "sac": "urn:oasis:names:specification:ubl:schema:xsd:SignatureAggregateComponents-2",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}


class CryptoError(Exception):
    """خطأ في التوقيع/الشهادة — برسالة عربية صريحة للمستخدم."""


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# أدوات عامة
# ---------------------------------------------------------------------------


def sha256_b64(data: bytes | str) -> str:
    """بصمة SHA-256 بترميز base64 — الشكل الذي تتوقعه الجهتان."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def load_private_key(pem: str, password: str | None = None):
    """تحميل مفتاح خاص من PEM — ECDSA أو RSA."""
    if not pem or not pem.strip():
        raise CryptoError("لا يوجد مفتاح خاص محفوظ — أدخل المفتاح الخاص من شهادة الربط أولًا.")
    try:
        return serialization.load_pem_private_key(pem.encode("utf-8"), password=password.encode() if password else None)
    except Exception as exc:  # noqa: BLE001 — أي فشل تحميل يعني مفتاحًا غير صالح
        raise CryptoError(f"المفتاح الخاص غير صالح أو تالف: {exc}") from exc


def load_certificate(pem: str):
    """تحميل شهادة X.509 من PEM."""
    if not pem or not pem.strip():
        raise CryptoError("لا توجد شهادة محفوظة — أدخل الشهادة من جهة الربط أولًا.")
    try:
        return x509.load_pem_x509_certificate(pem.encode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise CryptoError(f"الشهادة غير صالحة أو تالفة: {exc}") from exc


def public_key_b64(pem: str) -> str:
    """المفتاح العام (SubjectPublicKeyInfo DER) بترميز base64 — وسم QR رقم 8."""
    key = load_private_key(pem)
    der = key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return base64.b64encode(der).decode("ascii")


def sign_digest(private_key_pem: str, data: bytes | str, *, algorithm: str = "ecdsa") -> bytes:
    """توقيع البيانات بالمفتاح الخاص. ECDSA يعيد DER، وRSA يعيد PKCS1v15."""
    key = load_private_key(private_key_pem)
    if isinstance(data, str):
        data = data.encode("utf-8")
    # نوع المفتاح هو الحاكم، لا الوسيط: مفتاح EC لا يقبل توقيع RSA والعكس.
    if isinstance(key, rsa.RSAPrivateKey):
        return key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    if isinstance(key, ec.EllipticCurvePrivateKey):
        return key.sign(data, ec.ECDSA(hashes.SHA256()))
    raise CryptoError("نوع المفتاح غير مدعوم للتوقيع — المطلوب ECDSA أو RSA.")


def _load_any_key(pem: str):
    """تحميل مفتاح عام أو خاص من PEM — التحقق يحتاج العام، والاختبار يمرّر الخاص."""
    try:
        return load_private_key(pem)
    except CryptoError:
        try:
            return serialization.load_pem_public_key(pem.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise CryptoError(f"المفتاح غير صالح أو تالف: {exc}") from exc


def verify_digest(public_key_pem: str, data: bytes | str, signature: bytes, *, algorithm: str = "ecdsa") -> bool:
    """التحقق من توقيع — يُستعمل في الاختبارات ولفحص ما بنيناه."""
    key = _load_any_key(public_key_pem)
    if hasattr(key, "public_key"):
        key = key.public_key()
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        if isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        elif isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
        else:
            raise CryptoError("نوع المفتاح غير مدعوم للتحقق.")
        return True
    except Exception:  # noqa: BLE001 — أي استثناء يعني توقيعًا غير صحيح
        return False


# ---------------------------------------------------------------------------
# ZATCA — البصمة والتطبيع والتوقيع
# ---------------------------------------------------------------------------

_SIGNATURE_BLOCK = re.compile(r"<ext:UBLExtensions[\s>].*?</ext:UBLExtensions>", re.DOTALL)
# كتلة QR وكتلة التوقيع تُستبعدان من البصمة كذلك — قواعد ZATCA BR-KSA-26
# (XML Implementation Standard v1.2، ص ٥٥): احذف UBLExtensions، ثم
# AdditionalDocumentReference حيث ID = QR، ثم cac:Signature، ثم طبّع C14N11.
_QR_BLOCK = re.compile(
    r"<cac:AdditionalDocumentReference>\s*<cbc:ID>QR</cbc:ID>.*?</cac:AdditionalDocumentReference>", re.DOTALL
)
_SIGNATURE_ELEMENT = re.compile(r"<cac:Signature[\s>].*?</cac:Signature>", re.DOTALL)
_BETWEEN_TAGS = re.compile(r">\s+<")


def canonicalize_xml(xml: str) -> str:
    """تطبيع C14N 1.1 الحقيقي — يُطبَّع المستند كاملًا كما تشترطه ZATCA."""
    from .canonical import c14n11

    return c14n11(xml)


def strip_signature(xml: str) -> str:
    """المستند قبل التوقيع — البصمة على ما لا يحتوي توقيعًا ولا QR.

    خطوات BR-KSA-26 بالترتيب: UBLExtensions، ثم مرجع QR، ثم cac:Signature.
    """
    return _SIGNATURE_ELEMENT.sub("", _QR_BLOCK.sub("", _SIGNATURE_BLOCK.sub("", xml)))


def zatca_invoice_hash(xml: str) -> str:
    """بصمة الفاتورة (وسم QR رقم 6 وقيمة DigestValue) بترميز base64."""
    return sha256_b64(canonicalize_xml(strip_signature(xml)))


_XADES_NS = (
    'xmlns:ext="urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2" '
    'xmlns:sig="urn:oasis:names:specification:ubl:schema:xsd:CommonSignatureComponents-2" '
    'xmlns:sac="urn:oasis:names:specification:ubl:schema:xsd:SignatureAggregateComponents-2" '
    'xmlns:ds="http://www.w3.org/2000/09/xmldsig#" '
    'xmlns:xades="http://uri.etsi.org/01903/v1.3.2#"'
)

SIGNATURE_ID = "signature"
PROPERTIES_ID = "xadesSignedProperties"


def _canonical_fragment(fragment: str) -> str:
    """تطبيع جزء XML مستقل: يُلفّ بجذر يحمل مساحات الأسماء ثم يُنزع الجذر."""
    from .canonical import c14n11

    canonical = c14n11(f"<wrapper {_XADES_NS}>{fragment}</wrapper>")
    return canonical[canonical.index(">") + 1 : canonical.rindex("</wrapper>")]


def _signing_time(moment: datetime | None = None) -> str:
    """وقت التوقيع بصيغة UTC التي تطلبها XAdES."""
    return (moment or datetime.utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _signed_properties(certificate_pem: str, signing_time: str) -> str:
    """xades:SignedProperties — بصمة الشهادة وسلسلة المُصدر والرقم التسلسلي."""
    cert = load_certificate(certificate_pem)
    cert_der = cert.public_bytes(serialization.Encoding.DER)
    cert_digest = base64.b64encode(hashlib.sha256(cert_der).digest()).decode("ascii")
    return (
        f'<xades:SignedProperties Id="{PROPERTIES_ID}">'
        "<xades:SignedSignatureProperties>"
        f"<xades:SigningTime>{signing_time}</xades:SigningTime>"
        "<xades:SigningCertificate><xades:Cert><xades:CertDigest>"
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f"<ds:DigestValue>{cert_digest}</ds:DigestValue>"
        "</xades:CertDigest><xades:IssuerSerial>"
        f"<ds:X509IssuerName>{escape(cert.issuer.rfc4514_string())}</ds:X509IssuerName>"
        f"<ds:X509SerialNumber>{cert.serial_number}</ds:X509SerialNumber>"
        "</xades:IssuerSerial></xades:Cert></xades:SigningCertificate>"
        "</xades:SignedSignatureProperties></xades:SignedProperties>"
    )


def _signed_info(invoice_digest: str, properties_digest: str) -> str:
    """ds:SignedInfo بمرجعين: بيانات الفاتورة، وخصائص التوقيع نفسها."""
    return (
        "<ds:SignedInfo>"
        '<ds:CanonicalizationMethod Algorithm="http://www.w3.org/2006/12/xml-c14n11"/>'
        '<ds:SignatureMethod Algorithm="http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256"/>'
        '<ds:Reference Id="invoiceSignedData" URI="">'
        '<ds:Transforms><ds:Transform Algorithm="http://www.w3.org/TR/1999/REC-xpath-19991116">'
        "<ds:XPath>not(//ancestor-or-self::ext:UBLExtensions)</ds:XPath></ds:Transform>"
        '<ds:Transform Algorithm="http://www.w3.org/2006/12/xml-c14n11"/></ds:Transforms>'
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f"<ds:DigestValue>{invoice_digest}</ds:DigestValue>"
        "</ds:Reference>"
        f'<ds:Reference URI="#{PROPERTIES_ID}">'
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f"<ds:DigestValue>{properties_digest}</ds:DigestValue>"
        "</ds:Reference>"
        "</ds:SignedInfo>"
    )


def _signature_block(
    *,
    signature_b64: str,
    signed_info: str,
    properties: str,
    certificate_pem: str,
) -> str:
    """كتلة UBLExtensions/XAdES كاملة، بمساحات أسماء معلنة في مكانها."""
    cert_body = "".join(line for line in certificate_pem.splitlines() if "-----" not in line)
    return (
        f"<ext:UBLExtensions {_XADES_NS}><ext:UBLExtension><ext:ExtensionContent>"
        "<sig:UBLDocumentSignatures><sac:SignatureInformation>"
        "<cbc:ID>urn:oasis:names:specification:ubl:signature:1</cbc:ID>"
        "<cbc:SignatureMethod>urn:oasis:names:specification:ubl:signature:1</cbc:SignatureMethod>"
        "<sac:ReferencedSignatureID>urn:oasis:names:specification:ubl:signature:Invoice</sac:ReferencedSignatureID>"
        f'<ds:Signature Id="{SIGNATURE_ID}">'
        f"{signed_info}"
        f"<ds:SignatureValue>{signature_b64}</ds:SignatureValue>"
        "<ds:KeyInfo><ds:X509Data>"
        f"<ds:X509Certificate>{cert_body}</ds:X509Certificate>"
        "</ds:X509Data></ds:KeyInfo>"
        f'<ds:Object><xades:QualifyingProperties Target="{SIGNATURE_ID}">'
        f"{properties}"
        "</xades:QualifyingProperties></ds:Object>"
        "</ds:Signature>"
        "</sac:SignatureInformation></sig:UBLDocumentSignatures>"
        "</ext:ExtensionContent></ext:UBLExtension></ext:UBLExtensions>"
    )


def sign_zatca_invoice(
    xml: str,
    private_key_pem: str,
    certificate_pem: str,
    *,
    signing_time: datetime | None = None,
) -> dict:
    """ختم كامل: بصمة الفاتورة، خصائص التوقيع، SignedInfo، ثم التوقيع عليها.

    التوقيع يقع على SignedInfo المطبَّع (لا على البصمة وحدها) كما تطلب XAdES،
    وQR يستعمل نفس التوقيع.
    """
    invoice_digest = zatca_invoice_hash(xml)
    properties = _signed_properties(certificate_pem, _signing_time(signing_time))
    properties_digest = sha256_b64(_canonical_fragment(properties))
    signed_info = _signed_info(invoice_digest, properties_digest)
    signature = sign_digest(private_key_pem, _canonical_fragment(signed_info))
    return {
        "invoice_digest": invoice_digest,
        "properties": properties,
        "properties_digest": properties_digest,
        "signed_info": signed_info,
        "signature_b64": base64.b64encode(signature).decode("ascii"),
    }


def stamp_zatca_invoice(
    xml: str,
    private_key_pem: str,
    certificate_pem: str,
    *,
    signing_time: datetime | None = None,
    signed: dict | None = None,
) -> str:
    """حقن كتلة UBLExtensions في المستند كأول عنصر قبل طرف المورّد."""
    signed = signed or sign_zatca_invoice(xml, private_key_pem, certificate_pem, signing_time=signing_time)
    block = _signature_block(
        signature_b64=signed["signature_b64"],
        signed_info=signed["signed_info"],
        properties=signed["properties"],
        certificate_pem=certificate_pem,
    )
    anchor = "<cac:AccountingSupplierParty>"
    if anchor not in xml:
        raise CryptoError("مستند UBL لا يحوي طرف المورّد — لا يمكن ختمه.")
    head, tail = xml.split(anchor, 1)
    return f"{head}{block}{anchor}{tail}"


def insert_qr_reference(xml: str, qr_b64: str) -> str:
    """إضافة مرجع QR (KSA-14) إلى المستند المبسّط بعد التوقيع.

    QR المبسّط يحمل التوقيع نفسه (وسم 7)، فيُبنى بعد التوقيع ويُدرج بعده؛
    وBR-KSA-26 يستبعد مرجع QR من البصمة، فإدراجه لا يغيّر بصمة الفاتورة.
    """
    reference = (
        "<cac:AdditionalDocumentReference><cbc:ID>QR</cbc:ID>"
        f'<cac:Attachment><cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{qr_b64}'
        "</cbc:EmbeddedDocumentBinaryObject></cac:Attachment></cac:AdditionalDocumentReference>"
    )
    anchor = "<cac:AccountingSupplierParty>"
    if anchor not in xml:
        raise CryptoError("مستند UBL لا يحوي طرف المورّد — لا يمكن إدراج QR.")
    head, tail = xml.split(anchor, 1)
    return f"{head}{reference}{anchor}{tail}"


def verify_zatca_stamp(stamped_xml: str, certificate_pem: str) -> bool:
    """التحقق من ختم UBL: توقيع SignedInfo وبصمة خصائص التوقيع."""
    try:
        signed_info = "<ds:SignedInfo>" + stamped_xml.split("<ds:SignedInfo>", 1)[1].split("</ds:SignedInfo>", 1)[0]
        signed_info += "</ds:SignedInfo>"
        signature_b64 = stamped_xml.split("<ds:SignatureValue>", 1)[1].split("</ds:SignatureValue>", 1)[0]
        properties = (
            f'<xades:SignedProperties Id="{PROPERTIES_ID}">'
            + stamped_xml.split(f'<xades:SignedProperties Id="{PROPERTIES_ID}">', 1)[1].split(
                "</xades:SignedProperties>", 1
            )[0]
            + "</xades:SignedProperties>"
        )
    except IndexError:
        return False
    cert = load_certificate(certificate_pem)
    public_pem = (
        cert.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    if not verify_digest(public_pem, _canonical_fragment(signed_info), base64.b64decode(signature_b64)):
        return False
    # بصمة خصائص التوقيع داخل SignedInfo يجب أن تطابق ما في المستند.
    return sha256_b64(_canonical_fragment(properties)) in signed_info


def zatca_stamp_digests(stamped_xml: str) -> list[str]:
    """قيم DigestValue داخل SignedInfo بالترتيب — للتشخيص والاختبار."""
    body = stamped_xml.split("<ds:SignedInfo>", 1)[1].split("</ds:SignedInfo>", 1)[0]
    return [chunk.split("</ds:DigestValue>", 1)[0] for chunk in body.split("<ds:DigestValue>")[1:]]


def build_zatca_qr_phase2(
    *,
    seller_name: str,
    vat_number: str,
    issued_at: datetime,
    total_with_vat,
    vat_total,
    invoice_hash_b64: str,
    signature_b64: str,
    public_key_b64: str,
) -> str:
    """QR المرحلة الثانية: وسوم TLV من 1 إلى 9 ثم base64 — الشكل المطلوب 2026."""
    stamp_source = b"".join(
        _tlv(tag, value)
        for tag, value in (
            (1, seller_name),
            (2, vat_number),
            (3, issued_at.strftime("%Y-%m-%dT%H:%M:%SZ")),
            (4, f"{_money(total_with_vat):.2f}"),
            (5, f"{_money(vat_total):.2f}"),
        )
    )
    fields = [
        (1, seller_name),
        (2, vat_number),
        (3, issued_at.strftime("%Y-%m-%dT%H:%M:%SZ")),
        (4, f"{_money(total_with_vat):.2f}"),
        (5, f"{_money(vat_total):.2f}"),
        (6, invoice_hash_b64),
        (7, signature_b64),
        (8, public_key_b64),
        (9, base64.b64encode(hashlib.sha256(stamp_source).digest()).decode("ascii")),
    ]
    raw = b"".join(_tlv(tag, value) for tag, value in fields)
    return base64.b64encode(raw).decode("ascii")


def _tlv(tag: int, value: str) -> bytes:
    data = str(value).encode("utf-8")
    if len(data) > 255:
        raise CryptoError(f"قيمة الوسم {tag} أطول من 255 بايت — لا تدخل في TLV.")
    return bytes([tag, len(data)]) + data


def parse_tlv(payload_b64: str) -> dict[int, str]:
    """فك TLV — يُستعمل في الاختبارات وفي عرض QR للتشخيص."""
    try:
        raw = base64.b64decode(payload_b64, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise CryptoError("حمولة QR ليست base64 صالحًا.") from exc
    out: dict[int, str] = {}
    index = 0
    while index + 2 <= len(raw):
        tag, length = raw[index], raw[index + 1]
        chunk = raw[index + 2 : index + 2 + length]
        if len(chunk) != length:
            raise CryptoError("حمولة QR مقطوعة — الطول المعلن أكبر من البيانات.")
        out[tag] = chunk.decode("utf-8", errors="replace")
        index += 2 + length
    return out


# ---------------------------------------------------------------------------
# ETA — الختم الإلكتروني
# ---------------------------------------------------------------------------


def eta_document_bytes(document: dict) -> bytes:
    """البايتات الموقّعة: JSON مضغوط بترتيب مفاتيح ثابت وبلا مسافات."""
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def eta_seal(document: dict, private_key_pem: str, *, algorithm: str | None = None) -> dict:
    """الختم الإلكتروني لمستند ETA: توقيع ثم base64، مع بصمة المستند."""
    payload = eta_document_bytes(document)
    key = load_private_key(private_key_pem)
    signature = sign_digest(private_key_pem, payload)
    kind = "RSA" if isinstance(key, rsa.RSAPrivateKey) else "ECDSA"
    return {
        "documentHash": sha256_b64(payload),
        "signature": base64.b64encode(signature).decode("ascii"),
        "algorithm": f"{kind}-SHA256",
    }


def eta_verify_seal(document: dict, seal: dict, certificate_pem: str) -> bool:
    """التحقق من الختم بالمفتاح العام للشهادة."""
    cert = load_certificate(certificate_pem)
    return verify_digest(
        cert.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode(),
        eta_document_bytes(document),
        base64.b64decode(seal["signature"]),
        algorithm=None,
    )


# ---------------------------------------------------------------------------
# شهادة تجريبية محلية — للتجربة فقط، ليست شهادة جهة
# ---------------------------------------------------------------------------


def generate_test_certificate(
    *,
    common_name: str = "ADMRAIL TEST EGS",
    organization: str = "Admrail Test",
    country: str = "SA",
    valid_days: int = 365,
    key_kind: str = "ec",
):
    """شهادة ذاتية التوقيع + مفتاح خاص، محليًا وبلا شبكة.

    للتجربة والاختبار فقط: الجهة (ZATCA/ETA) لن تقبلها، لأنها لا تحمل
    سلسلة شهادات الجهة. تُستعمل لاختبار التوقيع وQR والربط الوهمي.
    """
    if key_kind == "rsa":
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        sig_hash = hashes.SHA256()
    else:
        key = ec.generate_private_key(ec.SECP256K1())
        sig_hash = hashes.SHA256()
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, country),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )
    now = datetime.utcnow()
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=valid_days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, sig_hash)
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    return cert_pem, key_pem


def test_qr_payload(invoice, record) -> str:
    """QR المرحلة الثانية لفاتورة فعلية ببيانات اختبار محلية.

    تُستعمل من شاشة المعاينة/التجربة: المفتاح والشهادة من إعدادات الربط
    إن وُجدا، وإلا شهادة تجريبية مولّدة لحظيًا (وتُعلَن كذلك في الناتج).
    """
    from .services import build_zatca_payload  # استيراد مؤجّل: دائرة استيراد

    xml = build_zatca_payload(invoice, record)
    settings_obj = getattr(invoice.company, "integration_settings", None)
    key_pem = getattr(settings_obj, "private_key", "") if settings_obj else ""
    cert_pem = getattr(settings_obj, "certificate", "") if settings_obj else ""
    generated = False
    if not key_pem or not cert_pem:
        cert_pem, key_pem = generate_test_certificate()
        generated = True
    signed = sign_zatca_invoice(xml, key_pem, cert_pem)
    signed_xml = stamp_zatca_invoice(xml, key_pem, cert_pem, signed=signed)
    digest = signed["invoice_digest"]
    signature = signed["signature_b64"]
    issued = datetime.combine(invoice.invoice_date or clock_today(), time.min)
    qr = build_zatca_qr_phase2(
        seller_name=invoice.company.name or "",
        vat_number=record.seller_tax_number or "",
        issued_at=issued,
        total_with_vat=invoice.total,
        vat_total=invoice.tax_total,
        invoice_hash_b64=digest,
        signature_b64=signature,
        public_key_b64=public_key_b64(key_pem),
    )
    return qr, signed_xml, generated


# ---------------------------------------------------------------------------
# ZATCA — طلب الشهادة (CSR) بامتدادات القالب المطلوبة
# ---------------------------------------------------------------------------

# معرّفات ZATCA داخل طلب الشهادة: نوع الفاتورة، العنوان، النشاط، وقالب التوقيع.
ZATCA_INVOICE_TYPE_OID = "2.16.840.1.1206.4.2.3.3"
ZATCA_ADDRESS_OID = "2.16.840.1.1206.4.2.3.4"
ZATCA_BUSINESS_CATEGORY_OID = "2.16.840.1.1206.4.2.3.5"
ZATCA_TEMPLATE_OID = "1.3.6.1.4.1.311.20.2"
ZATCA_TEMPLATE_NAME = "ZATCA"


def _der_utf8(value: str) -> bytes:
    """UTF8String بترميز DER — يستخدمه OtherName في SAN."""
    data = value.encode("utf-8")
    if len(data) < 0x80:
        return b"\x0c" + bytes([len(data)]) + data
    length = len(data)
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return b"\x0c" + bytes([0x80 | len(encoded)]) + encoded + data


def generate_zatca_csr(
    private_key_pem: str,
    *,
    common_name: str,
    organization: str,
    country: str = "SA",
    invoice_type: str = "1100",
    address: str = "",
    business_category: str = "",
):
    """CSR بقالب ZATCA: القالب في SAN والخصائص الثلاث في الاسم.

    ``invoice_type`` بصيغة ZATCA: 1100 فاتورة قياسية، 0100 مبسّطة…
    ملاحظة: الشكل النهائي يخضع لتحقق الجهة (وثائق SDK) — هذا يطابق الحقول
    المعلنة، ويُختبر بإعادة قراءة الطلب لا بقبول الجهة.
    """
    key = load_private_key(private_key_pem)
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, country),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization),
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, organization),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
            x509.NameAttribute(x509.ObjectIdentifier(ZATCA_INVOICE_TYPE_OID), invoice_type),
            x509.NameAttribute(x509.ObjectIdentifier(ZATCA_ADDRESS_OID), address),
            x509.NameAttribute(x509.ObjectIdentifier(ZATCA_BUSINESS_CATEGORY_OID), business_category),
        ]
    )
    san = x509.SubjectAlternativeName(
        [x509.OtherName(x509.ObjectIdentifier(ZATCA_TEMPLATE_OID), _der_utf8(ZATCA_TEMPLATE_NAME))]
    )
    request = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(subject)
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )
    return request.public_bytes(serialization.Encoding.PEM).decode("ascii")
