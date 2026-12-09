"""إضافة فرع للمرفق وملؤه من المستند المرفق عليه.

المرفق كان مقيّدًا بالشركة وحدها، فمستخدم فرع يقرأ مرفقات فروع أخرى. الحقل
الجديد يرث فرع المستند؛ وهذه الهجرة تملؤه للمرفقات القائمة. المرفق الذي
تعذّر تحديد مستنده (محذوف أو نوع غير معروف) يبقى بلا فرع، فلا يُعرض لمستخدم
محدود بفرع.
"""

import django.db.models.deletion
from django.db import migrations, models

# (مسار حقل الشركة، مسار حقل الفرع) لكل مستند مسموح بإرفاق ملفات عليه.
DOCUMENT_PATHS = {
    "retail.salesinvoice": ("company", "branch"),
    "retail.salesorder": ("company", "branch"),
    "purchasing.purchaseinvoice": ("company", "branch"),
    "purchasing.purchaseorder": ("company", "branch"),
    "cheques.cheque": ("company", "branch"),
    "hr.employee": ("company", "branch"),
    "assets.asset": ("company", "branch"),
    "services.servicecontract": ("company", "branch"),
    "services.serviceorder": ("company", "branch"),
    "logistics.waybill": ("company", "branch"),
    "logistics.ownerclaim": ("company", "branch"),
    "logistics.waybillextracharge": ("waybill__company", "waybill__branch"),
}


def _walk(document, path):
    """قيمة حقل عبر مسار علاقة: "waybill__branch" → document.waybill.branch."""
    current = document
    parts = path.split("__")
    for part in parts[:-1]:
        current = getattr(current, part, None)
        if current is None:
            return None
    return getattr(current, parts[-1], None)


def _pk(value):
    return getattr(value, "pk", value)


def fill_branches(apps, schema_editor):
    Attachment = apps.get_model("attachments", "Attachment")
    ContentType = apps.get_model("contenttypes", "ContentType")
    app_labels = {key.split(".")[0] for key in DOCUMENT_PATHS}
    for content_type in ContentType.objects.filter(app_label__in=app_labels):
        paths = DOCUMENT_PATHS.get(f"{content_type.app_label}.{content_type.model}")
        if paths is None:
            continue
        company_field, branch_field = paths
        model = apps.get_model(content_type.app_label, content_type.model)
        pending = Attachment.objects.filter(content_type=content_type, branch__isnull=True)
        for attachment in pending.iterator():
            document = model.objects.filter(pk=attachment.object_id).first()
            if document is None:
                continue
            # مستند من شركة أخرى = بيانات غير متسقة، لا ننسب المرفق لفرعه.
            if _pk(_walk(document, company_field)) != attachment.company_id:
                continue
            branch_id = _pk(_walk(document, branch_field))
            if branch_id is None:
                continue
            Attachment.objects.filter(pk=attachment.pk).update(branch_id=branch_id)


class Migration(migrations.Migration):
    dependencies = [
        ("attachments", "0001_initial"),
        ("core", "0018_auth_hardening"),
    ]

    operations = [
        migrations.AddField(
            model_name="attachment",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="attachments",
                to="core.branch",
                verbose_name="الفرع",
            ),
        ),
        migrations.RunPython(fill_branches, migrations.RunPython.noop),
    ]
