"""فرع ملف المريض — عزل بيانات المرضى حسب الفرع.

الصفوف القائمة تُنسب لفرعها من زياراتها (أحدث زيارة) ثم من مواعيدها
(فرع الطبيب)، ثم من الفرع الرئيسي للشركة؛ وما لا يمكن نسبته يبقى بلا
فرع (يظهر في كل الفروع كما في بقية القطاع) بدل نسبة خاطئة.
"""

import django.db.models.deletion
from django.db import migrations, models


def backfill_patient_branch(apps, schema_editor):
    Patient = apps.get_model("medical", "Patient")
    Visit = apps.get_model("medical", "Visit")
    Appointment = apps.get_model("medical", "Appointment")
    Branch = apps.get_model("core", "Branch")

    for patient in Patient.objects.filter(branch__isnull=True).iterator():
        branch_id = (
            Visit.objects.filter(patient_id=patient.pk)
            .order_by("-visit_date", "-id")
            .values_list("branch_id", flat=True)
            .first()
        )
        if branch_id is None:
            branch_id = (
                Appointment.objects.filter(patient_id=patient.pk, doctor__branch__isnull=False)
                .order_by("-appointment_date", "-id")
                .values_list("doctor__branch_id", flat=True)
                .first()
            )
        if branch_id is None:
            branches = Branch.objects.filter(company_id=patient.company_id).order_by("-is_main", "id")
            branch_id = branches.values_list("pk", flat=True).first()
        if branch_id is not None:
            Patient.objects.filter(pk=patient.pk).update(branch_id=branch_id)


class Migration(migrations.Migration):
    dependencies = [
        ("medical", "0006_visitinvoiceline_uniq_visit_invoice_line_lab_order"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="patient",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="patients",
                to="core.branch",
                verbose_name="الفرع",
            ),
        ),
        migrations.RunPython(backfill_patient_branch, migrations.RunPython.noop),
    ]
