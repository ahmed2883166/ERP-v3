from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        # 0044 محجوز لهجرة الشيكات (main) — الترقيم بعدها لتفادي فرعين بنفس الرقم.
        ("accounting", "0044_cheques_under_collection_account"),
    ]

    operations = [
        # حالة «ملغى»: مسودة قيد تُلغى بدل أن تُحذف (قاعدة أحمد ٢٧ ديسمبر ٢٠٢٦:
        # القيد لا يُحذف — التصحيح بقيد عكسي، والمسودة تبقى في السجل).
        migrations.AlterField(
            model_name="journalentry",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "مسودة"),
                    ("POSTED", "مرحّل"),
                    ("REVERSED", "معكوس"),
                    ("CANCELLED", "ملغى"),
                ],
                default="POSTED",
                max_length=16,
                verbose_name="الحالة",
            ),
        ),
    ]
