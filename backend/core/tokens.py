"""رموز DRF: عمر محدود، وإصدار مركزي واحد.

الرمز القياسي في DRF لا ينتهي أبدًا: من سرق رمزًا مرة بقي داخلا إلى الأبد
حتى يغيّر صاحبه كلمة المرور. هنا عمر الرمز AUTH_TOKEN_TTL_DAYS (افتراضيًا
30 يومًا) يُفرض في طبقة المصادقة (core.authentication)، ويُستبدل الرمز
المنتهي عند أول دخول جديد بدل أن يُعاد للعميل كما هو.

القرار الموثّق (مراجعة أمان SEC-05): لا استثناء للرموز القديمة ولا
«تجديد صامت» عند الاستخدام (التمديد الانزلاقي يبقي الرمز المسروق صالحًا ما
دام السارق يستخدمه). الرمز الأقدم من المدة يُرفض 401 عند أول استخدام بعده،
ويُستبدل صفه برمز جديد عند أول دخول ناجح — لا يُحذف داخل طبقة المصادقة
لأن DRF يعلّم معاملة الطلب بالتراجع عند أي استثناء مصادقة.
"""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.authtoken.models import Token


def token_ttl():
    """مدة صلاحية الرمز؛ None تعني بلا انتهاء (AUTH_TOKEN_TTL_DAYS = 0)."""
    days = getattr(settings, "AUTH_TOKEN_TTL_DAYS", 30)
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 30
    return timedelta(days=days) if days > 0 else None


def is_expired(token):
    ttl = token_ttl()
    created = getattr(token, "created", None)
    if ttl is None or created is None:
        return False
    return created <= timezone.now() - ttl


def issue_token(user):
    """رمز صالح للمستخدم: القائم ما لم ينتهِ عمره، وإلا رمز جديد.

    الدخول بعد انتهاء العمر يجب أن يعطي رمزًا جديدًا — لولا ذلك لأعاد
    الدخول الرمز المنتهي نفسه ورفضته المصادقة في كل طلب.
    """
    token = Token.objects.filter(user=user).first()
    if token is not None and is_expired(token):
        token.delete()
        token = None
    if token is None:
        token, _ = Token.objects.get_or_create(user=user)
    return token


def revoke_user_credentials(user) -> int:
    """إلغاء نهائي لكل اعتماد قائم للمستخدم — عند إيقاف حسابه.

    لماذا الحذف لا الفحص: DRF يفحص is_active في كل طلب، فرمز المستخدم
    الموقوف يُرفض أثناء الإيقاف فقط؛ ولحظة إعادة التفعيل يعود الرمز نفسه
    صالحًا — أي أن الإيقاف المؤقت لم يكن يُلغي شيئًا. هنا يُحذف الرمز
    نفسه، فلا يوجد ما يُحيا بعد إعادة التفعيل، ويُصدر الدخول التالي
    رمزًا جديدًا.

    ويُحذف معه ما يفتح الحساب أيضًا: روابط إعادة تعيين كلمة المرور
    المعلّقة، وطلب تغيير البريد المعلّق، وجلسات المتصفح المخزّنة.
    """
    from rest_framework.authtoken.models import Token

    from .models import PasswordResetToken
    from .session_auth import revoke_user_sessions

    tokens = Token.objects.filter(user=user).delete()[0]
    PasswordResetToken.objects.filter(user=user, used_at__isnull=True).delete()
    if getattr(user, "pending_email_token_hash", ""):
        user.pending_email = ""
        user.pending_email_token_hash = ""
        user.pending_email_requested_at = None
        user.save(update_fields=["pending_email", "pending_email_token_hash", "pending_email_requested_at"])
    revoke_user_sessions(user)
    return tokens
