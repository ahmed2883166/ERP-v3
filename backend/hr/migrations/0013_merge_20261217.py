from django.db import migrations


class Migration(migrations.Migration):
    """دمج فرعي هجرات hr: 0010 (نوع العقد في قرار الزيادة) و0012 (أساس/معادلة البند).

    #184 دخل 0010 معتمدًا على 0009، و#186 دخل 0011 (معتمدًا على 0009) و0012.
    فبقيت في الجراف عقدتان طرفيتان، وDjango يرفض التشغيل. الهجرة دي بتدمجهما
    بلا أي عملية على قاعدة البيانات.
    """

    dependencies = [
        ("hr", "0010_salary_increase_contract_type"),
        ("hr", "0012_component_base_formula"),
    ]

    operations = []
