# بيان الموديول (MODULE_META) — البريد الإلكتروني (SMTP) من النواة.
MODULE_META = {
    "code": "notifications",
    "name_ar": "البريد الإلكتروني",
    "name_en": "Email Notifications",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة فقط — لا تعتمد على نشاط اختياري حتى لا يسحب تفعيل
    # النواة ذلك النشاط لكل شركة.
    "dependencies": ["core"],
    "description_ar": "إرسال بريد SMTP (إشعار اعتماد/رفض فاتورة بيع + رسالة اختبار) مع سجل لكل رسالة مرسلة.",
    "menus": [
        {"key": "email-log", "label_ar": "سجل البريد", "path": "/email-log", "icon": "mail"},
    ],
}
