"""مصادقة الويب بجلسة كوكي HttpOnly + CSRF، بدل رمز في localStorage.

الرمز المخزَّن في localStorage يقرأه أي سكربت يعمل على الصفحة، فثغرة XSS
واحدة تعطي مهاجمًا رمزًا صالحًا 30 يومًا. هنا المتصفح يحمل كوكي جلسة
HttpOnly (JavaScript لا يقرأه) ويرسل مع كل طلب غير آمن ترويسة
X-CSRFToken، فلا يصلح الكوكي وحده في طلب من موقع آخر.

القرارات المقصودة:
* TokenAuthentication لم تُمس: نقاط البيع والسكربتات والتكاملات تعمل كما
  هي. هذه إضافة للواجهة، لا استبدال.
* الجلسة للواجهة فقط: العميل يعلن نفسه بترويسة X-ERP-Client: web، فلا
  يُرسل إليه رمز أبدًا. أي عميل آخر (سكربت/POS/تكامل) يستلم رمزًا كما
  كان، ولو كان مفتاح الجلسة مفعّلًا.
* مفتاح التراجع WEB_SESSION_AUTH=false يعيد سلوك الرمز حرفيًا بلا أي
  تعديل كود: لا جلسة تُنشأ، والدخول يرد رمزًا للواجهة أيضًا.
* الجلسات الأخرى تُبطل عند تغيير كلمة المرور تلقائيًا: Django يخزّن في
  الجلسة بصمة مشتقة من كلمة المرور ويقارنها في كل طلب، فتغييرها يقطع كل
  جلسة أخرى. جلسة الجهاز الذي غيّر كلمة المرور تُبقى بـ
  update_session_auth_hash — وهو مقابل إبطال الرمز القديم في المسار
  القديم.
"""

from django.conf import settings
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.contrib.auth import update_session_auth_hash
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .serializers import UserSerializer
from .tokens import issue_token

WEB_CLIENT_HEADER = "X-ERP-Client"
WEB_CLIENT_VALUE = "web"

MODE_SESSION = "session"
MODE_TOKEN = "token"


def session_auth_enabled():
    """هل مصادقة الجلسة مفعّلة؟ (مفتاح التراجع WEB_SESSION_AUTH)."""
    return bool(getattr(settings, "WEB_SESSION_AUTH", True))


def is_web_client(request):
    """هل الطلب من واجهة الويب؟ الترويسة يرسلها العميل، وهي ليست سلطة:
    أسوأ ما تفعله أن تمنع إرسال رمز إلى صفحة."""
    return request.headers.get(WEB_CLIENT_HEADER, "").strip().lower() == WEB_CLIENT_VALUE


def auth_mode_for(request):
    """الوضع الذي يُعامل به هذا الطلب: جلسة للواجهة حين المفتاح مفعّل، وإلا رمز."""
    if session_auth_enabled() and is_web_client(request):
        return MODE_SESSION
    return MODE_TOKEN


def has_session(request):
    """هل الطلب يحمل كوكي جلسة قائمة؟ (عميل الرمز وحده لا يملك جلسة)."""
    return bool(request.session.session_key)


def start_session(request, user):
    """يفتح جلسة للطلب الحالي. Django يدوّر مفتاح الجلسة وكوكي CSRF هنا."""
    django_login(request, user)


def end_session(request):
    """يُنهي جلسة الكوكي إن وُجدت (لا يمسّ عملاء الرمز)."""
    if has_session(request):
        django_logout(request)


def keep_current_session(request, user):
    """يبقي جلسة الجهاز الذي غيّر كلمة المرور، وتُقطع بقية جلساته تلقائيًا."""
    if has_session(request):
        update_session_auth_hash(request, user)


