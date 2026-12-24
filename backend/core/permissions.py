"""مساعِدات النطاق حسب الشركة — كل بيانات شركة معزولة عن غيرها.

والنطاق حسب الفرع: الفرع النشط للطلب يأتي من ترويسة X-Branch أو
من ?branch=، وإلا من فرع المستخدم. قيمة all (كل الفروع) لمدير
الشركة أو حامل صلاحية branch:all (core:branch_all) فقط؛ غيره يبقى
على فرعه. قيمة غير صالحة أو فرع من شركة أخرى = 400 صريح.
"""

from django.db.models import Q

from .models import Company


def company_from_request(request):
    """الشركة النشطة للطلب: ?company= للمشرف العام، وإلا شركة المستخدم.

    تُستدعى أحيانًا من مسلسل سياقه WSGIRequest خام (لا DRF Request)، فتُقرأ
    البارامترات من query_params أو GET، والحمولة من data أو POST.
    """
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return None
    params = getattr(request, "query_params", None)
    if params is None:
        params = getattr(request, "GET", {})
    payload = getattr(request, "data", None)
    if payload is None:
        payload = getattr(request, "POST", {})
    company_id = params.get("company") or (payload.get("company") if hasattr(payload, "get") else None)
    if user.is_superuser and company_id:
        try:
            return Company.objects.get(pk=company_id)
        except Company.DoesNotExist:
            return None
    return user.company


