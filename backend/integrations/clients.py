"""عملاء الربط الفعلي مع ETA وZATCA — خلف حد نقل (transport) واحد.

كل نداء شبكة يمرّ عبر كائن ``Transport``، وافتراضيه ``UrllibTransport``
(مكتبة بايثون القياسية، بلا اعتمادية جديدة). الاختبارات تحقن نقلًا وهميًا
فلا تلمس الشبكة إطلاقًا.

قاعدة الفشل: لا نجاح وهمي. رد غير 2xx يرفع ``TransportError`` ومعه
``retryable`` — 5xx/انقطاع الشبكة قابل لإعادة المحاولة، و4xx ليس كذلك.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.utils import timezone

from . import crypto

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 20
# سقف حجم رد الجهة: رد ضخم أو بلا نهاية لا يُستهلك في الذاكرة كلها.
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

ZATCA_SANDBOX_URL = "https://gw-fatoora.zatca.gov.sa/e-invoicing/developer-portal"
ZATCA_PRODUCTION_URL = "https://gw-fatoora.zatca.gov.sa/e-invoicing/core"
ETA_SANDBOX_URL = "https://api.preprod.invoicing.eta.gov.eg"
ETA_PRODUCTION_URL = "https://api.invoicing.eta.gov.eg"
# خدمة الهوية منفصلة عن خدمة الـAPI: التوكن يُطلب من خدمة الهوية لا من
# مضيف الـAPI. العناوين من جدول البيئات في توثيق ETA الرسمي:
# https://sdk.invoicing.eta.gov.eg/faq/ — جدول URL/Environment (Identity Service)
# وتأكيد الاستخدام: https://sdk.invoicing.eta.gov.eg/toolkit/static-config/
# (IdentityServiceUrl = https://id.preprod.eta.gov.eg/connect/token)
ETA_IDENTITY_SANDBOX_URL = "https://id.preprod.eta.gov.eg"
ETA_IDENTITY_PRODUCTION_URL = "https://id.eta.gov.eg"


class TransportError(Exception):
    """فشل نداء شبكة — ``retryable`` يقول هل يُعاد تلقائيًا أم لا.

    ``outcome_uncertain``: الطلب ربما وصل الجهة ونُفِّذ ولم يصل ردها
    الموثوق (مهلة/5xx/رد مشوّه). إعادة الإرسال التلقائية حينها قد تكرر
    المستند، فلا تُجدول إلا بتدخل يدوي. ``detail`` تفصيل داخلي للّوج
    فقط، لا يدخل رسالة تظهر للمستخدم.
    """

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        status_code: int | None = None,
        outcome_uncertain: bool = False,
        detail: str = "",
    ):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.outcome_uncertain = outcome_uncertain
        self.detail = detail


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
                raw = _read_limited(response)
                return HttpResponse(
                    status_code=response.status,
                    body=_maybe_json(raw),
                    text=raw,
                    headers=dict(response.headers.items()),
                )
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = _read_limited(exc)
            except TransportError:
                raw = ""
            # 4xx خطأ في الطلب نفسه (بيانات/توقيع/اعتماد) — لا يُعاد.
            retryable = exc.code >= 500 or exc.code in (408, 429)
            # 5xx أو مهلة الخادم: قد يكون المستند نُفِّذ قبل الخطأ.
            uncertain = exc.code >= 500 or exc.code == 408
            # جسم الخطأ الخام قد يحمل تفاصيل داخلية/أسرار: سجل داخلي فقط،
            # ورسالة المستخدم تكتفي بالرمز.
            logger.warning("رد خطأ من خدمة الربط %s: %s", exc.code, raw[:2000])
            raise TransportError(
                f"رد غير متوقع من الجهة (رمز {exc.code}).",
                retryable=retryable,
                status_code=exc.code,
                outcome_uncertain=uncertain,
                detail=raw[:2000],
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            # انقطاع بعد الإرسال (مهلة/قطع اتصال) = نتيجة غير مؤكدة؛
            # فشل الاتصال قبل الإرسال (DNS/رفض اتصال) = لم يصل شيء.
            uncertain = isinstance(reason, (TimeoutError, socket.timeout, ConnectionResetError, BrokenPipeError))
            logger.warning("تعذّر الوصول إلى خدمة الربط: %s", exc)
            raise TransportError(
                "تعذّر الوصول إلى خدمة الربط — تحقق من الشبكة ثم أعد المحاولة.",
                retryable=True,
                outcome_uncertain=uncertain,
                detail=str(exc),
            ) from exc


def default_transport() -> Transport:
    """النقل المستخدم افتراضيًا — الاختبارات تستبدله بنقل وهمي بلا شبكة."""
    return UrllibTransport()


def _read_limited(stream) -> str:
    """قراءة جسم الرد بحد أقصى — لا استهلاك بلا نهاية لرد ضخم."""
    data = stream.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise TransportError(
            "رد الجهة أكبر من الحد المسموح — لم يُقرأ.",
            retryable=False,
            outcome_uncertain=True,
        )
    return data.decode("utf-8", errors="replace")


def _maybe_json(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {"data": parsed}


def validate_base_url(url: str) -> str:
    """عنوان خدمة الربط المُدخل يدويًا: https فقط، ومضيف عام لا داخلي.

    الأسرار (client_secret، الشهادة، التوكن) تُرسل إلى هذا العنوان، فلا
    يُقبل اتصال غير مشفّر ولا عنوان يشير إلى شبكة داخلية.
    """
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise ValueError("عنوان خدمة الربط يجب أن يبدأ بـ https — لا تُرسل الأسرار على اتصال غير مشفّر.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("عنوان خدمة الربط بلا مضيف صالح.")
    if parsed.username or parsed.password:
        raise ValueError("عنوان خدمة الربط لا يحمل اسم مستخدم أو كلمة مرور.")
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("عنوان خدمة الربط يشير إلى الجهاز المحلي — غير مسموح.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private or address.is_loopback or address.is_link_local or address.is_reserved
    ):
        raise ValueError("عنوان خدمة الربط يشير إلى شبكة داخلية — غير مسموح.")
    return url.rstrip("/")


def _base_url(settings_obj, sandbox: str, production: str) -> str:
    """عنوان الخدمة: المُدخل يدويًا أولًا، وإلا عنوان البيئة الرسمي."""
    configured = (getattr(settings_obj, "api_base_url", "") or "").strip()
    if configured:
        try:
            return validate_base_url(configured)
        except ValueError as exc:
            # عنوان غير صالح إعداد لا يُصلحه تكرار المحاولة.
            raise TransportError(str(exc), retryable=False) from exc
    from .models import IntegrationSettings

    if settings_obj.environment == IntegrationSettings.Environment.PRODUCTION:
        return production
    return sandbox


# ---------------------------------------------------------------------------
# مصر — ETA
# ---------------------------------------------------------------------------


# صلاحية التوكن كما توثّقها ETA: ``expires_in`` بالثواني وقيمته المعلنة
# 3600 (ساعة واحدة). تُستعمل فقط إن غاب ``expires_in`` من الرد.
# https://sdk.invoicing.eta.gov.eg/api/01-login-as-taxpayer-system/ — Outputs
ETA_DEFAULT_TOKEN_TTL = 3600
# هامش التجديد: نطلب توكنًا جديدًا قبل انتهاء الحالي بهذه المدة، لأن
# التوثيق يوجب الحصول على توكن جديد **قبل** انتهاء الصالح، والطلب نفسه
# يستغرق وقتًا. دقيقتان أقل بكثير من ساعة، فالتجديد يقع قرب الانتهاء فقط.
ETA_TOKEN_REFRESH_MARGIN = 120


class EtaClient:
    """عميل مصلحة الضرائب المصرية: OAuth2 (client_credentials) ثم إرسال مستند."""

    def __init__(self, settings_obj, transport: Transport | None = None):
        self.settings = settings_obj
        self.transport = transport or default_transport()

    @property
    def base_url(self) -> str:
        return _base_url(self.settings, ETA_SANDBOX_URL, ETA_PRODUCTION_URL)

    @property
    def identity_base_url(self) -> str:
        """مضيف خدمة الهوية التي تصدر التوكن.

        عنوان يدوي في الإعدادات (بروكسي/محاكي) يخدم الاثنين: لا معنى لتوجيه
        التوكن إلى مضيف غير ذلك المحاكي. وبلا عنوان يدوي: مضيف خدمة الهوية
        الرسمي حسب البيئة، لا مضيف الـAPI.
        """
        if (getattr(self.settings, "api_base_url", "") or "").strip():
            return self.base_url
        from .models import IntegrationSettings

        if self.settings.environment == IntegrationSettings.Environment.PRODUCTION:
            return ETA_IDENTITY_PRODUCTION_URL
        return ETA_IDENTITY_SANDBOX_URL

    def get_token(self) -> str:
        """توكن الوصول — يُعاد استخدام المحفوظ حتى قرب انتهائه ثم يُجدَّد.

        توثيق ETA يوجب تخزين التوكن لمدته وطلب توكن جديد قبل انتهائه، ويعدّ
        طلب توكن مع كل نداء نمطًا خاطئًا صريحًا:
        https://sdk.invoicing.eta.gov.eg/integrationpractices/ — Common
        Integration Anti-patterns، البند 1.
        """
        cached = self._cached_token()
        if cached:
            return cached
        token, expires_in = self._fetch_token()
        self._store_token(token, expires_in)
        return token

    def invalidate_token(self) -> None:
        """إسقاط التوكن المحفوظ — بعد 401 أو تغيير بيانات الاعتماد."""
        if not self.settings.eta_access_token and self.settings.eta_token_expires_at is None:
            return
        self.settings.eta_access_token = ""
        self.settings.eta_token_expires_at = None
        self.settings.save(update_fields=["eta_access_token", "eta_token_expires_at", "updated_at"])

    def _cached_token(self) -> str:
        token = str(getattr(self.settings, "eta_access_token", "") or "").strip()
        expires_at = getattr(self.settings, "eta_token_expires_at", None)
        # إعدادات بلا الحقلين (كائن وهمي في اختبار، أو صف قديم) تعني: لا توكن محفوظ.
        if not token or not isinstance(expires_at, datetime):
            return ""
        if expires_at - timedelta(seconds=ETA_TOKEN_REFRESH_MARGIN) <= timezone.now():
            return ""
        return token

    def _fetch_token(self) -> tuple[str, int]:
        """طلب توكن جديد؛ يعيد التوكن ومدته بالثواني كما أعلنتها الجهة."""
        response = self.transport.post_form(
            f"{self.identity_base_url}/connect/token",
            {
                "grant_type": "client_credentials",
                "client_id": self.settings.client_id,
                "client_secret": self.settings.client_secret,
            },
        )
        body = response.body if isinstance(response.body, dict) else {}
        token = body.get("access_token")
        if not token:
            raise TransportError("لم تُرجع ETA توكن وصول — راجع معرّف العميل والسر.", retryable=False)
        try:
            ttl = int(body.get("expires_in"))
        except (TypeError, ValueError):
            ttl = ETA_DEFAULT_TOKEN_TTL
        if ttl <= 0:
            ttl = ETA_DEFAULT_TOKEN_TTL
        return str(token), ttl

    def _store_token(self, token: str, ttl: int) -> None:
        self.settings.eta_access_token = token
        self.settings.eta_token_expires_at = timezone.now() + timedelta(seconds=ttl)
        self.settings.save(update_fields=["eta_access_token", "eta_token_expires_at", "updated_at"])

    def _post_documents(self, payload: dict, token: str) -> HttpResponse:
        return self.transport.post_json(
            f"{self.base_url}/api/v1.0/documentsubmissions",
            payload,
            headers={"Authorization": f"Bearer {token}"},
        )

    def submit_document(self, document: dict, seal: dict | None = None) -> dict:
        """إرسال مستند واحد؛ يعيد ملخصًا موحدًا للحالة والمرجع."""
        payload = {"documents": [document]}
        if seal:
            payload["signatures"] = {document.get("internalID", ""): seal}
        response = self._post_documents(payload, self.get_token())
        if response.status_code == 401:
            # 401 يعني توكنًا منتهيًا أو مُبطَلًا (التوثيق: بعض النداءات تبدأ
            # بردّ غير مصرّح حين ينتهي التوكن). نجدد مرة واحدة فقط: التوكن
            # المحفوظ أُسقط، والتوكن الجديد يخدم بقية الطلبات.
            self.invalidate_token()
            response = self._post_documents(payload, self.get_token())
        if response.status_code == 401:
            raise TransportError(
                "رفضت ETA التوكن بعد تجديده — راجع بيانات الاعتماد أو صلاحية النظام.",
                retryable=False,
                status_code=401,
            )
        body = response.body if isinstance(response.body, dict) else {}
        accepted = _as_list(body.get("acceptedDocuments"))
        rejected = _as_list(body.get("rejectedDocuments"))
        if accepted:
            first = accepted[0]
            if not isinstance(first, dict):
                raise TransportError(
                    "رد ETA بشكل غير متوقع — لا يمكن تحديد النتيجة.",
                    retryable=True,
                    outcome_uncertain=True,
                )
            return {
                "status": "accepted",
                "reference": str(first.get("uuid") or first.get("longId") or ""),
                "submission_id": str(body.get("submissionId") or ""),
                # القبول هنا يعني «قُبض للفحص»، لا «صالح ضريبيًا»: الحالة
                # النهائية تُقرأ من Get Submission بعد المعالجة.
                "authority_status": str(first.get("status") or "submitted").lower(),
                "raw": body,
            }
        if rejected:
            raise SubmissionRejected(_rejection_message(rejected[0], "رفضت ETA المستند."))
        raise TransportError(
            "رد ETA بلا مستندات مقبولة أو مرفوضة — لا يمكن تحديد النتيجة.",
            retryable=True,
            outcome_uncertain=True,
        )

    # -----------------------------------------------------------------
    # متابعة الحالة بعد الإرسال
    # -----------------------------------------------------------------

    def _authorized_get(self, path: str) -> HttpResponse:
        """GET بتوكن ETA، مع تجديد واحد عند 401 كما في الإرسال."""
        url = f"{self.base_url}{path}"
        response = self.transport.request("GET", url, headers={"Authorization": f"Bearer {self.get_token()}"})
        if response.status_code == 401:
            self.invalidate_token()
            response = self.transport.request("GET", url, headers={"Authorization": f"Bearer {self.get_token()}"})
        if response.status_code == 401:
            raise TransportError(
                "رفضت ETA التوكن بعد تجديده — راجع بيانات الاعتماد أو صلاحية النظام.",
                retryable=False,
                status_code=401,
            )
        return response

    def get_submission(self, submission_id: str, *, page_no: int = 1, page_size: int = 20) -> dict:
        """حالة إرسال كامل — GET /api/v1.0/documentsubmissions/{uuid}.

        هذه هي الواجهة الرسمية لمتابعة الإرسال بعد قبضه: التوثيق يسمّي
        البحث بالحالة عبر واجهات المستندات المفردة نمطًا خاطئًا صريحًا.
        https://sdk.invoicing.eta.gov.eg/einvoicingapi/09-get-submission/
        https://sdk.invoicing.eta.gov.eg/integrationpractices/ — Polling
        Approach وCommon Integration Anti-patterns، البند 1.
        """
        identifier = urllib.parse.quote(str(submission_id or "").strip(), safe="")
        if not identifier:
            raise ValueError("لا يوجد معرّف إرسال (submissionId) لمتابعته.")
        path = f"/api/v1.0/documentsubmissions/{identifier}?pageNo={int(page_no)}&pageSize={int(page_size)}"
        response = self._authorized_get(path)
        body = response.body if isinstance(response.body, dict) else {}
        if not body:
            raise TransportError(
                "رد ETA بلا جسم عند قراءة حالة الإرسال — أعد المحاولة.",
                retryable=True,
            )
        return body

    def get_document_details(self, document_uuid: str) -> dict:
        """تفاصيل مستند مع نتيجة الفحص — GET /api/v1.0/documents/{uuid}/details.

        تُستدعى بعد انتهاء معالجة الإرسال فقط (حالة نهائية)، لأن التوثيق
        يمنع استخدامها أثناء الإرسال لمتابعة الحالة.
        https://sdk.invoicing.eta.gov.eg/einvoicingapi/11-get-document-details/
        """
        identifier = urllib.parse.quote(str(document_uuid or "").strip(), safe="")
        if not identifier:
            raise ValueError("لا يوجد معرّف مستند لقراءة تفاصيله.")
        response = self._authorized_get(f"/api/v1.0/documents/{identifier}/details")
        body = response.body if isinstance(response.body, dict) else {}
        if not body:
            raise TransportError("رد ETA بلا جسم عند قراءة تفاصيل المستند — أعد المحاولة.", retryable=True)
        return body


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
        body = response.body if isinstance(response.body, dict) else {}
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
        body = response.body if isinstance(response.body, dict) else {}
        results = body.get("validationResults")
        if not isinstance(results, dict):
            results = {}
        status = str(body.get("clearanceStatus") or body.get("reportingStatus") or "").upper()
        if status in ("CLEARED", "REPORTED"):
            return {
                "status": "accepted",
                "reference": str(body.get("requestID") or invoice_uuid),
                "warnings": _message_rows(results.get("warningMessages")),
                # CLEARED/REPORTED حالة نهائية في رد الإخلاء/الإبلاغ نفسه؛
                # لا واجهة استعلام لاحقة عند ZATCA.
                "authority_status": status,
                "raw": body,
            }
        errors = _as_list(results.get("errorMessages"))
        if errors or status in ("NOT_CLEARED", "NOT_REPORTED"):
            message = "; ".join(_rejection_message(item, "") for item in errors) or "رفضت ZATCA المستند."
            raise SubmissionRejected(message)
        raise TransportError(
            "رد ZATCA بلا حالة إخلاء/إبلاغ معروفة.",
            retryable=True,
            outcome_uncertain=True,
        )

    def compliance_check(
        self,
        signed_xml: str,
        *,
        invoice_hash: str,
        invoice_uuid: str,
        csid: str | None = None,
        secret: str | None = None,
    ) -> dict:
        """فحص امتثال عيّنة — POST /compliance/invoices بشهادة الامتثال.

        خطوة إلزامية قبل شهادة الإنتاج: كل عيّنة يجب أن تعود PASS. التحذير
        لا يوقف الانتقال لكنه يكشف ضعفًا سيتكرر في الإنتاج، والخطأ يوقفه.
        https://sandbox.zatca.gov.sa/IntegrationSandbox/preInvoice-api
        (Compliance Invoice — POST /compliance/invoices)
        """
        headers = {
            **self._csid_headers(csid, secret),
            "Content-Type": "application/json",
            "Accept-Language": "ar",
        }
        payload = {
            "invoiceHash": invoice_hash,
            "uuid": str(invoice_uuid),
            "invoice": base64.b64encode(signed_xml.encode("utf-8")).decode("ascii"),
        }
        response = self.transport.post_json(f"{self.base_url}/compliance/invoices", payload, headers=headers)
        body = response.body if isinstance(response.body, dict) else {}
        results = body.get("validationResults")
        if not isinstance(results, dict):
            results = {}
        status = str(results.get("status") or "").upper()
        errors = _message_rows(results.get("errorMessages"))
        warnings = _message_rows(results.get("warningMessages"))
        return {
            "passed": status == "PASS" and not errors,
            "status": status,
            "errors": errors,
            "warnings": warnings,
            "raw": body,
        }


def _as_list(value) -> list:
    """قائمة من رد الجهة — أي شكل آخر يعني قائمة فارغة، لا AttributeError."""
    return value if isinstance(value, list) else []


def _rejection_message(item, fallback: str) -> str:
    """رسالة رفض من عنصر قد يكون كائنًا أو نصًا أو شيئًا آخر."""
    if isinstance(item, dict):
        error = item.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str) and error.strip():
            return error.strip()
        if item.get("message"):
            return str(item["message"])
        return fallback
    if isinstance(item, str) and item.strip():
        return item.strip()
    return fallback


def _message_rows(value) -> list[dict]:
    """رسائل الجهة كصفوف {code, message, category} — بلا أي حقل غريب.

    ZATCA تعيد الرسائل كائنات أحيانًا وكائنًا مفردًا أحيانًا؛ الشكل
    الموحّد هنا هو ما يُخزَّن ويُعرض، فلا تتسرّب حقول غير متوقعة للواجهة.
    """
    rows = []
    for item in _as_list(value):
        if isinstance(item, dict):
            rows.append(
                {
                    "code": str(item.get("code") or ""),
                    "message": str(item.get("message") or ""),
                    "category": str(item.get("category") or ""),
                }
            )
        elif isinstance(item, str) and item.strip():
            rows.append({"code": "", "message": item.strip(), "category": ""})
    return rows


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