def revoke_user_sessions(user) -> int:
    """يحذف كل جلسات المستخدم المخزّنة في قاعدة البيانات.

    جلسة الويب لا تحمل رمزًا، فيرفضها Django أثناء الإيقاف (is_active=False)
    ثم تعود صالحة لحظة إعادة التفعيل. حذف الجلسة نفسها يقطعها نهائيًا.
    مع محرك جلسات غير قاعدة البيانات (كاش/ملفات) لا يمكن تعداد الجلسات،
    فلا شيء يُحذف هنا — والرمز يُلغى في كل الأحوال.
    """
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    if "sessions.backends.db" not in str(settings.SESSION_ENGINE):
        return 0
    deleted = 0
    for session in Session.objects.filter(expire_date__gte=timezone.now()).iterator():
        if str(session.get_decoded().get("_auth_user_id") or "") == str(user.pk):
            session.delete()
            deleted += 1
    return deleted


def revoke_sessions_for_users(user_ids) -> int:
    """يحذف جلسات مجموعة مستخدمين (تصفير شركة) — نفس قاعدة revoke_user_sessions."""
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    if "sessions.backends.db" not in str(settings.SESSION_ENGINE):
        return 0
    wanted = {str(pk) for pk in user_ids}
    if not wanted:
        return 0
    deleted = 0
    for session in Session.objects.filter(expire_date__gte=timezone.now()).iterator():
        if str(session.get_decoded().get("_auth_user_id") or "") in wanted:
            session.delete()
            deleted += 1
    return deleted


def _revoke_exchanged_token(request) -> bool:
    """الرمز الذي بدّل نفسه بجلسة يُحذف — لا يبقى صالحًا بعد التبادل.

    بلا هذا الحذف كانت الجلسة تُفتح والرمز يبقى صالحًا إلى الأبد: نسخة
    مسروقة من localStorage تظل طريق دخول دائمًا حتى بعد «الترحيل» للجلسة.
    """
    from rest_framework.authtoken.models import Token

    token = getattr(request, "auth", None)
    if isinstance(token, Token):
        token.delete()
        return True
    return False


def auth_payload(request, user):
    """جسم رد موحّد لمسارات الدخول/تغيير كلمة المرور/الإعداد.

    في وضع الجلسة: بيانات المستخدم بلا رمز إطلاقًا.
    في وضع الرمز: رمز كما كان تمامًا.
    """
    web = is_web_client(request)
    if session_auth_enabled() and web and has_session(request):
        return {"user": UserSerializer(user).data, "auth_mode": MODE_SESSION}
    # أي عميل آخر يستلم {"token", "user"} بنفس الشكل السابق حرفيًا — لا
    # يتغير عقد الـ API عند من لا يطلب الجلسة.
    payload = {"token": issue_token(user).key, "user": UserSerializer(user).data}
    if web:
        # الواجهة تعرف من هذا الحقل أي وضع تتبعه (خصوصًا مع مفتاح التراجع).
        payload["auth_mode"] = MODE_TOKEN
    return payload


@ensure_csrf_cookie
def csrf_cookie(request):
    """يمنح الواجهة كوكي CSRF قبل أول طلب غير آمن (الدخول).

    الكوكي نفسه ليس سرًا؛ السر في أن المتصفح لا يسمح لموقع آخر بقراءته
    ولا بإرسال ترويسة X-CSRFToken تحمل قيمته.
    """
    return JsonResponse({"detail": "ok"})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def exchange_session(request):
    """يبدّل رمزًا قائمًا بجلسة كوكي — ترحيل المستخدمين الحاليين بلا خروج.

    الواجهة تنادي هذا المسار مرة واحدة عند أول تحميل وهي تحمل رمزًا في
    localStorage: يُفتح لها كوكي جلسة، ثم تتحقق الواجهة أن الكوكي يعمل
    قبل أن تمسح الرمز من المتصفح.
    """
    if not session_auth_enabled():
        return Response({"user": UserSerializer(request.user).data, "auth_mode": MODE_TOKEN})
    start_session(request, request.user)
    # بعد فتح الجلسة: الرمز الذي جاء به الطلب يُبطل (لا يبقى طريق دخول ثانٍ).
    _revoke_exchanged_token(request)
    return Response({"user": UserSerializer(request.user).data, "auth_mode": MODE_SESSION})
