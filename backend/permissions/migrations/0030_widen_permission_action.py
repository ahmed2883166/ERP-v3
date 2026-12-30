"""توسيع `permissions_permission.action` إلى ٣٢ على كل قاعدة — والمُرقّاة كذلك.

`0023` وسّعت العمود إلى ٣٢ بـ`RunSQL` (الحالة وحدها في `0024`)، لكنها لا
تُنفّذ شيئًا على قاعدة مسجّلة أصلًا إنها اتعملت. قاعدة عميل وصلت من نسخة
أقدم من `0023` (استعادة نسخة احتياطية، أو هجرة متجاهلة/مُزيفة) تبقى بعمود
`varchar(16)`، و`post_migrate` بعد كل `migrate` بينادي `seed_permissions`
فيحاول إدخال `vat_reopen_offset` (١٧ حرفًا) ⇒
`value too long for type character varying(16)` — ويفشل معه `migrate`
وإنشاء أي شركة.

هذه الهجرة تنفّذ نفس الـALTER بلا شرط: تُصلح الضيّق وتصمت على الواسع
(توسيع إلى نفس العرض لا يكلّف شيئًا). لا تضييق عند التراجع، كما في `0023`.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("permissions", "0029_reports_view_financials")]

    operations = [
        migrations.RunSQL(
            sql="ALTER TABLE permissions_permission ALTER COLUMN action TYPE varchar(32);",
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
