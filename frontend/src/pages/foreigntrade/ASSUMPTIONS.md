# خريطة الـAPI لشاشتي الهامش وسداد 2120

الشاشتان في `margins.tsx` مبنيّتان على عقد الـbackend (ft35/36/40). كل قراءة
متسامحة: حقل غائب يظهر «—» أو صفرًا ولا تكسر الشاشة. لو تغيّر اسم أو مسار،
التعديل محصور في الـ`interface` والـ`apiPost` في أول الملف.

## ١) هامش الاعتماد المستندي — `/foreigntrade/lc-margins`

| الغرض | المسار / الحقول |
| --- | --- |
| قراءة الاعتمادات | `GET /foreigntrade/letters-of-credit/?company={id}` |
| حقول العرض | `number`, `bank_name`, `amount`, `status`, `treasury_account`, `margin_amount`, `margin_used`, `margin_balance`, `opened_at`, `settled_at`, `closed_at` |
| فتح + تثبيت الهامش | `POST .../letters-of-credit/{id}/open/` بجسم `{treasury_account, margin_amount, open_date?}` |
| سداد الاعتماد | `POST .../letters-of-credit/{id}/settle/` بجسم `{amount_fc, rate, settlement_date, treasury_account?, notes?}` |
| إقفال وإعادة المتبقي | `POST .../letters-of-credit/{id}/close/` بجسم `{close_date?, reason?}` |
| الخزائن | `GET /treasury/accounts/?company={id}` → `[{id, name}]` |

**قاعدة العرض:** إجراء واحد لكل صف حسب مرحلته — بلا `opened_at` ⇒ «فتح»،
مفتوح وغير مسدَّد ⇒ «سداد»، مسدَّد وغير مقفول ⇒ «إقفال». الهامش يظهر
«المتبقي / الإجمالي» من `margin_balance` و`margin_amount`.

## ٢) سداد مستحقات التكاليف 2120 — `/foreigntrade/cost-payments`

| الغرض | المسار / الحقول |
| --- | --- |
| قائمة السدادات | `GET /foreigntrade/accrued-settlements/?company={id}` |
| حقول السطر | `number`, `settlement_date`, `amount`, `shipment_number`, `declaration_no`, `supplier_name`, `cost_kind`, `treasury_name`, `notes` |
| تسجيل سداد | `POST /foreigntrade/accrued-settlements/` بجسم `{treasury_account, amount, settlement_date, shipment?, customs_declaration?, supplier?, cost_kind?, notes?}` |
| الشحنات | `GET /foreigntrade/shipments/?company={id}` → `[{id, display_number, direction}]` |
| البيانات الجمركية | `GET /foreigntrade/customs/?company={id}` → `[{id, shipment, declaration_no}]` |
| شركات الشحن/المورّدون | `GET /partners/suppliers/?company={id}` → `[{id, name}]` |
| الخزائن | `GET /treasury/accounts/?company={id}` |

**إعداد مطلوب قبل الاستخدام:** `lc_margin_account` و`export_cost_account` في
`PATCH /api/accounting/account-settings/` — الشاشتان لا تفترضان أكواد حسابات.

## ما لم تلمسه الشاشتان

`TradeLettersOfCreditPage` الأصلي وشاشة الشحنات كما هما — الشاشتان إضافة
بمساري `/foreigntrade/lc-margins` و`/foreigntrade/cost-payments` فقط.
