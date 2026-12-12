"""عرض رقم المستند الموحّد: «مسودة #<المعرّف>» قبل الترقيم.

الترقيم نفسه في `core.numbering` (النسخة المرجعية لكل الموديولات)؛
هذا الملف يضيف خاصية النموذج `display_number` حتى تعرض المسلسلات
والملصقات الرقم أو «مسودة #<المعرّف>» بدل فراغ.
"""


class DraftNumberMixin:
    """خاصية `display_number` على نماذج المستندات المُرقّمة."""

    @property
    def display_number(self) -> str:
        from core.numbering import display_number

        return display_number(self)
