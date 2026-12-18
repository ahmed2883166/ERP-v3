"""نطاق المرفق = نطاق المستند المرفق عليه.

المرفق نموذج واحد لكل المستندات (content type + معرّف)، فلا يحمل في نفسه
حقل فرع لكل نوع مستند. هذه الخريطة تربط كل مستند مسموح بمسار حقل الشركة
ومسار حقل الفرع وموديول الصلاحية الذي يحكمه، فيرث المرفق نطاق مستنده:

- الشركة: من المستند لا من المرفق وحده.
- الفرع: مستند فرع لا يُقرأ ولا يُكتب من فرع آخر.
- الصلاحية: مرفق عقد موظف يحتاج صلاحية الموارد البشرية، لا صلاحية
  المرفقات وحدها.

أي مستند يُضاف إلى ALLOWED_MODELS بلا صف هنا يُرفض في الفحص (لا نطاق
افتراضي أوسع)، فالنسيان يُغلق الباب لا يفتحه.
"""

from dataclasses import dataclass

from django.apps import apps


@dataclass(frozen=True)
class DocumentScope:
    """أين تعيش الشركة والفرع على المستند، وأي موديول يحكمه."""

    company_field: str
    branch_field: str | None
    module: str


DOCUMENT_SCOPES = {
    "retail.salesinvoice": DocumentScope("company", "branch", "retail"),
    "retail.salesorder": DocumentScope("company", "branch", "retail"),
    "purchasing.purchaseinvoice": DocumentScope("company", "branch", "purchasing"),
    "purchasing.purchaseorder": DocumentScope("company", "branch", "purchasing"),
    "cheques.cheque": DocumentScope("company", "branch", "cheques"),
    "hr.employee": DocumentScope("company", "branch", "hr"),
    "assets.asset": DocumentScope("company", "branch", "assets"),
    "services.servicecontract": DocumentScope("company", "branch", "services"),
    "services.serviceorder": DocumentScope("company", "branch", "services"),
    "logistics.waybill": DocumentScope("company", "branch", "logistics"),
    "logistics.ownerclaim": DocumentScope("company", "branch", "logistics"),
    # إضافة البوليصة ليس عليها حقل شركة ولا فرع — نطاقها نطاق بوليصتها.
    "logistics.waybillextracharge": DocumentScope("waybill__company", "waybill__branch", "logistics"),
    "logistics.tripexpense": DocumentScope("company", "branch", "logistics"),
}

# إرفاق ملف بالمستند تغيير عليه: يكفي أي صلاحية كتابة على موديوله.
WRITE_ACTIONS = ("create", "edit", "post", "approve")

# مستندات مرفقاتها تحمل أجرًا: عقد العمل PDF فيه الراتب، والخطاب البنكي
# فيه الحساب. صلاحية عرض الموارد البشرية وحدها لا تكفي — تُشترط مشاهدة
# المرتبات (hr:view_payroll) قراءةً ورفعًا، وإلا سُرّب من المرفقات ما
# يُحجب في الحقول (بند 18/12 LM-003).
PAYROLL_GATED_DOCUMENTS = frozenset({"hr.employee"})


def document_requires_payroll(app_label: str, model_name: str) -> bool:
    return f"{app_label}.{model_name}" in PAYROLL_GATED_DOCUMENTS


def scope_for(app_label: str, model_name: str) -> DocumentScope | None:
    return DOCUMENT_SCOPES.get(f"{app_label}.{model_name}")


def _walk(document, path: str | None):
    """قراءة حقل عبر مسار علاقة ("waybill__branch" → document.waybill.branch)."""
    if not path:
        return None
    current = document
    parts = path.split("__")
    for part in parts[:-1]:
        current = getattr(current, part, None)
        if current is None:
            return None
    return getattr(current, parts[-1], None)


def document_company(document, scope: DocumentScope):
    return _walk(document, scope.company_field)


def document_branch(document, scope: DocumentScope):
    return _walk(document, scope.branch_field)


def find_document(scope: DocumentScope, app_label: str, model_name: str, object_id: int, company):
    """المستند المطلوب إن كان في هذه الشركة، وإلا None (404 لا تسريب وجود)."""
    model_class = apps.get_model(app_label, model_name)
    return model_class.objects.filter(pk=object_id, **{scope.company_field: company}).first()
