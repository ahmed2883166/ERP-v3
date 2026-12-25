"""فترة تكلفة معيارية مفتوحة لكل صنف من قيمته الحالية.

قبل هذا الترحيل كانت التكلفة المعيارية حقلًا واحدًا على الصنف، فيقرأ أي
تاريخ سعر اليوم. الترحيل يثبّت السلوك الحالي كفترة واحدة مفتوحة تبدأ من
2000-01-01: أي تقرير تاريخي يُقرأ بعد الدمج يعطي نفس رقمه قبل الدمج،
والتغيير المؤرخ (بفترة جديدة) يصبح قرارًا صريحًا لا أثرًا جانبي لتحرير
حقل. الأصناف التي تكلفتها المعيارية صفرًا تُترك بلا فترة — تقرأ سعر
الشراء كما كان.
"""

import datetime

from django.db import migrations

BASELINE_START = datetime.date(2000, 1, 1)


def create_baseline_periods(apps, schema_editor):
    Product = apps.get_model("retail", "Product")
    StandardCostPeriod = apps.get_model("retail", "StandardCostPeriod")
    rows = [
        StandardCostPeriod(
            company_id=product.company_id,
            product_id=product.pk,
            unit_cost=product.standard_cost,
            effective_from=BASELINE_START,
        )
        for product in Product.objects.filter(standard_cost__gt=0).only("pk", "company_id", "standard_cost")
    ]
    StandardCostPeriod.objects.bulk_create(rows, batch_size=500)


def drop_baseline_periods(apps, schema_editor):
    StandardCostPeriod = apps.get_model("retail", "StandardCostPeriod")
    StandardCostPeriod.objects.filter(effective_from=BASELINE_START).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0066_standardcostperiod"),
    ]

    operations = [
        migrations.RunPython(create_baseline_periods, drop_baseline_periods),
    ]
