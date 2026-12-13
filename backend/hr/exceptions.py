"""استثناءات الموارد البشرية التي تصل للواجهة بكود تأكيد صريح."""


class InsuranceBelowBasicConfirmationRequired(Exception):
    """أجر تأمين أقل من الأساسي: يحتاج تأكيد المستخدم صراحةً.

    يُترجم في core/exceptions.py إلى 409 بكود
    insurance_below_basic_confirmation_required، وتعيد الواجهة الطلب نفسه
    بترويسة X-Confirm-Insurance-Below-Basic: true بعد موافقة المستخدم.
    """

    code = "insurance_below_basic_confirmation_required"

    def __init__(self, message, warnings=None):
        super().__init__(message)
        self.warnings = warnings or []
