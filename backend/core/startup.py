"""حراس بدء التشغيل: ما لا يجوز أن يعمل البرنامج بدونه في الإنتاج.

لا يعتمد على إعدادات Django المحمّلة، فيُستدعى من settings.py نفسه
(وقبل اكتمال تحميلها) ومن الاختبارات مباشرة.
"""

from django.core.exceptions import ImproperlyConfigured


def assert_field_encryption_key(value, *, debug, testing):
    """FIELD_ENCRYPTION_KEY إلزامي في الإنتاج (لا في التطوير ولا في الاختبارات).

    الحقول الحساسة (الرقم القومي، الحساب البنكي) تُشفَّر بمفتاح Fernet. عند
    غياب المتغير يُشتق مفتاح من SECRET_KEY — بديل تطوير فقط: تغيير SECRET_KEY
    لاحقًا (أو نسخ قاعدة البيانات إلى سيرفر بمفتاح آخر) يجعل كل قيمة مشفرة
    غير قابلة للفك، وفقدانها صامت. في الإنتاج نوقف التشغيل برسالة واضحة بدل
    العمل بمفتاح مشتق غير معلن.
    """
    if debug or testing:
        return
    if not (value or "").strip():
        raise ImproperlyConfigured(
            "FIELD_ENCRYPTION_KEY غير مضبوط — تشفير الحقول الحساسة (الرقم القومي/الحساب البنكي) "
            "يحتاج مفتاحًا صريحًا في الإنتاج. ولّد مفتاحًا بـFernet.generate_key() "
            "واضبطه في .env، أو دع النظام يولّده مرة واحدة ويحفظه في مجلد المفاتيح خارج مجلد النسخ "
            "(BASE_DIR/keys/field_encryption.key، وFIELD_ENCRYPTION_KEY_FILE لتحديد مساره) — ثم احتفظ به خارج السيرفر."
        )
