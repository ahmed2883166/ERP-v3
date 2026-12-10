"""فرع حدث التدقيق + ملء الصفوف القديمة من فرع الفاعل.

كان السجل مقيّدًا بالشركة وحدها، فسجل تدقيق فرع يقرأ أحداث فروع أخرى.
العمود الجديد يحمل فرع المستند المُدوَّن، وإلا فرع الفاعل (انظر
audit.services.audit_branch) — فيُصفّى السجل لكل فرع.

الصفوف القديمة: تُملأ من فرع الفاعل حين يكون الانتساب واضحًا فقط —
الحدث تابع لشركة، والفاعل لا يزال موجودًا وله فرع، وهذا الفرع من الشركة
نفسها. غير ذلك يبقى بلا فرع (ولا يُخترع له فرع): حدث نظامي بلا فاعل، أو
فاعل بلا فرع (مدير على كل الفروع)، أو فاعل من شركة أخرى، أو حدث بلا شركة
بعد تصفيرها. والصف بلا فرع يبقى ظاهرًا في كل الفروع حتى يُنسب — قاعدة
المشروع نفسها (core.permissions.branch_scope_q).

حدّ معروف ومقصود: الفرع المملوء هو فرع الفاعل *الآن*، وقد يكون الفاعل
نُقل إلى فرع آخر بعد الحدث؛ السجل لا يحمل فرعًا تاريخيًا في مكان آخر
فلا سبيل لاسترجاعه.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

BATCH = 1000


def branch_for_existing_row(*, company_id, user_branch_id, user_branch_company_id):
    """فرع الصف القديم: فرع الفاعل حين يكون الانتساب واضحًا، وإلا None.

    دالة صرفة (بلا نماذج) حتى يُختبر قرارها وحده في اختبار الهجرة.
    """
    if company_id is None or user_branch_id is None:
        return None
    if user_branch_company_id != company_id:
        return None
    return user_branch_id


def fill_branch(apps, schema_editor):
    AuditLog = apps.get_model("audit", "AuditLog")
    Branch = apps.get_model("core", "Branch")
    User = apps.get_model("core", "User")

    branch_company = dict(Branch.objects.values_list("pk", "company_id"))
    user_branch = {
        user_pk: (branch_id, branch_company.get(branch_id))
        for user_pk, branch_id in User.objects.filter(branch__isnull=False).values_list("pk", "branch_id")
    }

    pending = AuditLog.objects.filter(branch__isnull=True, user__isnull=False).values_list(
        "pk", "company_id", "user_id"
    )
    targets = {}
    for log_pk, company_id, user_id in pending.iterator(chunk_size=BATCH):
        own_branch, own_branch_company = user_branch.get(user_id, (None, None))
        branch_id = branch_for_existing_row(
            company_id=company_id,
            user_branch_id=own_branch,
            user_branch_company_id=own_branch_company,
        )
        if branch_id is not None:
            targets.setdefault(branch_id, []).append(log_pk)

    for branch_id, pks in targets.items():
        for start in range(0, len(pks), BATCH):
            AuditLog.objects.filter(pk__in=pks[start : start + BATCH]).update(branch_id=branch_id)


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0009_alter_auditlog_action"),
        ("core", "0020_mfachallenge_mfarecoverycode_mfadevice"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="auditlog",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="audit_logs",
                to="core.branch",
                verbose_name="الفرع",
            ),
        ),
        migrations.AddIndex(
            model_name="auditlog",
            index=models.Index(fields=["branch", "created_at"], name="audit_branch_created_idx"),
        ),
        migrations.RunPython(fill_branch, migrations.RunPython.noop),
    ]
