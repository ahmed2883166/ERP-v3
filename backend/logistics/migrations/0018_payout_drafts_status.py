# Generated for M-074 (ج): مسودة قبل الترحيل لصرف التأمين والدفعة المقدمة.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("logistics", "0017_remove_ownerclaimsettlement_uq_owner_claim_settlement_posted"),
    ]

    operations = [
        migrations.AlterField(
            model_name="owneradvance",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "مسودة"),
                    ("OPEN", "مفتوحة"),
                    ("PARTIAL", "مخصومة جزئيًا"),
                    ("RECOVERED", "مخصومة بالكامل"),
                    ("REVERSED", "معكوسة"),
                ],
                default="OPEN",
                max_length=16,
                verbose_name="الحالة",
            ),
        ),
        migrations.AlterField(
            model_name="insurancerelease",
            name="status",
            field=models.CharField(
                choices=[("DRAFT", "مسودة"), ("POSTED", "مرحّل"), ("REVERSED", "معكوس")],
                default="POSTED",
                max_length=16,
                verbose_name="الحالة",
            ),
        ),
    ]
