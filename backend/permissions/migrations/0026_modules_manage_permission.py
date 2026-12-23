"""صلاحية modules:manage — تفعيل وإيقاف الموديولات والأنشطة (٢٣ ديسمبر ٢٠٢٦).

شاشة الصلاحيات كانت تعرض «عرض الموديولات» وحدها: مسارات التفعيل الثلاثة
(activate / deactivate / activate-activity) كانت تحرسها `core:manage`، فلم
تكن لموديول «إدارة الموديولات» صلاحية إدارة ظاهرة للمالك يمنحها.

الآن `modules:manage` هي بوابة التفعيل والإيقاف في المسارات الثلاثة،
و`modules:view` تبقى للعرض وحده (بنود القائمة تُفحص بـ`${module}:view`).

**لا تُسحب قدرة من دور قائم:** كل دور يملك `core:manage` — وهو ما كان
يُفحص فعليًا قبل التغيير — يأخذ `modules:manage`. ودور admin يأخذه كذلك
عبر `grant_missing_admin_permissions` بعد كل migrate؛ هذه الهجرة تغطي بقية
الأدوار القائمة دون انتظار. ومن كان يملك view وحدها يبقى على view وحدها.

التراجع يحذف الصلاحية (ويسقط معها منحها بالـcascade)؛ إعادة بذرها تأتي من
`PER_MODULE_ACTIONS` في `post_migrate` بلا منح، وهو المطلوب عند التراجع.
"""

from django.db import migrations


def grant_modules_manage(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    RolePermission = apps.get_model("permissions", "RolePermission")

    modules_module = Module.objects.filter(code="modules").first()
    if modules_module is None:
        return
    manage, _ = Permission.objects.get_or_create(module=modules_module, action="manage")
    holders = RolePermission.objects.filter(
        permission__module__code="core",
        permission__action="manage",
    ).values_list("role_id", flat=True)
    for role_id in set(holders):
        RolePermission.objects.get_or_create(role_id=role_id, permission=manage)


def revoke_modules_manage(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    Permission.objects.filter(module__code="modules", action="manage").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0025_role_templates"),
        ("modules", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(grant_modules_manage, revoke_modules_manage),
    ]
