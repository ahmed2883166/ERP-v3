"""حذف `modules:manage` المزروعة الميتة (تقرير 16 ديسمبر، البند ٩١).

لا مسار في الخادم ولا في الواجهة يفحص `modules:manage`: شاشة الموديولات
محمية بـ`core:manage` (CompanyViewSet/ActivateModuleView)، وحارس المسارات
في الواجهة يفحص `core:manage` أو `modules:view` (nav.ts:579 وApp.tsx:950).
فبقاؤها صلاحية تُوهم حاملها بأنها تمنح شيئًا وهي لا تمنح.

`modules:view` **تبقى** (وهي كذلك `integrations:view`): بنود القائمة ترجع
بـmodule = كود الموديول، والواجهة تفحص `${module}:view`، فحذفها يقفل
الشاشة على الجميع.
"""

from django.db import migrations

DEAD = [("modules", "manage")]


def remove_dead(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    for module_code, action in DEAD:
        Permission.objects.filter(module__code=module_code, action=action).delete()


def restore(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    Module = apps.get_model("modules", "Module")
    for module_code, action in DEAD:
        module = Module.objects.filter(code=module_code).first()
        if module is not None:
            Permission.objects.get_or_create(module=module, action=action)


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0019_remove_dead_permissions"),
    ]

    operations = [
        migrations.RunPython(remove_dead, restore),
    ]
