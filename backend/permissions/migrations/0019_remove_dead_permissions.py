"""حذف صلاحيات مزروعة ميتة أو مضللة (تقرير 16 ديسمبر 2026، البند ٦/١٩).

ثلاث مجموعات لا يفحصها أي مسار في الخادم:

- integrations:manage — كل واجهات integrations تعلن صلاحيات tax/hr نفسها
  (TAX_READ/TAX_MANAGE/HR_READ/HR_EDIT)، ولا مسار في الخادم ولا في الواجهة
  يفحص integrations:manage.

**ما لا تحذفه هذه الهجرة، والسبب:** `integrations:view` و`modules:view`
لا يفحصهما الخادم، لكن بنود القوائم ترجع بـmodule = كود الموديول، وحارس
المسارات في الواجهة يفحص `${module}:view` (nav.ts وApp.tsx). حذف أي منهما
يقفل شاشاته على الجميع — حتى السوبر أدمن — لأن الشاشة تختفي من القائمة
والمسار يُحجب. بقاؤهما مقصود حتى تُنقل بوابة القوائم إلى صلاحية صريحة لكل
بند (عمل منفصل).
- delete لخمسة موديولات لا حذف مباشر فيها: accruals وcustody وcheques
  وpetty_cash وcash_commitments — واجهاتها http_method_names بلا DELETE،
  فمنح delete فيها بلا أثر.

الحذف يسحب معه RolePermission وRolePermissionRemoval (cascade)، وهو
المقصود: الصلاحية لا تمنح وصولًا إلى شيء، فلا يفقد أي دور قدرة كان
يستعملها. العكس يعيد الصلاحيات بلا إعادة منحها لأي دور — إعادة المنح قرار
من شاشة الصلاحيات لا أثر جانبي لتراجع هجرة.
"""

from django.db import migrations

DEAD_PERMISSIONS = [
    ("integrations", "manage"),
    ("accruals", "delete"),
    ("custody", "delete"),
    ("cheques", "delete"),
    ("petty_cash", "delete"),
    ("cash_commitments", "delete"),
]


def remove_dead_permissions(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    for module_code, action in DEAD_PERMISSIONS:
        Permission.objects.filter(module__code=module_code, action=action).delete()


def restore_dead_permissions(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    Module = apps.get_model("modules", "Module")
    for module_code, action in DEAD_PERMISSIONS:
        module = Module.objects.filter(code=module_code).first()
        if module is not None:
            Permission.objects.get_or_create(module=module, action=action)


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0018_payroll_and_backup_split_permissions"),
        ("modules", "0001_initial"),
        # هذان الترحيلان ينشئان delete لصندوق النثريات والالتزامات صراحةً
        # للأدوار القائمة، فلا بد أن يقع الحذف بعدهما ولو تغيّر ترتيب التطبيقات.
        ("petty_cash", "0002_roles"),
        ("cash_commitments", "0002_roles"),
    ]

    operations = [
        migrations.RunPython(remove_dead_permissions, restore_dead_permissions),
    ]
