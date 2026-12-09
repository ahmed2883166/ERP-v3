"""سياسة كلمة المرور الواحدة: كل مسار يعيّن كلمة مرور يمر من هنا.

قبل ذلك كان كل مسار (إنشاء مستخدم، تغيير كلمة المرور، إعادة تعيينها من
المدير، الاستعادة بالبريد، والإعداد الأول) يفحص الطول وحده (6 أحرف)، فلا
تعمل مدققات Django المضبوطة في AUTH_PASSWORD_VALIDATORS أبدًا.

هنا يُحفظ الحد الأدنى القديم (6 أحرف) كما هو، وتُضاف فوقه مدققات Django
(التشابه مع بيانات الحساب، الطول، الكلمات الشائعة، الأرقام فقط) — فالشرط
مجموع الاثنين: لا كلمة أقصر من 6، ولا كلمة تمر من غير المدققات.

الكلمات الموجودة لا تُفحص أبدًا: التحقق يقع لحظة تعيين كلمة جديدة فقط،
فلا يُقفل حساب قائم بكلمة مرور قديمة.
"""

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

MIN_PASSWORD_LENGTH = 6


def password_errors(password, user=None):
    """رسائل رفض كلمة المرور (قائمة فارغة = مقبولة).

    user: صاحب الكلمة عند تعديلها (لفحص التشابه مع اسمه وبريده)؛
    اتركه None عند إنشاء حساب جديد قبل بناء كائن المستخدم.
    """
    errors = []
    value = password or ""
    if len(value) < MIN_PASSWORD_LENGTH:
        errors.append(f"كلمة المرور {MIN_PASSWORD_LENGTH} أحرف فأكثر.")
    try:
        validate_password(value, user=user)
    except ValidationError as exc:
        for message in exc.messages:
            if message not in errors:
                errors.append(message)
    return errors


def password_refusal(password, user=None):
    """رسالة رفض واحدة جاهزة للرد (نص فارغ = مقبولة)."""
    errors = password_errors(password, user=user)
    return " ".join(errors)
