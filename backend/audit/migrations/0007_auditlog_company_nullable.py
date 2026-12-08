from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0006_alter_auditlog_action"),
        ("core", "0015_company_prevent_self_approval"),
    ]

    operations = [
        migrations.AlterField(
            model_name="auditlog",
            name="company",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="audit_logs",
                to="core.company",
                verbose_name="الشركة",
            ),
        ),
    ]
