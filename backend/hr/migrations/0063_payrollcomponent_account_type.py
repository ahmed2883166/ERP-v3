"""تصنيف بند المرتب للترحيل (قرار أحمد ٢٨/١٢/٢٠٢٦).

كل نوع (مكافأة · علاوة · بدل عطلات) بحساب مصروف وحساب مستحق باسمه في
«ربط الحسابات»، والتصنيف حقل صريح على البند لا استنتاج من الاسم. الافتراضي
«عادي» فلا يتغيّر ترحيل أي بند قائم.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("hr", "0062_payrollcomponent_excludes_from_eos_base"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrollcomponent",
            name="account_type",
            field=models.CharField(
                choices=[
                    ("regular", "عادي"),
                    ("bonus", "مكافأة"),
                    ("salary_increase", "علاوة"),
                    ("holiday_allowance", "بدل عطلات"),
                ],
                default="regular",
                help_text="عادي يقفل على 6200/2200، والمكافأة/العلاوة/بدل العطلات على حسابهما المربوط.",
                max_length=20,
                verbose_name="تصنيف البند (للترحيل)",
            ),
        ),
    ]
