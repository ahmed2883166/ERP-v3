"""امتداد btree_gist — شرط مسبق لقيد منع تداخل فترات الخدمة.

قيد الاستبعاد (EXCLUDE) على مزيج (موظف، مدى تواريخ) يحتاج دعم gist للنوع
الصحيح، وهو ما يوفره btree_gist. الهجرة مستقلة عن قيد الاستبعاد نفسه:
لو الامتداد مش متاح أو الدور مش قادر ينشئه، بتفشل هنا برسالة قابلة للتنفيذ
قبل أي قيد.

btree_gist امتداد **موثوق** من PostgreSQL 13، فالدور غير المدير الذي يملك
صلاحية CREATE على قاعدة البيانات يقدر ينشئه — وده حال عميل المثبّت (دور
`erp` مالك القاعدة). الفحص هنا على الصلاحية الفعلية
(`has_database_privilege(..., 'CREATE')`) لا على `rolsuper`.

0026 بتنشئ الجدول و0028 بتضيف القيد، فالجدول موجود بلا قيد بينهما بالتصميم.
لو 0028 فشلت، الهجرة ما بتتسجّلش والتنفيذ بيقف بصوت عالٍ — ما فيش تشغيل
بيسجّل نجاح وقاعدة بلا قيد.
"""

from django.contrib.postgres.operations import CreateExtension
from django.db import connection, migrations

ACTIONABLE = (
    "قيد منع تداخل فترات الخدمة يحتاج امتداد PostgreSQL «btree_gist»، والدور الحالي "
    "في قاعدة البيانات (%s) لا يملك صلاحية CREATE عليها ولا صلاحية مدير، فلا يقدر "
    "ينشئ الامتداد. اطلب من مدير قاعدة البيانات تنفيذ: "
    "CREATE EXTENSION IF NOT EXISTS btree_gist;  على قاعدة البيانات هذه، ثم أعد "
    "تشغيل: manage.py migrate. الهجرة لم تُطبَّق ولم تُسجَّل، ولم يُنشأ أي قيد ناقص."
)

ACTIONABLE_NOT_AVAILABLE = (
    "امتداد PostgreSQL «btree_gist» مش متاح في النسخة المثبتة (%s) — النسخة دي "
    "مش فيها contrib. ثبّت نسخة PostgreSQL كاملة (مثبّت EDB الرسمي بيشحن contrib) "
    "أو أضِف حِزمة contrib، ثم أعد تشغيل: manage.py migrate. الهجرة لم تُطبَّق ولم "
    "تُسجَّل، ولم يُنشأ أي قيد ناقص."
)

MISSING_AFTER = (
    "امتداد btree_gist لم يُنشأ بعد محاولة إنشائه، فقيد منع التداخل لن يعمل. "
    "الهجرة أُلغيت بالكامل. نفّذ CREATE EXTENSION btree_gist بصلاحية مدير ثم أعد "
    "تشغيل manage.py migrate."
)


def _extension_installed():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_extension WHERE extname = %s", ["btree_gist"])
        return cursor.fetchone() is not None


def _extension_available():
    """هل ملفات الامتداد موجودة في النسخة المثبتة أصلًا؟ (contrib)

    غير سؤال الصلاحية تمامًا: نسخة بلا contrib ما ينفعش معاها صلاحية، والرسالة
    لازم تقول للعميل إن المشكلة في نسخة PostgreSQL نفسها.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_available_extensions WHERE name = %s", ["btree_gist"])
        return cursor.fetchone() is not None


def _server_version_text():
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        row = cursor.fetchone()
    return str(row[0]) if row else "?"


def _current_role_can_create_extension():
    """(اسم الدور، هل يقدر ينشئ امتدادًا؟) — الصلاحية الفعلية لا rolsuper.

    btree_gist موثوق من PostgreSQL 13: من يملك CREATE على قاعدة البيانات
    (مالكها أو دور مُنح الصلاحية) ينشئه بلا مدير. فحص rolsuper كان بيوقف
    تثبيت العميل عند دور `erp` المالك للقاعدة.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user, has_database_privilege(current_user, current_database(), 'CREATE')")
        row = cursor.fetchone()
    return (row[0], bool(row[1])) if row else ("?", False)


def precheck(apps, schema_editor):
    if _extension_installed():
        return
    # التوافر قبل الصلاحية: عميل بنسخة بلا contrib لازم يقرا «ثبّت نسخة كاملة»،
    # وعميل عنده الملفات والدور مش مسموح له يقرا «ادّي الصلاحية». رسالة واحدة
    # للاتنين بتسيب العميل التاني قدام خطأ Postgres خام أو نصيحة غلط.
    if not _extension_available():
        raise RuntimeError(ACTIONABLE_NOT_AVAILABLE % (_server_version_text(),))
    role, can_create = _current_role_can_create_extension()
    if can_create:
        return
    raise RuntimeError(ACTIONABLE % role)


def postcheck(apps, schema_editor):
    if not _extension_installed():
        raise RuntimeError(MISSING_AFTER)


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0026_employee_service_periods"),
    ]

    operations = [
        migrations.RunPython(precheck, migrations.RunPython.noop),
        CreateExtension("btree_gist"),
        migrations.RunPython(postcheck, migrations.RunPython.noop),
    ]
