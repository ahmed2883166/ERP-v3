from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0059_salesreturn_refund_ar_amount"),
    ]

    operations = [
        # M-039: إغلاق الوردية يقرأ دفعات الدرج في نافذة زمنية على حساب
        # خزينة وطريقة بعينهما — الفهرس المركّب يقصر المسح على نافذة
        # الوردية بدل كل دفعات الشركة التاريخية.
        migrations.AddIndex(
            model_name="salespayment",
            index=models.Index(fields=["treasury_account", "method", "created_at"], name="sales_pay_drawer_idx"),
        ),
    ]
