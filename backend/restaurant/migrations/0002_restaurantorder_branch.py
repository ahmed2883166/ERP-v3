"""فرع طلب المطعم.

كان الطلب مقيّدًا بالشركة وحدها: مستخدم فرع يقرأ طلبات فروع أخرى، ولا
حقل فرع يُكتب عند الإنشاء أصلًا (بخلاف الرحلات بعد 0006_trip_branch).

لا ملء للصفوف القديمة هنا: النموذج لا يحمل فرعًا ولا منشئًا ولا أي أثر
يُنسب منه الطلب إلى فرع، فنسبته لأي فرع ستكون تخمينًا. تبقى بلا فرع
وتظهر في كل الفروع حتى يُنسب أحدها — قاعدة المشروع للصفوف بلا فرع
(core.permissions.branch_scope_q).
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_mfachallenge_mfarecoverycode_mfadevice"),
        ("restaurant", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="restaurantorder",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="restaurant_orders",
                to="core.branch",
                verbose_name="الفرع",
            ),
        ),
    ]
