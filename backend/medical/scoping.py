"""نطاق ظهور ملف المريض حسب الفرع.

ملف المريض واحد للشركة كلها: التاريخ الطبي (حساسية، أمراض مزمنة،
روشتات سابقة) لا يتفرق بين الفروع. الظهور لفرع إذن علاقة خدمة لا
ملكية: الملف أُنشئ في الفرع، أو له زيارة فيه، أو موعد مع طبيب منه.
والصفوف القديمة بلا فرع فتح تبقى ظاهرة كما كانت.
"""

from django.db.models import Q

from core.permissions import branch_from_request, can_view_all_branches, company_from_request


def patient_visible_in_branch_q(branch, prefix=""):
    """شرط ظهور ملف المريض لفرع واحد.

    prefix: لحقول العلاقة، مثل "patient__" عند تضييق بنود تخص مريضًا.
    """
    field = f"{prefix}created_in_branch"
    return (
        Q(**{field: branch})
        | Q(**{f"{field}__isnull": True})
        | Q(**{f"{prefix}visits__branch": branch})
        | Q(**{f"{prefix}appointments__doctor__branch": branch})
    )


def scope_patients(qs, request, prefix=""):
    """تضييق استعلام ملفات المرضى (أو سجلات تخصهم) على ما يظهر لفرع الطلب.

    None من branch_from_request تعني «كل الفروع» لمدير الشركة/branch:all
    فقط؛ غيره (بلا فرع) نطاقه فارغ دفاعيًا كما في BranchScopedMixin.
    """
    branch = branch_from_request(request)
    if branch is None:
        if can_view_all_branches(getattr(request, "user", None), company_from_request(request)):
            return qs
        return qs.none()
    return qs.filter(patient_visible_in_branch_q(branch, prefix)).distinct()
