"""حراسة حذف المستندات — «أي حاجة دخلت خزينة أو شيك لا يمكن أن تُحذف».

قاعدة أحمد (٢٨/١٢): المستند اللي حرّك خزينة/بنك أو عليه شيك مرتبط ما يتحذفش
حتى لو حالته مسودة — الحل عكس أو إلغاء بقيد عكسي، لا محو المستند.

الفحص هنا مركزي وقابل لإعادة الاستخدام في أي `perform_destroy`:
- قيد المستند نفسه إذا كان أحد سطوره على حساب خزينة/بنك (نقدية أو بنك).
- أي صف حركة خزينة أو شيك مرتبط بالمستند بمفتاح أجنبي مباشر.

ملاحظة مقصودة: الربط عبر `JournalEntry.source_type/source_id` غير مشمول —
أنواع المصادر نصوص يكتبها كل خدمة، فالتخمين فيها يعطي نتائج خاطئة. المستند
الذي يملك قيده (`journal_entry`) مغطّى بالفحص الأول، وهو مسار كل مستندات
الحركة النقدية.
"""

from rest_framework.exceptions import ValidationError

#: الجداول التي تمثّل نقدًا دخل أو خرج: حركة خزينة أو شيك.
MONEY_MODELS = {"treasury.treasurytransaction", "cheques.cheque"}


def _treasury_account_ids(company_id):
    from treasury.models import TreasuryAccount

    return list(TreasuryAccount.objects.filter(company_id=company_id).values_list("account_id", flat=True))


def treasury_or_cheque_reasons(instance) -> list[str]:
    """أسباب منع الحذف: قائمة فارغة = المستند لم يمسّ نقدًا ولا شيكًا."""
    reasons: list[str] = []
    entry = getattr(instance, "journal_entry", None)
    if entry is not None:
        account_ids = _treasury_account_ids(entry.company_id)
        if account_ids and entry.lines.filter(account_id__in=account_ids).exists():
            reasons.append("قيده حرّك خزينة/بنك")
    for rel in instance._meta.related_objects:
        if rel.related_model._meta.label_lower in MONEY_MODELS:
            if rel.related_model._default_manager.filter(**{rel.field.name: instance.pk}).exists():
                reasons.append(str(rel.related_model._meta.verbose_name))
    return reasons


def assert_not_treasury_linked(instance, label: str = "") -> None:
    """يرفض الحذف ٤٠٠ برسالة عربية واضحة إن كان المستند مسّ نقدًا أو شيكًا."""
    reasons = treasury_or_cheque_reasons(instance)
    if reasons:
        name = label or str(instance)
        raise ValidationError(
            {"detail": f"لا يمكن حذف {name} — {'، و'.join(reasons)}. اعكس المستند أو ألغِه بقيد عكسي بدل الحذف."}
        )
