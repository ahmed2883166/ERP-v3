from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("contracting", "0014_directexpense_cost_center"),
        ("cost_centers", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="project",
            name="cost_center",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="contracting_projects",
                to="cost_centers.costcenter",
                verbose_name="مركز التكلفة",
            ),
        ),
    ]
