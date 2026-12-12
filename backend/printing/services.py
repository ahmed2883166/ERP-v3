"""خدمات قوالب الطباعة: القوالب المتاحة + القالب الفعّال لكل مستند."""

from django.db import transaction

from .models import DEFAULT_TEMPLATE, DOC_TYPES, TEMPLATES, PrintTemplateSetting


def available_templates():
    """قائمة القوالب المتاحة للواجهة: مفتاح + اسم + وصف."""
    return [{"key": key, "name_ar": name, "description_ar": desc} for key, (name, desc) in TEMPLATES.items()]


def doc_type_labels():
    return [{"key": key, "name_ar": label} for key, label in DOC_TYPES]


def template_for(company, doc_type: str) -> str:
    """القالب المحفوظ للشركة ونوع المستند، أو الافتراضي."""
    if company is None:
        return DEFAULT_TEMPLATE
    row = PrintTemplateSetting.objects.filter(company=company, doc_type=doc_type).first()
    if row is None or row.template not in TEMPLATES:
        return DEFAULT_TEMPLATE
    return row.template


def set_template(company, doc_type: str, template: str) -> PrintTemplateSetting:
    """حفظ قالب نوع مستند للشركة (يرفض قالبًا غير معروف ونوعًا غير معروف)."""
    if doc_type not in dict(DOC_TYPES):
        raise ValueError(f"نوع مستند غير معروف: {doc_type}.")
    if template not in TEMPLATES:
        raise ValueError(f"قالب غير معروف: {template}.")
    setting, _ = PrintTemplateSetting.objects.update_or_create(
        company=company, doc_type=doc_type, defaults={"template": template}
    )
    return setting


@transaction.atomic
def set_all_templates(company, settings_in):
    """حفظ عدة إعدادات دفعة واحدة — الكل أو لا شيء.

    أي نوع مستند أو قالب غير معروف يرفع ValueError فيتراجع
    الحفظ كله، فلا تبقى إعدادات نصف محفوظة.
    """
    if not isinstance(settings_in, dict):
        raise ValueError("إعدادات القوالب يجب أن تكون كائنًا {نوع المستند: القالب}.")
    for doc_type, template in settings_in.items():
        # مفتاح/قيمة غير نصية كانت ترفع TypeError (500) قبل أي تحقق.
        if not isinstance(doc_type, str) or not isinstance(template, str):
            raise ValueError("نوع المستند والقالب يجب أن يكونا نصًا.")
    return {doc_type: set_template(company, doc_type, template).template for doc_type, template in settings_in.items()}


def all_settings(company):
    """كل إعدادات الشركة: {نوع المستند: القالب} (الافتراضي للنوع بلا إعداد)."""
    saved = {row.doc_type: row.template for row in PrintTemplateSetting.objects.filter(company=company)}
    return {key: saved.get(key, DEFAULT_TEMPLATE) for key, _label in DOC_TYPES}