def can_view_all_branches(user, company):
    """صلاحية «كل الفروع» تُحسب من أدوار المستخدم المسندة، لا من حقل User.role.

    حقل الدور على المستخدم قيمة مخزّنة؛ لو بُني القرار عليها لصار أي
    مسار يعدّل الحقل (أو يضبطه عند الإنشاء) تجاوزًا لكل فحص صلاحيات.
    هنا تُقرأ الصلاحية core:branch_all من صلاحيات الأدوار المسندة للمستخدم
    داخل شركته فقط — بنفس حدود الشركة التي يفرضها get_user_permissions
    (الدور والمستخدم والفرع من الشركة نفسها). مستخدم بلا إسناد دور في
    الشركة لا يملك «كل الفروع» ولو كان حقل role على حسابه «admin».
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if company is None:
        return False
    from django.db.models import Q

    from permissions.models import RolePermission, UserRole

    role_ids = list(
        UserRole.objects.filter(user=user, company=company, role__company=company)
        .filter(Q(branch__isnull=True) | Q(branch__company=company))
        .values_list("role_id", flat=True)
    )
    if not role_ids:
        return False
    perms = {
        rp.permission.code
        for rp in RolePermission.objects.filter(role_id__in=role_ids).select_related("permission__module")
    }
    return "branch:all" in perms or "core:branch_all" in perms


def branch_from_request(request, explicit_only=False):
    """الفرع النشط للطلب — None تعني كل فروع الشركة.

    explicit_only: للتقارير — بلا اختيار صريح (X-Branch/?branch=)
    النطاق هو الشركة كلها شاملًا القيود بلا فرع، لا فرع المستخدم
    الافتراضي؛ وإلا اختفت القيود بلا فرع من تقرير لم يُطلب له فرع.
    اختيار all صراحةً مقيد بمدير الشركة/صلاحية branch:all، وغيره
    يبقى على فرعه. قيمة غير صالحة ترفع ValidationError (400).
    مستخدم غير مدير بلا فرع (branch=None) لا نطاق له أصلًا:
    يُرفض بـ403 صريح بدل أن تعني None له «كل الفروع» فيقرأ
    بيانات فروع الشركة كلها (فواتير/مخزون/تقارير).
    """
    from rest_framework.exceptions import PermissionDenied, ValidationError

    user = request.user
    if not user or not user.is_authenticated:
        return None
    raw = request.headers.get("X-Branch") or request.query_params.get("branch")
    if raw is not None:
        raw = str(raw).strip()
        company = company_from_request(request)
        # "company" مرادف "all": شاشة القيد الافتتاحي تنادي ?branch=company
        # لتعرض قيد الشركة بلا فرع، وكانت تُرفض بـ400 قبل أن تصل للعرض.
        if raw.lower() in ("", "all", "0", "company"):
            if can_view_all_branches(user, company):
                return None
            own = getattr(user, "branch", None)
            if own is not None:
                return own
            # بلا فرع وبلا صلاحية كل الفروع: لا يُمنح الفرع الرئيسي
            # صامتًا ولا كل الفروع — يُرفض حتى يُربط حسابه بفرع.
            raise PermissionDenied("حسابك غير مرتبط بفرع؛ اطلب من المدير ربطه بفرع.")
        try:
            branch_id = int(raw)
        except (TypeError, ValueError):
            raise ValidationError({"branch": "قيمة الفرع غير صالحة."}) from None
        if company is None:
            raise ValidationError({"branch": "قيمة الفرع غير صالحة."})
        branch = company.branches.filter(pk=branch_id).first()
        if branch is None:
            raise ValidationError({"branch": "الفرع غير موجود في شركتك."})
        # فرع آخر برقمه: لمدير الشركة/صلاحية branch:all فقط — غيره
        # فرعه هو وحده، فلا يتجاوز عزل الفروع بمعرفة رقم فرع آخر.
        if branch.pk != getattr(user, "branch_id", None) and not can_view_all_branches(user, company):
            raise PermissionDenied("ليس لديك صلاحية عرض بيانات فرع آخر.")
        return branch
    own = getattr(user, "branch", None)
    if own is None and not can_view_all_branches(user, company_from_request(request)):
        raise PermissionDenied("حسابك غير مرتبط بفرع؛ اطلب من المدير ربطه بفرع.")
    # explicit_only لم يعد يوسّع النطاق: بلا اختيار صريح النطاق فرع المستخدم
    # نفسه (مثل report_branch_from_request). كان يُرجع None أي «كل الفروع»
    # لمستخدم محدود بفرع — خطر كامن في أي تقرير يمرر explicit_only.
    return own


def report_branch_from_request(request):
    """نطاق فرع تقارير الأرصدة والحركة: الاختيار الصريح، وإلا فرع المستخدم.

    بلا اختيار صريح (X-Branch/?branch=) النطاق هو فرع المستخدم نفسه —
    لا كل فروع الشركة؛ فمستخدم محدود بفرع لا يقرأ أرقام فرع آخر من
    تقرير لم يطلب له فرعًا. «كل الفروع» تبقى لمدير الشركة أو حامل
    branch:all (ومنهم من لا فرع له)، ومن لا فرع له ولا الصلاحية يُرفض
    403 صريحًا بدل أن تعني None له كل الفروع.

    اختيار صريح صالح يُمرَّر كما هو (بما فيه all لمَن يملك الصلاحية،
    وفرع آخر يُرفض لغير المالك).

    ملاحظة مقصودة (ليست عيبًا): القيود بلا فرع (قيد الإقفال والقيود
    اليدوية على مستوى الشركة) لا تظهر في تقرير فرع، فمجموع ميزان فرع
    قد لا يطابق ميزان الشركة. ميزان الفرع يبقى متوازنًا (مدين = دائن)
    لأن كل قيد متوازن في نفسه، و«كل الفروع» تبقى متاحة لمن يملكها.
    """
    from rest_framework.exceptions import PermissionDenied

    user = request.user
    if not user or not user.is_authenticated:
        return None
    if request.headers.get("X-Branch") is not None or request.query_params.get("branch") is not None:
        return branch_from_request(request)
    if can_view_all_branches(user, company_from_request(request)):
        return None
    own = getattr(user, "branch", None)
    if own is not None:
        return own
    raise PermissionDenied("حسابك غير مرتبط بفرع؛ اطلب من المدير ربطه بفرع.")


def treasury_branch_mismatch(account, active_branch):
    """هل حساب الخزينة تابع لفرع آخر خارج نطاق المستخدم؟

    active_branch=None تعني كل الفروع (مدير/branch:all) فلا تعارض.
    الحساب بلا فرع (قديم) يبقى داخل النطاق كظهوره في قوائم كل
    الفروع، تمامًا كمسار حركات الخزينة نفسه.

    دالة صرفة (بلا DRF) ليستعملها الطرفان: طبقة الواجهات عبر
    assert_treasury_in_branch، والخدمات عبر ValidationError عربية
    قبل أي ترحيل — فلا يعتمد منع الفرع على مسار واحد دون غيره.
    """
    return (
        account is not None
        and active_branch is not None
        and account.branch_id is not None
        and account.branch_id != active_branch.pk
    )


def assert_document_branch(document, branch, *, label="المستند"):
    """مستند فرع آخر خارج نطاق الطلب — ValueError في مسار الخدمات.

    branch=None تعني كل الفروع (مدير/branch:all) فيمر. والمستند بلا
    فرع (صف قديم أُنشئ قبل الميزة) لا يُرفض، كاتفاق نطاق الفروع في
    بقية الشاشات: الصفوف بلا فرع تظهر في كل الفروع.

    الفحص هنا لا في العرض وحده: كل إجراء على مستند قائم (ترحيل،
    اعتماد، عكس) يمر بالخدمة، فمستند فرع آخر لا يُحرَّك ولو وصل
    المستدعي إليه بمعرّفه من مسار لا يمر بمرشح الفرع.
    """
    if branch is None:
        return
    document_branch_id = getattr(document, "branch_id", None)
    if document_branch_id is not None and document_branch_id != branch.pk:
        raise ValueError(f"{label} تابع لفرع آخر خارج نطاقك.")


def assert_treasury_in_branch(account, active_branch):
    """حساب خزينة فرع آخر خارج نطاق مستخدم محدود بفرع — يُرفض 400.

    active_branch=None تعني كل الفروع (مدير/branch:all) فيمر.
    الحساب بلا فرع (قديم) يبقى متاحًا كظهوره في قوائم كل الفروع،
    تمامًا كمسار حركات الخزينة نفسه.
    """
    from rest_framework.exceptions import ValidationError

    if treasury_branch_mismatch(account, active_branch):
        raise ValidationError({"detail": "حساب الخزينة تابع لفرع آخر خارج نطاقك."})


def branch_read_scope(request):
    """فرع نطاق القراءة لقائمة/تقرير: None تعني كل الفروع.

    صاحب «كل الفروع» يرى الشركة كلها كما كانت القائمة قبل العزل،
    وتضييق الترويسة (X-Branch/?branch=) يعمل له كالمعتاد؛ ومستخدم
    محدود بفرع يرى فرعه وحده. الفرق عن branch_from_request أن غياب
    الترويسة لصاحب branch:all هنا «كل الفروع» لا فرعه المسجَّل —
    حتى لا يتغيّر عمل من يعمل على كل الفروع اليوم.
    """
    user = getattr(request, "user", None)
    company = company_from_request(request)
    if can_view_all_branches(user, company):
        if request.headers.get("X-Branch") is None and request.query_params.get("branch") is None:
            return None
    return branch_from_request(request)


def scope_branch_read(request, qs, branch_field="branch"):
    """تضييق قائمة قراءة على نطاق الفرع (انظر branch_read_scope)."""
    branch = branch_read_scope(request)
    if branch is None:
        return qs
    return qs.filter(**{branch_field: branch})


def write_branch_from_request(request):
    """نطاق فرع الكتابة: فرع المستخدم لمن لا يملك «كل الفروع»، وNone لغيره.

    ترويسة الفرع تضيّق ما يُرى لا ما يُفعل: صاحب branch:all يكتب في
    أي فرع كما كان، ومستخدم محدود بفرع يُقيَّد بفرعه حتى لو لم يرسل
    ترويسة. ومن لا فرع له ولا الصلاحية يُرفض 403 صريحًا بدل أن تعني
    None له كل الفروع.
    """
    from rest_framework.exceptions import PermissionDenied

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return None
    if can_view_all_branches(user, company_from_request(request)):
        return None
    own = getattr(user, "branch", None)
    if own is None:
        raise PermissionDenied("حسابك غير مرتبط بفرع؛ اطلب من المدير ربطه بفرع.")
    return own


def company_owner_id(company):
    """معرّف حساب مالك الشركة: الحقل الصريح، وإلا أقدم حساب بدور مدير (توريث).

    التوريث للتثبيتات التي أُنشئت قبل وجود الحقل: حساب الإعداد الأولي هو أقدم
    حساب بدور ADMIN في الشركة، فالحارس لا يقفل التفعيل على المالك القائم.
    """
    if company is None:
        return None
    if getattr(company, "owner_id", None):
        return company.owner_id
    from .models import User

    return (
        User.objects.filter(company=company, role=User.Role.ADMIN).order_by("id").values_list("id", flat=True).first()
    )


def assert_owner(user, company=None, *, action="هذا الإجراء"):
    """إجراء مالك الشركة أو المشرف العام وحده: تفعيل/إيقاف الموديولات والأنشطة.

    هذا قرار ترخيص لا قرار تشغيل: مدير الشركة — ولو ملك كل الصلاحيات وكل
    الفروع — لا يفعّل نشاطًا ولا يوقف موديولًا. الخادم هو الحكم، والواجهة
    تخفي الأزرار توضيحًا فقط.
    """
    from rest_framework.exceptions import PermissionDenied

    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("تسجيل الدخول مطلوب.")
    if getattr(user, "is_superuser", False):
        return
    if company is not None and company_owner_id(company) == user.pk:
        return
    raise PermissionDenied(f"{action} من صلاحية مالك البرنامج وحده — كلّم المالك لتفعيل أو إيقاف الموديولات والأنشطة.")


def assert_company_wide_admin(user, company, *, action="هذا الإجراء"):
    """إجراء يخص الشركة كلها: فرع، سنة مالية، إعدادات محاسبية، موديولات.

    الفروع والسنوات المالية والإعدادات المحاسبية وتفعيل الموديولات والأنشطة
    تُغيّر عمل كل الفروع، فلا تكفيها صلاحية core:create/edit/delete أو
    accounting:edit/post وحدها — تُشترط صلاحية كل الفروع (core:branch_all)
    أو كون المستخدم مدير الشركة/المشرف العام، وهي نفس علامة النطاق التي
    يستخدمها branch_from_request.
    """
    from rest_framework.exceptions import PermissionDenied

    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("تسجيل الدخول مطلوب.")
    if can_view_all_branches(user, company):
        return
    raise PermissionDenied(f"{action} يخص الشركة كلها — يحتاج صلاحية كل الفروع (branch:all) أو حساب مدير الشركة.")


def branch_scope_q(branch, field="branch"):
    """شرط نطاق الفرع الواحد: صفوف الفرع + الصفوف القديمة بلا فرع.

    قاعدة المشروع للصف الذي أُنشئ قبل ميزة الفروع (فرعه NULL): يبقى
    ظاهرًا في كل الفروع حتى تُنسَب له فرع، ولا يُنسب صامتًا إلى فرع ولا
    يُخفى من فرع (نفس ما تقرره apply_branch_filter أدناه، و
    assert_document_branch، وtreasury_branch_mismatch). تُجمع القاعدة هنا
    في مكان واحد حتى لا تنحرف عنها قائمة جديدة تكتب تصفيتها بنفسها.

    الاستثناء الوحيد المقصود في المشروع هو المرفقات (attachments): المرفق
    الذي تعذّر تحديد مستنده لا يُعرض لمستخدم محدود بفرع، لأن نسبته لأي
    فرع ستكون تخمينًا على ملف — انظر attachments/migrations/0002.

    field: مسار حقل الفرع على النموذج (مثل "asset__branch").
    """
    return Q(**{field: branch}) | Q(**{f"{field}__isnull": True})


class BranchScopedMixin:
    """ViewSet تُصفّى قوائمه بالفرع النشط (إن وُجد).

    branch_field: حقل الفرع على النموذج (افتراضيًا "branch"؛
    لحركات الخزينة "treasury_account__branch"). الصفوف بلا فرع
    (قديمة أُنشئت قبل الميزة) تظهر في كل الفروع حتى تُنسَب لفرع.
    """

    branch_field = "branch"

    # L-013: بعض الشاشات لا يصح فيها ظهور الصفوف بلا فرع في كل فرع.
    # القاعدة العامة (branch_scope_q) أن الصف القديم بلا فرع يبقى ظاهرًا في
    # كل الفروع، وهي مقصودة للمستندات. أما بيانات فرد (ملف موظف وراتبه)
    # فليست مستندًا: الصف بلا فرع فيها لا يملكه مستخدم داخل فرع، بل صاحب
    # نطاق الشركة (branch:all). الشاشات التي تضع هذا العلم False تُظهر
    # صفوف الفرع النشط وحدها. (Employee.branch إلزامي اليوم، فالعلم حزام
    # أمان لا إصلاح حالة قائمة.)
    branch_scope_include_null = True

    def get_active_branch(self):
        return branch_from_request(self.request)

    # L-013: مستخدم بلا فرع ولا صلاحية «كل الفروع» كان نطاقه يُفرَّغ
    # بصمت (`qs.none()`)، فيرى «مفيش بيانات» ويظن أن الشركة فاضية أو أن
    # حسابه اتقفل. الصفوف بلا فرع تظهر في كل الفروع تبقى قاعدة مقصودة
    # (branch_scope_q)؛ اللي بيتغيّر هو الصمت: رفض صريح يقول السبب
    # واللي يفتحه. الاستثناء المقصود الوحيد لموظف HR بلا فرع يمرّ من
    # مساره الخاص في hr/views.py، لا من هنا.
    # نفس صياغة الحارس المركزي في branch_from_request حتى لا يرى المستخدم
    # رسالتين مختلفتين للحالة نفسها.
    branchless_refusal_message = "حسابك غير مرتبط بفرع؛ اطلب من المدير ربطه بفرع."

    def apply_branch_filter(self, qs):
        branch = self.get_active_branch()
        if branch is None:
            # None = كل الفروع لمدير/branch:all فقط.
            user = getattr(self.request, "user", None)
            if can_view_all_branches(user, company_from_request(self.request)):
                return qs
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(self.branchless_refusal_message)
        if not self.branch_scope_include_null:
            return qs.filter(**{self.branch_field: branch})
        return qs.filter(branch_scope_q(branch, self.branch_field))

    def perform_create(self, serializer):
        """الإنشاء: فرع المستخدم المحدود يُملأ ولا يُقبل فرع آخر.

        مسار إنشاء لا يمر بـfill_branch كان يسمح لمستخدم محدود بفرع بإرسال
        طلب بلا فرع، فيُنشأ السجل بلا فرع — والسجل بلا فرع يظهر في كل
        الفروع. صاحب كل الفروع يبقى حرًا في إنشاء سجل على مستوى الشركة.
        """
        if "branch" in getattr(serializer, "fields", {}):
            user = getattr(self.request, "user", None)
            company = self.get_company() if hasattr(self, "get_company") else None
            if not can_view_all_branches(user, company):
                fill_branch(serializer, self)
        super().perform_create(serializer)

    def get_branch_for_create(self):
        """فرع الإنشاء الافتراضي: النشط، وإلا فرع المستخدم، وإلا None."""
        branch = self.get_active_branch()
        if branch is not None:
            return branch
        return getattr(self.request.user, "branch", None)


def fill_branch(serializer, viewset):
    """عند الإنشاء: ملء فرع المستخدم إن لم يُرسل، ورفض فرع آخر
    لمستخدم محدود بفرع — صاحب branch:all ينشئ في أي فرع."""
    from rest_framework.exceptions import PermissionDenied, ValidationError

    user = getattr(viewset.request, "user", None)
    company = viewset.get_company() if hasattr(viewset, "get_company") else None
    branch = viewset.get_active_branch()
    sent = serializer.validated_data.get("branch")
    if sent is not None and company is not None and sent.company_id != company.pk:
        # فرع شركة أخرى لا يدخل شركة الطلب أبدًا — ولو كان المستخدم
        # صاحب كل الفروع: «كل الفروع» تعني فروع شركته لا فروع غيرها.
        raise ValidationError({"branch": "الفرع لا ينتمي إلى هذه الشركة."})
    if sent is None:
        if branch is None:
            raise ValidationError({"branch": "اختر الفرع."})
        serializer.validated_data["branch"] = branch
    elif branch is not None and sent.pk != branch.pk and not can_view_all_branches(user, company):
        raise PermissionDenied("لا يمكن الإنشاء في فرع آخر.")


def default_branch_for_create(serializer, attrs):
    """فرع المستند داخل نطاق المستخدم — عند الإنشاء والتعديل معًا.

    الإنشاء: يُملأ الفرع من الفرع النشط إن لم يُرسل، وإن تعذّر فخطأ
    واضح (لا فرع صامت أبدًا). التعديل لا يملأ فرعًا (لا يمس الفرع
    إن لم يُرسل) لكنه يرفض نقل المستند إلى فرع آخر لغير صاحب كل
    الفروع — وإلا صار تعديل مستند منفذًا بين الفروع: يُنشأ في فرع
    المستخدم ثم يُنقل إلى فرع آخر، أو يُنقل مستند فرع آخر إلى فرعه.
    """
    from rest_framework import serializers as drf_serializers
    from rest_framework.exceptions import PermissionDenied

    request = serializer.context.get("request")
    branch = branch_from_request(request) if request is not None else None
    sent = attrs.get("branch")
    if sent is not None:
        company = (
            getattr(serializer.instance, "company", None)
            if serializer.instance is not None
            else (branch.company if branch is not None else None)
        )
        if company is not None and sent.company_id != company.pk:
            # مستند الشركة لا يُنشأ ولا يُنقل إلى فرع شركة أخرى، حتى
            # لصاحب كل الفروع: الفرع من شركة أخرى يخلط الدفاتر.
            raise PermissionDenied("الفرع لا ينتمي إلى هذه الشركة.")
        if (
            branch is not None
            and sent.pk != branch.pk
            and not can_view_all_branches(getattr(request, "user", None), branch.company)
        ):
            raise PermissionDenied("لا يمكن إنشاء مستند في فرع آخر ولا نقله إلى فرع آخر.")
        return attrs
    if serializer.instance is not None:
        return attrs
    if branch is None:
        raise drf_serializers.ValidationError({"branch": "اختر الفرع."})
    attrs["branch"] = branch
    return attrs


class CompanyWideWriteMixin:
    """كتابة في كيان على مستوى الشركة كلها: تُشترط صلاحية كل الفروع.

    الموازنات وقوائم الأسعار ومراكز التكلفة (وكذلك أكواد الضرائب ونسب
    الخصم في تطبيق tax) بلا حقل فرع: السطر الواحد يعمل به كل فرع،
    فتعديله من فرع واحد يغيّر عمل بقية الفروع. لذلك لا تكفيها صلاحية
    الموديول (budgets:manage مثلًا) وحدها — تُشترط نفس علامة النطاق
    المستخدمة في الفروع والسنوات المالية والإعدادات المحاسبية وتفعيل
    الموديولات (كل الفروع/مدير الشركة). القراءة تبقى كما هي: المحاسب
    الفرعي يحتاج أن يرى الموازنة وقوائم الأسعار.

    الحارس في perform_* يغطي الإنشاء والتعديل والحذف القياسية، وأي
    إجراء مخصص (شبكة موازنة، تعيين الافتراضية، بند قائمة) يستدعي
    assert_company_wide_write بنفسه.
    """

    settings_action = "تعديل إعدادات الشركة"

    def assert_company_wide_write(self, action=None):
        company = self.get_company() if hasattr(self, "get_company") else None
        assert_company_wide_admin(self.request.user, company, action=action or self.settings_action)

    def perform_create(self, serializer):
        self.assert_company_wide_write("إنشاء سجل يخص الشركة كلها")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self.assert_company_wide_write("تعديل سجل يخص الشركة كلها")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self.assert_company_wide_write("حذف سجل يخص الشركة كلها")
        super().perform_destroy(instance)


class CompanyScopedMixin:
    """ViewSet يقتصر على شركة المستخدم (أو ?company= للمشرف)."""

    company_field = "company"

    def get_company(self):
        return company_from_request(self.request)

    def get_queryset(self):
        qs = super().get_queryset()
        company = self.get_company()
        if company is None:
            return qs.none()
        return qs.filter(**{self.company_field: company})

    def perform_create(self, serializer):
        company = self.get_company()
        if company is not None and "company" in serializer.fields:
            serializer.save(company=company)
        else:
            serializer.save()
