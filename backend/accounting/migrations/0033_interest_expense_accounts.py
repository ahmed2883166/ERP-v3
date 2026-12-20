"""حسابات مصروف الفائدة في ربط الحسابات المحاسبية (تغطية الفائدة).

مفتاح `interest_expense_accounts`: أكثر من حساب مصروف فائدة ممكن، والربط
هو المصدر الوحيد للمقام حين يُضبط. بلا الربط يطابق التقرير بالاسم على
العربي والإنجليزي — والمطابقة بالاسم وحدها كانت تترك حسابًا ثانيًا خارج
المقام فتطلع تغطية الفائدة أكبر من الحقيقة بلا تحذير.

الهجرة إضافة حقل متعدد فقط: جدول وسيط بين AccountingSettings ودليل
الحسابات، بلا تغيير في أي جدول قائم ولا تعبئة صفوف.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0032_b32_post_dated_received"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="interest_expense_accounts",
            field=models.ManyToManyField(
                blank=True,
                help_text="تُستخدم في تغطية الفائدة. فارغة = مطابقة بالاسم (عربي وإنجليزي).",
                related_name="settings_interest_expense",
                to="accounting.chartofaccount",
                verbose_name="حسابات مصروف الفائدة",
            ),
        ),
    ]
