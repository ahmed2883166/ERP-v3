"""ربط حسابات المكافآت والعلاوات وبدل العطلات (قرار أحمد ٢٨/١٢/٢٠٢٦).

كل نوع بحساب مصروف وحساب مستحق باسمه بدل ما يقفلوا كلهم على 6200/2200
المجمّعين. القيود كلها nullable: الغياب يوقف الترحيل برسالة تسمّي الحساب
الناقص، ولا يرجع صامتًا إلى الحساب المجمّع.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0045_journal_entry_cancelled_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="bonus_expense_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_bonus_expense",
                to="accounting.chartofaccount",
                verbose_name="حساب مصروف المكافآت",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="bonus_payable_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_bonus_payable",
                to="accounting.chartofaccount",
                verbose_name="حساب مكافآت مستحقة",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="salary_increase_expense_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_salary_increase_expense",
                to="accounting.chartofaccount",
                verbose_name="حساب مصروف العلاوات",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="salary_increase_payable_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_salary_increase_payable",
                to="accounting.chartofaccount",
                verbose_name="حساب علاوات مستحقة",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="holiday_allowance_expense_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_holiday_allowance_expense",
                to="accounting.chartofaccount",
                verbose_name="حساب مصروف بدل العطلات",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="holiday_allowance_payable_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_holiday_allowance_payable",
                to="accounting.chartofaccount",
                verbose_name="حساب بدل عطلات مستحق",
            ),
        ),
    ]
