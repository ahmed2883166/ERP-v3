# مصفوفة السيناريوهات — المخزون والمبيعات والمشتريات

تشغّل دورة كاملة على قاعدة PostgreSQL حقيقية عبر خدمات المشروع نفسها (لا mock)،
وتقيس في آخر كل سيناريو الفحوص الحاسمة:

- رصيد المخزون (بدون المخازن العابرة) = مجموع أرصدة التشغيلات.
- مجموع طبقات التكلفة = كمية المخزون (لطرق FIFO).
- توازن القيد المحاسبي لكل مستند يُرحّل.

كل سيناريو يعمل داخل معاملة تُلغى في آخره، فلا تتسرب بيانات بين السيناريوهات.

## التشغيل محليًا

```bash
export DATABASE_URL='postgresql://user:pass@host:5432/db'
export DEBUG=true SECRET_KEY=local-test-key
export LICENSE_ENFORCEMENT=off          # بيئة اختبار بلا ترخيص جهاز
python backend/manage.py migrate --noinput
python tools/scenario-matrix/run.py --sha "$(git rev-parse --short HEAD)"
```

المخرجات:

- `tools/scenario-matrix/out/<sha>/results.json` — كل فحص بنتيجته.
- `tools/scenario-matrix/summary-<sha>.md` — ملخص جدولي وتفصيل الفشل.

كود الخروج 0 لو كل السيناريوهات ناجحة، و1 لو فيه فشل (مناسب للـCI).

## التشغيل على GitHub Actions

`.github/workflows/scenario-matrix.yml` — تشغيل يدوي (`workflow_dispatch`) على أي
رأس/فرع، مع خدمة `postgres:19` وPython 3.12، ويرفع `summary-<sha>.md` كـartifact.

## الملفات

| الملف | الدور |
| --- | --- |
| `run.py` | المشغّل: يهيّئ Django، يشغّل السيناريوهات، يكتب JSON والملخص |
| `harness.py` | السياق المعزول، أدوات الفحص، وقياسات المخزون/الطبقات/القيد |
| `scenarios.py` | تعريفات السيناريوهات (`SCENARIOS`) |
| `summary.py` | كتابة `summary-<sha>.md` |

## إضافة سيناريو

```python
def s13_my_case(ctx, ck):
    product = ctx.product(tracking="BATCH")          # أو cost_method="AVG"
    batch = ctx.batch(product, "B-1", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)        # استلام
    ctx.consume(product, 4)                          # صرف
    ck.eq("الكمية الباقية", stock_qty(ctx, product), D("6"))
    stock_equals_batches(ck, ctx, product, "اسم الفحص")
    layers_cover_stock(ck, ctx, product, "اسم الفحص")
```

ثم أضف المعرّف إلى `SCENARIOS` في نهاية `scenarios.py`.

## تغطية الموجة الأولى

استلام بتشغيلة · بيع FIFO · صرف بتشغيلة · تحويل بين مخزنين · تحويل بين فرعين مع قيد ·
عكس التحويل وإرجاع طبقة المصدر بتاريخها · رفض العكس بعد صرف جزء · تسوية جرد زيادة ·
رفض زيادة بلا تكلفة · رصيد افتتاحي بتاريخه · التحويل لا يغيّر إجمالي الفرع · متوسط مرجّح.

الموجات التالية: مرتجع مبيعات بمرجع ومستقل · مرتجع جزئي وسقف الرد النقدي · إذن تسليم
وإلغاؤه · فاتورة شراء وإذن استلام وعكسهما بعد تغيير المخزن الافتراضي · مرتجع مشتريات
مستقل · صرف مواد لمشروع وعكسه · NRV والتكلفة المحملة · مطابقة التشغيلات مع استبعاد العابر.
