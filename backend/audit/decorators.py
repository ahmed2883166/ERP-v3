"""مصمِّم مركزي لتسجيل أحداث التدقيق على دوال الخدمات.

الغلاف يُوضع داخل المعاملة، فيُكتب الحدث في نفس معاملة العملية ويسقط
معها إن فشلت — بلا حدث يتيم ولا عملية تنجح بلا أثر:

    @transaction.atomic
    @audited(
        action="approve",
        resource_type="progress_billing",
        document=ProgressBilling,
        source="billing_id",
        fields=BILLING_AUDIT_FIELDS,
    )
    def approve_billing(billing_id, *, company, actor=None): ...

ماذا يُسجَّل تلقائيًا:
- الفاعل: من أول وسيط موجود من (actor / user / created_by).
- الشركة: وسيط company، وإلا company المستند.
- المستند: object_id وبيان المستند (label_field أو دالة label).
- التغيّر: changes (قديم ← جديد) لكل حقل تغيّر فعلًا، وstatus_from /
  status_to عند تغيّر الحالة — وهو المطلوب في أحداث الاعتماد والعكس
  والتحصيل.
- القيم: أي تفاصيل إضافية تُحسب في دالة details(before, after, result).

`log_document="result"` يجعل الحدث على المستند الذي تُرجعه الدالة
(تحصيل/إفراج محجوز أُنشئ داخل دالة تخص مستخلصًا) بينما تُراقَب حالة
المستند نفسه قبل وبعد.
"""

import functools
from core.numbering import display_number
import inspect

from .registry import register_audited
from .services import audit_changes, audit_values, log_action

# وسائط تحمل الفاعل في خدمات المشروع.
USER_PARAMS = ("actor", "user", "created_by")


def _arguments(func, args, kwargs):
    try:
        return dict(inspect.signature(func).bind_partial(*args, **kwargs).arguments)
    except TypeError:
        return dict(kwargs)


def _first_present(arguments, names):
    for name in names:
        if name in arguments:
            return arguments[name]
    return None


def _as_instance(document, value):
    """قراءة حديثة للمستند من معرّف أو كائن — None يعني غير محفوظ بعد."""
    if value is None or document is None:
        return None
    if isinstance(value, document):
        value = value.pk
    if value is None:
        return None
    return document.objects.filter(pk=value).first()


def _refreshed(document, instance):
    """قراءة حديثة داخل المعاملة — الكائن الممرَّر قد يكون قديمًا أو نسخة أخرى."""
    if instance is None or instance.pk is None:
        return instance
    fresh = document.objects.filter(pk=instance.pk).first()
    return fresh if fresh is not None else instance


def _label_for(label, label_field, target, before, after, result):
    if callable(label):
        return label(before, after, result)
    if label_field and target is not None:
        value = getattr(target, label_field, "") or ""
        if not value and label_field in ("number", "document_number"):
            # مستند مسودة بلا رقم: «مسودة #<المعرّف>».
            return display_number(target, field=label_field)
        return value
    return ""


def audited(
    *,
    action,
    resource_type,
    document=None,
    fields=(),
    source=None,
    log_document="document",
    result_fields=(),
    label=None,
    label_field="",
    details=None,
):
    """تسجيل حدث تدقيق تلقائي حول دالة خدمة.

    action: قيمة من AuditLog.Action (create / update / approve / submit /
            reverse / post / cancel ...) — لا قيم جديدة.
    document: موديل المستند المراقَب (حالته قبل/بعد).
    source: اسم الوسيط الذي يحمل المستند أو معرّفه (None لدوال الإنشاء
            التي تُرجع المستند نفسه).
    log_document: "document" للحدث على المستند المراقَب، أو "result"
            للحدث على المستند الذي تُرجعه الدالة.
    result_fields: حقول لقطة المستند الناتج عند log_document="result".
    """
    if log_document not in ("document", "result"):
        raise ValueError("log_document يقبل document أو result فقط.")

    def resolved_action(before, after, result):
        """الفعل الثابت، أو المحسوب من نتيجة القرار (اعتماد/رفض)."""
        return action(before, after, result) if callable(action) else action

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            arguments = _arguments(func, args, kwargs)
            user = _first_present(arguments, USER_PARAMS)
            company = arguments.get("company")
            watched = _as_instance(document, arguments.get(source)) if source is not None else None
            before = audit_values(watched, fields) if watched is not None else None

            result = func(*args, **kwargs)

            after = None
            if watched is not None:
                after = audit_values(_refreshed(document, watched), fields)

            if log_document == "result":
                target = result
                # لقطة المستند الناتج: حقوله الخاصة، وإلا حقول المستند المراقَب
                # (إنشاء مستند من نفس النوع بلا مصدر).
                target_fields = result_fields or fields
            else:
                target = _refreshed(document, watched) if watched is not None else result
                target_fields = fields

            payload = {}
            if before is not None and after is not None:
                changes = audit_changes(before, after)
                if changes:
                    payload["changes"] = changes
                if "status" in fields and before.get("status") != after.get("status"):
                    payload["status_from"] = before.get("status")
                    payload["status_to"] = after.get("status")
            if target_fields:
                payload["snapshot"] = audit_values(target, target_fields)
            if callable(details):
                payload.update(details(before, after, result) or {})

            if company is None:
                company = getattr(target, "company", None)
            if company is None and watched is not None:
                company = getattr(watched, "company", None)

            # فرع المستند المُدوَّن (أو المستند المراقَب) قبل فرع الفاعل:
            # audit.services.document_branch يقرأ الحقل المباشر أو المسار
            # المعلن على الموديل (project__branch) — فحدث مستند مشروع لا
            # يسقط على فرع الفاعل.
            branch_document = target if target is not None else watched

            log_action(
                user=user,
                company=company,
                action=resolved_action(before, after, result),
                resource_type=resource_type,
                object_id=getattr(target, "pk", None),
                label=_label_for(label, label_field, target, before, after, result),
                details=payload,
                document=branch_document,
            )
            return result

        register_audited(wrapper, resource_type=resource_type, action="dynamic" if callable(action) else action)
        return wrapper

    return decorator
