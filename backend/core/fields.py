"""حقل مشفَّر عند التخزين — للبيانات الحساسة (الرقم القومي / الحساب البنكي).

الاختيار: Fernet من مكتبة `cryptography` (تشفير متماثل موثَّق، AES-128-CBC
مع HMAC) — لا `django.core.signing.Signer`، فالتوقيع يضمن السلامة فقط
ولا يخفي القيمة، والقيمة تظهر كما هي في قاعدة البيانات.

المفتاح: من متغير البيئة FIELD_ENCRYPTION_KEY (مفتاح Fernet بصيغة
base64 — يُولَّد بـ `Fernet.generate_key()`). وإن لم يُضبط، يُشتق
مفتاح من SECRET_KEY عبر PBKDF2-HMAC-SHA256 كبديل للتطوير فقط —
في الإنتاج اضبط المتغير صراحةً (انظر README).

التخزين: القيمة المشفرة تُخزَّن كنص ببادئة "enc:v1:" في نفس العمود.
القيم القديمة غير المشفرة (بلا بادئة) تُقرأ كما هي وتُشفَّر عند أول
حفظ تالٍ — فلا حاجة لهجرة بيانات، والبيانات القديمة لا تنكسر.
"""

import base64
import hashlib
import hmac
import logging

from django.conf import settings
from django.db import models

logger = logging.getLogger(__name__)

_PREFIX = "enc:v1:"
# بادئة القيمة المشفّرة كما تُخزَّن — للأوامر التي تقرأ القيم الخام.
ENCRYPTED_PREFIX = _PREFIX


def _fernet():
    """كائن Fernet من المفتاح المضبوط أو المشتق من SECRET_KEY."""
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    raw = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "").strip()
    if raw:
        return Fernet(raw.encode())
    # بديل التطوير فقط: اشتقاق حتمي من SECRET_KEY.
    logger.warning(
        "FIELD_ENCRYPTION_KEY غير مضبوط — يُستخدم مفتاح مشتق من SECRET_KEY (للتطوير فقط؛ اضبط المتغير في الإنتاج)."
    )
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"erp-v3-field-encryption",
        iterations=200_000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(settings.SECRET_KEY.encode()))
    return Fernet(key)


def encrypt_value(plaintext: str) -> str:
    """تشفير نص (فارغ يبقى فارغًا)."""
    if not plaintext:
        return ""
    return _PREFIX + _fernet().encrypt(plaintext.encode()).decode()


class FieldDecryptionError(ValueError):
    """قيمة مشفّرة تعذّر فكّها: المفتاح خطأ أو القيمة تالفة.

    لا تُعاد القيمة المشفّرة نفسها: عرض «enc:v1:…» في الشاشة كان يخفي
    العطل، والبحث بالرقم القومي كان يفشل بلا سبب واضح.
    """


def _previous_fernet_keys():
    """مفاتيح سابقة للقراءة فقط أثناء تدوير المفتاح (FIELD_ENCRYPTION_KEY_PREVIOUS).

    القيمة مفصولة بفاصلة، وكل مفتاح Fernet صالح. المفاتيح السابقة تُستخدم
    للفك وحده — كل كتابة جديدة بالمفتاح الحالي، فينتهي التدوير تدريجيًا
    بلا تعطّل قراءة لأي صف لم يُدوَّر بعد.
    """
    from cryptography.fernet import Fernet

    raw = (getattr(settings, "FIELD_ENCRYPTION_KEY_PREVIOUS", "") or "").strip()
    keys = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            keys.append(Fernet(part.encode()))
        except Exception:
            logger.warning("مفتاح سابق غير صالح في FIELD_ENCRYPTION_KEY_PREVIOUS — تم تجاهله")
    return keys


def _fernet_candidates():
    """مفاتيح الفك بالترتيب: الحالي ثم السابقة (للتدوير)."""
    return [_fernet(), *_previous_fernet_keys()]


def decrypt_value(stored: str) -> str:
    """فك تشفير قيمة مخزنة؛ غير المشفرة تُرجع كما هي.

    المفتاح الخطأ أو القيمة التالفة ترفع FieldDecryptionError برسالة
    تسمّي السبب والمفتاح المطلوب — الفشل الصامت السابق كان يعيد النص
    المشفر نفسه فيظهر «enc:v1:…» للمستخدم ويضلّل البحث.
    """
    if not stored:
        return ""
    if not stored.startswith(_PREFIX):
        return stored  # قيمة قديمة قبل التشفير.
    payload = stored[len(_PREFIX) :].encode()
    for fernet in _fernet_candidates():
        try:
            return fernet.decrypt(payload).decode()
        except Exception:
            continue
    logger.error("تعذّر فك تشفير قيمة مخزنة — المفتاح خطأ أو القيمة تالفة")
    raise FieldDecryptionError(
        "تعذّر فك تشفير قيمة مشفّرة: مفتاح FIELD_ENCRYPTION_KEY لا يطابق المفتاح الذي شُفّرت به "
        "أو القيمة تالفة. اضبط المفتاح الصحيح (FIELD_ENCRYPTION_KEY أو ملف field_encryption.key) "
        "ثم أعد المحاولة، ولا تحفظ القيمة قبل ذلك حتى لا تفقد الأصل."
    )


def _blind_key() -> bytes:
    """مفتاح بصمة البحث: مشتق من مفتاح التشفير (أو SECRET_KEY بديلًا)."""
    raw = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "").strip()
    if raw:
        material = raw.encode()
    else:
        material = settings.SECRET_KEY.encode()
    return hashlib.sha256(b"erp-v3-blind-index:" + material).digest()


def blind_index(value: str) -> str:
    """بصمة حتمية (HMAC-SHA256) لبحث المساواة على قيمة مشفّرة.

    التشفير هنا غير حتمي (Fernet)، فلا يمكن مقارنة العمود المشفّر ولا
    البحث فيه. البصمة تُحسب من القيمة الصريحة ولا تُفك: مطابقة تامة فقط،
    ولا كشف للقيمة (HMAC بمفتاح سري).
    """
    text = (value or "").strip()
    if not text:
        return ""
    return hmac.new(_blind_key(), text.encode(), hashlib.sha256).hexdigest()


class EncryptedCharField(models.TextField):
    """حقل نصي يُشفَّر عند الكتابة في قاعدة البيانات ويُفك عند القراءة.

    مبني على TextField (لأن النص المشفر أطول من الأصل) مع max_length
    للتحقق في النماذج فقط.
    """

    def __init__(self, *args, max_length=None, **kwargs):
        self.max_length = max_length
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.max_length is not None:
            kwargs["max_length"] = self.max_length
        return name, path, args, kwargs

    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        return decrypt_value(value)

    def to_python(self, value):
        value = super().to_python(value)
        if value is None:
            return value
        return decrypt_value(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if not value:
            return value
        if isinstance(value, str) and value.startswith(_PREFIX):
            return value
        return encrypt_value(value)

    def formfield(self, **kwargs):
        kwargs.setdefault("max_length", self.max_length)
        return super().formfield(**kwargs)
