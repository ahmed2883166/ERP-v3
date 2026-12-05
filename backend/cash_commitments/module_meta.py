# بيان الموديول (MODULE_META) — الالتزامات النقدية المجدولة.
MODULE_META = {
    "code": "cash_commitments",
    "name_ar": "الالتزامات النقدية المجدولة",
    "name_en": "Cash Commitments",
    "activity": None,  # من النواة.
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ['core', 'accounting', 'treasury'],
    "description_ar": "سجل التزامات نقدية مجدولة (ضرائب/إيجار/مرتبات/أخرى) "
    "بعملة وسعر صرف وتاريخ استحقاق وحساب مستحق، مع دفعات جزئية "
    "تُرحَّل من الخزينة، وتنبيهات استحقاق، وتقرير تخطيط نقدي شهري.",
    "menus": [
        {"key": "cash_commitments", "label_ar": "الالتزامات النقدية",
         "path": "/cash_commitments", "icon": "calendar"},
    ],
}
