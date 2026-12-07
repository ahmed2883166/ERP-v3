from django.db import migrations, models


def fail_duplicate_active_submissions(apps, schema_editor):
    """إبقاء أقدم طلب نشط لكل فاتورة وإفشال المكررات اللاحقة.

    بلا هذه الخطوة يفشل إنشاء القيد الفريد على أي قاعدة فيها طلبات
    نشطة مكررة أُنشئت قبل الحارس — والإفشال يبقيها في السجل قابلة
    لإعادة المحاولة بدل حذفها.
    """
    submission_model = apps.get_model("integrations", "EInvoiceSubmission")
    seen_records = set()
    duplicates = []
    active = submission_model.objects.filter(status__in=("queued", "sending", "accepted")).order_by(
        "record_id", "created_at", "id"
    )
    for submission in active.iterator():
        if submission.record_id in seen_records:
            duplicates.append(submission.pk)
        else:
            seen_records.add(submission.record_id)
    if duplicates:
        submission_model.objects.filter(pk__in=duplicates).update(
            status="failed",
            error="أُفشل تلقائيًا: طلب إرسال نشط مكرر لنفس الفاتورة.",
        )


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(fail_duplicate_active_submissions, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="einvoicesubmission",
            constraint=models.UniqueConstraint(
                condition=models.Q(status__in=("queued", "sending", "accepted")),
                fields=("record",),
                name="uq_einvoice_one_active_submission",
            ),
        ),
    ]
