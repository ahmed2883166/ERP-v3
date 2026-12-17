# حساب المالك لكل شركة: من أُنشئت به (مسار الإعداد الأولي/الكامل)، وتفعيل
# الموديولات والأنشطة مقصور عليه أو على المشرف العام.
# التوريث: أقدم حساب بدور مدير في كل شركة قائمة هو حساب الإعداد، فالتثبيتات
# القائمة لا تُقفل على مالكها بعد الترقية.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_owner(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    User = apps.get_model("core", "User")
    for company in Company.objects.filter(owner__isnull=True).iterator():
        owner_id = (
            User.objects.filter(company=company, role="admin", is_active=True)
            .order_by("id")
            .values_list("id", flat=True)
            .first()
        )
        if owner_id is None:
            owner_id = User.objects.filter(company=company).order_by("id").values_list("id", flat=True).first()
        if owner_id is not None:
            Company.objects.filter(pk=company.pk).update(owner_id=owner_id)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0026_company_name_unique"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="owner",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="owned_companies",
                to=settings.AUTH_USER_MODEL,
                verbose_name="حساب المالك",
            ),
        ),
        migrations.RunPython(backfill_owner, migrations.RunPython.noop),
    ]
