# بيان الموديول (MODULE_META) — صندوق النثريات.
MODULE_META = {
    "code": "petty_cash",
    "name_ar": "صندوق النثريات",
    "name_en": "Petty Cash",
    "activity": None,  # من النواة.
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ['core', 'accounting', 'treasury', 'hr'],
    "description_ar": "صندوق النثريات (حساب 1020) — صندوق مستقل عن الخزينة "
    "العامة وعن عهد الموظفين: تمويل من الخزينة، مصروفات تُرحَّل فورًا، "
    "تسوية بإعادة تعبئة، جرد بفرق يُرحَّل، وتسليم أمين لآخر.",
    "menus": [
        {"key": "petty_cash", "label_ar": "صندوق النثريات",
         "path": "/petty_cash", "icon": "wallet"},
    ],
}
