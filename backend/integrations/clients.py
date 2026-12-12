"""عملاء الربط الفعلي مع ETA وZATCA — خلف حد نقل (transport) واحد.

كل نداء شبكة يمرّ عبر كائن ``Transport``، وافتراضيه ``UrllibTransport``
(مكتبة بايثون القياسية، بلا اعتمادية جديدة). الاختبارات تحقن نقلًا وهميًا
فلا تلمس الشبكة إطلاقًا.

قاعدة الفشل: لا نجاح وهمي. رد غير 2xx يرفع ``TransportError`` ومعه
``retryable`` — 5xx/انقطاع الشبكة قابل لإعادة المحاولة، و4xx ليس كذلك.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import crypto

DEFAULT_TIMEOUT = 20

ZATCA_SANDBOX_URL = "https://gw-fatoora.zatca.gov.sa/e-invoicing/developer-portal"
ZATCA_PRODUCTION_URL = "https://gw-fatoora.zatca.gov.sa/e-invoicing/core"
ETA_SANDBOX_URL = "https://api.preprod.invoicing.eta.gov.eg"
ETA_PRODUCTION_URL = "https://api.invoicing.eta.gov.eg"


class TransportError(Exception):
    """فشل نداء شبكة — ``retryable`` يقول هل يُعاد تلقائيًا أم لا."""

    def __init__(self, message: str, *, retryable: bool = True, status_code: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class SubmissionRejected(Exception):
    """الجهة رفضت المستند (بيانات/توقيع) — إعادة المحاولة بلا تعديل بلا فائدة."""


@dataclass
class HttpResponse:
    status_code: int
    body: dict = field(default_factory=dict)
    text: str = ""
    headers: dict = field(default_factory=dict)


class Transport:
    """واجهة النقل — كل ما يحتاجه العميل من الشبكة."""

    def request(self, method: str, url: str, *, body: bytes | None = None, headers: dict | None = None) -> HttpResponse:
        raise NotImplementedError

    def post_json(self, url: str, payload: dict, headers: dict | None = None) -> HttpResponse:
        merged = {"Content-Type": "application/json", **(headers or {})}
        return self.request("POST", url, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=merged)

    def post_form(self, url: str, fields: dict, headers: dict | None = None) -> HttpResponse:
        merged = {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
        return self.request("POST", url, body=urllib.parse.urlencode(fields).encode(), headers=merged)

    def post_raw(self, url: str, body: bytes, headers: dict | None = None) -> HttpResponse:
        return self.request("POST", url, body=body, headers=headers or {})


class UrllibTransport(Transport):
    """النقل الافتراضي — مكتبة بايثون القياسية فقط."""

    def __init__(self, timeout: int = DEFAULT_TIMEOUT):
        self.timeout = timeout

    def request(self, method, url, *, body=None, headers=None):
        request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                return HttpResponse(
                    status_code=response.status,
                    body=_maybe_json(raw),
                    text=raw,
                    headers=dict(response.headers.items()),
                )
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            # 4xx خطأ في الطلب نفسه (بيانات/توقيع/اعتماد) — لا يُعاد.
            retryable = exc.code >= 500 or exc.code in (408, 429)
            raise TransportError(
                f"رد غير متوقع من الجهة ({exc.code}): {raw[:300]}", retryable=retryable, status_code=exc.code
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(f"تعذّر الوصول إلى خدمة الربط: {exc}", retryable=True) from exc


def default_transport() -> Transport:
    """النقل المستخدم افتراضيًا — الاختبارات تستبدله بنقل وهمي بلا شبكة."""
    return UrllibTransport()


def _maybe_json(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {"data": parsed}


def _base_url(settings_obj, sandbox: str, production: str) -> str:
    """عنوان الخدمة: المُدخل يدويًا أولًا، وإلا عنوان البيئة الرسمي."""
    configured = (getattr(settings_obj, "api_base_url", "") or "").strip()
    if configured:
        return configured.rstrip("/")
    from .models import IntegrationSettings

    if settings_obj.environment == IntegrationSettings.Environment.PRODUCTION:
        return production
    return sandbox


# ---------------------------------------------------------------------------
# مصر — ETA
# ---------------------------------------------------------------------------


class EtaClient:
    """عميل مصلحة الضرائب المصرية: OAuth2 (client_credentials) ثم إرسال مستند."""

    def __init__(self, settings_obj, transport: Transport | None = None):
        self.settings = settings_obj
        self.transport = transport or default_transport()

    @property
    def base_url(self) -> str:
        return _base_url(self.settings, ETA_SANDBOX_URL, ETA_PRODUCTION_URL)

    def get_token(self) -> str:
        """توكن الوصول — يُطلب لكل عملية ولا يُخزَّن في قاعدة البيانات."""
        response = self.transport.post_form(
            f"{self.base_url}/connect/token",
            {
                "grant_type": "client_credentials",
                "client_id": self.settings.client_id,
                "client_secret": self.settings.client_secret,
            },
        )
        token = (response.body or {}).get("access_token")
        if not token:
            raise TransportError("لم تُرجع ETA توكن وصول — راجع معرّف العميل والسر.", retryable=False)
        return token

    def submit_document(self, document: dict, seal: dict | None = None) -> dict:
        """إرسال مستند واحد؛ يعيد ملخصًا موحدًا للحالة والمرجع."""
        token = self.get_token()
        payload = {"documents": [document]}
        if seal:
            payload["signatures"] = {document.get("internalID", ""): seal}
        response = self.transport.post_json(
            f"{self.base_url}/api/v1.0/documentsubmissions",
            payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        body = response.body or {}
        accepted = body.get("acceptedDocuments") or []
        rejected = body.get("rejectedDocuments") or []
        if accepted:
            first = accepted[0]
            return {
                "status": "accepted",
                "reference": first.get("uuid") or first.get("longId") or "",
                "submission_id": body.get("submissionId", ""),
                "raw": body,
            }
        if rejected:
            reason = (rejected[0].get("error") or {}).get("message") or "رفضت ETA المستند."
            raise SubmissionRejected(str(reason))
        raise TransportError("رد ETA بلا مستندات مقبولة أو مرفوضة — لا يمكن تحديد النتيجة.", retryable=True)


# ---------------------------------------------------------------------------
# السعودية — ZATCA
# ---------------------------------------------------------------------------


class ZatcaClient:
    """عميل ZATCA: تسجيل CSID (امتثال ثم إنتاج) بالـOTP، ثم إخلاء/إبلاغ."""

    def __init__(self, settings_obj, transport: Transport | None = None):
        self.settings = settings_obj
        self.transport = transport or default_transport()

    @property
    def base_url(self) -> str:
        return _base_url(self.settings, ZATCA_SANDBOX_URL, ZATCA_PRODUCTION_URL)

    def _csid_headers(self, csid: str | None = None, secret: str | None = None) -> dict:
        """مصادقة CSID: اسم المستخدم هو محتوى الشهادة base64، والسرّ هو السرّ.

        الشهادة (binarySecurityToken) أطول من أن تُخزَّن في حقل معرّف العميل،
        فنحفظ الشهادة PEM ونشتق منها التوكن عند كل نداء.
        """
        user = csid or _csr_body(self.settings.certificate or "")
        token = base64.b64encode(f"{user}:{secret or self.settings.client_secret}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {token}", "Accept-Version": "V2"}

    def request_csid(self, csr_pem: str, otp: str, *, compliance: bool = True) -> dict:
        """طلب شهادة CSID: مسار الامتثال أولًا ثم مسار الإنتاج.

        OTP يأتي من بوابة فاتورة (Portal) ويُستخدم مرة واحدة؛ لا يُخزَّن.
        """
        path = "/compliance" if compliance else "/production/csids"
        headers = {"OTP": otp, "Accept-Version": "V2", "Content-Type": "application/json"}
        if not compliance:
            # طلب شهادة الإنتاج يُصادَق بشهادة الامتثال المحفوظة.
            headers.update(self._csid_headers())
        response = self.transport.post_raw(
            f"{self.base_url}{path}",
            json.dumps({"csr": _csr_body(csr_pem)}).encode("utf-8"),
            headers=headers,
        )
        body = response.body or {}
        token = body.get("binarySecurityToken")
        secret = body.get("secret")
        if not token or not secret:
            raise TransportError("لم تُرجع ZATCA شهادة (binarySecurityToken/secret) — تحقق من الـOTP.", retryable=False)
        return {
            "binary_security_token": token,
            "secret": secret,
            "certificate": _decode_token(token),
            "request_id": body.get("requestID", ""),
            "compliance": compliance,
        }

    def submit_signed_invoice(
        self,
        signed_xml: str,
        *,
        invoice_hash: str,
        invoice_uuid: str,
        csid: str | None = None,
        secret: str | None = None,
        clearance: bool = True,
    ) -> dict:
        """إخلاء (فاتورة B2B) أو إبلاغ (فاتورة B2C) — المستند الموقّع base64."""
        path = "/invoices/clearance/single" if clearance else "/invoices/reporting/single"
        headers = {
            **self._csid_headers(csid, secret),
            "Content-Type": "application/json",
            "Clearance-Status": "1" if clearance else "0",
        }
        payload = {
            "invoiceHash": invoice_hash,
            "uuid": str(invoice_uuid),
            "invoice": base64.b64encode(signed_xml.encode("utf-8")).decode("ascii"),
        }
        response = self.transport.post_json(f"{self.base_url}{path}", payload, headers=headers)
        body = response.body or {}
        status = str(body.get("clearanceStatus") or body.get("reportingStatus") or "").upper()
        if status in ("CLEARED", "REPORTED"):
            return {
                "status": "accepted",
                "reference": body.get("requestID") or invoice_uuid,
                "warnings": body.get("validationResults", {}).get("warningMessages", []),
                "raw": body,
            }
        errors = body.get("validationResults", {}).get("errorMessages") or []
        if errors or status in ("NOT_CLEARED", "NOT_REPORTED"):
            message = "; ".join(str(item.get("message", item)) for item in errors) or "رفضت ZATCA المستند."
            raise SubmissionRejected(message)
        raise TransportError("رد ZATCA بلا حالة إخلاء/إبلاغ معروفة.", retryable=True)


def _csr_body(csr_pem: str) -> str:
    """جسم CSR المطلوب من ZATCA: base64 للمحتوى فقط."""
    body = "".join(line for line in csr_pem.splitlines() if "-----" not in line)
    return body.strip()


def _decode_token(token: str) -> str:
    """binarySecurityToken عادة base64 لشهادة PEM — نفكّها إن أمكن."""
    try:
        decoded = base64.b64decode(token, validate=True).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 — قد يكون التوكن نصًا كما هو
        return token
    if "BEGIN CERTIFICATE" in decoded:
        return decoded
    return token


def generate_csr(
    private_key_pem: str,
    *,
    common_name: str,
    organization: str,
    country: str = "SA",
    invoice_type: str = "1100",
    address: str = "",
    business_category: str = "",
) -> str:
    """CSR بامتدادات قالب ZATCA — يُرسل مع OTP لإصدار CSID."""
    return crypto.generate_zatca_csr(
        private_key_pem,
        common_name=common_name,
        organization=organization,
        country=country,
        invoice_type=invoice_type,
        address=address,
        business_category=business_category,
    )
