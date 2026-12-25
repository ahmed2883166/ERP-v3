"""توسيع عمود الإجراء في سجل التدقيق إلى ٤٠ حرفًا.

بند ٧: `confirm_logistics_insurance_draft` (٣٣ حرفًا) كان أطول من العمود
(32) فينهار إقفال السنة المالية بخطأ قاعدة بيانات عند تأكيد مسودة تأمين
لوجستيات. الميجريشن تحمل اتحاد كل الاختيارات حتى لا يمسح اختيارات
الميجريشنات السابقة (0014/0015/0017).
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0017_alter_auditlog_action"),
    ]

    operations = [
        migrations.AlterField(
            model_name="auditlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("create", "إنشاء"),
                    ("update", "تعديل"),
                    ("delete", "حذف"),
                    ("post", "ترحيل"),
                    ("reverse", "عكس"),
                    ("approve", "اعتماد"),
                    ("reject", "رفض"),
                    ("cancel", "إلغاء"),
                    ("submit", "إرسال للاعتماد"),
                    ("start", "بدء العدّ"),
                    ("send", "إرسال للعميل"),
                    ("accept", "قبول"),
                    ("confirm", "تأكيد"),
                    ("deliver", "تسليم"),
                    ("convert", "تحويل لمستند آخر"),
                    ("close", "إقفال سنة مالية"),
                    ("reopen", "إعادة فتح سنة مالية"),
                    ("backup", "نسخة احتياطية"),
                    ("restore", "استعادة نسخة"),
                    ("reset", "تصفير البرنامج"),
                    ("match", "مطابقة بنك"),
                    ("confirm_negative_treasury", "تأكيد رصيد خزينة سالب"),
                    ("confirm_budget_overrun", "تأكيد تجاوز موازنة"),
                    ("confirm_logistics_insurance_draft", "تأكيد مسودة تأمين لوجستيات"),
                    ("warn", "تحذير"),
                    ("calculate", "احتساب"),
                    ("recalculate", "إعادة احتساب"),
                    ("export", "تصدير ملف"),
                    ("import", "استيراد ملف"),
                    ("allocate", "تخصيص دفعة مقدمة"),
                    ("reverse_allocation", "عكس تخصيص دفعة مقدمة"),
                    ("refund", "رد من دفعة مقدمة"),
                    ("reverse_refund", "عكس رد من دفعة مقدمة"),
                    ("lock_auto_allocation", "قفل التخصيص التلقائي لدفعة مقدمة"),
                    ("unlock_auto_allocation", "فتح قفل التخصيص التلقائي لدفعة مقدمة"),
                ],
                db_index=True,
                max_length=40,
                verbose_name="الإجراء",
            ),
        ),
    ]
