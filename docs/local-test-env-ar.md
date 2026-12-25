# تشغيل تستات الباك إند والصور على جهاز مطوّر (بلا Docker)

هذا الدليل لماكينة لينكس بلا PostgreSQL 19 مثبَّت ولا Docker: يشرح كيف
تُشغَّل تستات Django كاملة، وكيف تُصوَّر شاشة حقيقية بـPlaywright.

المشروع نفسه يطلب PostgreSQL (أي إصدار حديث يعمل للاختبار؛ التشغيل
المدعوم ١٩). النسخة المستخدمة هنا ١٦٫٢ مضمَّنة مع حزمة `pgserver` من pip.

---

## ١. بايثون ٣٫١٢ والحزم

`Django 6.1.4` في `requirements.txt` لا يعمل على بايثون أقدم من ٣٫١٢.

```bash
uv python install 3.12
uv venv --python 3.12 ~/venv
uv pip install --python ~/venv/bin/python -r requirements.txt pgserver
```

> **مهم:** أنشئ الـvenv على نفس نظام الملفات اللي فيه كاش uv
> (`~/.cache/uv`). لو أنشأته على قرص تاني، uv يفشل في الـhardlink وينسخ
> كل حزمة نسخة كاملة — التثبيت ياخد دقائق بدل ثوانٍ.

## ٢. قاعدة PostgreSQL محلية

```bash
mkdir -p /tmp/pg && chmod 700 /tmp/pg
PGI=$(python -c 'import pgserver, pathlib; print(pathlib.Path(pgserver.__file__).parent / "pginstall")')
$PGI/bin/initdb -D /tmp/pg/data --auth=trust --auth-local=trust --encoding=utf8 -U postgres
$PGI/bin/pg_ctl -D /tmp/pg/data \
  -o "-p 55432 -k /tmp/pg -c listen_addresses=127.0.0.1 -c fsync=off -c synchronous_commit=off -c full_page_writes=off" \
  -l /tmp/pg/log start
```

`fsync=off` و`synchronous_commit=off` للاختبار فقط: يسرّعان الترحيلات من
دقائق إلى ثوانٍ. **لا تُستخدمان في تشغيل حقيقي.**

### `btree_gist` — الحزمة ناقصة، تُبنى من المصدر

بعض الترحيلات تعمل `CREATE EXTENSION btree_gist` (فهارس GiST على أنواع
bigint/date). حزمة `pgserver` تأتي بلا ملحقات contrib، فالترحيل يفشل بـ:

```
extension "btree_gist" is not available
```

الحل: بناء الملحق من مصدر PostgreSQL بنفس الإصدار (١٦٫٢) ونسخه إلى مجلد
التثبيت — مرة واحدة لكل بيئة:

```bash
cd /tmp
curl -sL -o pg.tar.gz https://ftp.postgresql.org/pub/source/v16.2/postgresql-16.2.tar.gz
tar xzf pg.tar.gz postgresql-16.2/contrib/btree_gist
cd postgresql-16.2/contrib/btree_gist
gcc -shared -fPIC -O2 \
  -I$PGI/include/postgresql/server -I$PGI/include/postgresql/internal \
  btree_gist.c btree_bit.c btree_bool.c btree_bytea.c btree_cash.c btree_date.c \
  btree_enum.c btree_float4.c btree_float8.c btree_inet.c btree_int2.c btree_int4.c \
  btree_int8.c btree_interval.c btree_macaddr.c btree_macaddr8.c btree_numeric.c \
  btree_oid.c btree_text.c btree_time.c btree_ts.c btree_utils_num.c btree_utils_var.c \
  btree_uuid.c -o btree_gist.so
cp btree_gist.so $PGI/lib/postgresql/
cp btree_gist.control btree_gist--*.sql $PGI/share/postgresql/extension/
```

> الإصدار لازم يطابق: الـ`.so` يرتبط بـABI السيرفر. ملحق مبني من ١٥ على
> سيرفر ١٦ يرفض التحميل.

## ٣. قاعدة تست جاهزة تُعاد استخدامها

بناء قاعدة التست من الصفر قد ياخد وقتًا أطول من نافذة أمر واحد. الحل:
ابنِ قاعدة باسم `test_<name>` مرة واحدة، وبعدها شغّل التستات بـ`--keepdb`:

```bash
export DEBUG=true SECRET_KEY=ci-only-insecure-key LICENSE_ENFORCEMENT=off
$PGI/bin/psql -h 127.0.0.1 -p 55432 -U postgres -c 'create database test_erp_local;'
export DATABASE_URL='postgres://postgres@127.0.0.1:55432/test_erp_local'
python manage.py migrate --noinput          # يمكن تقسيمه على أكثر من تشغيل
```

ثم شغّل التستات على قاعدة أساس اسمها `erp_local` (Django يعمل على
`test_erp_local` ويجدها موجودة فيستخدمها):

```bash
export DATABASE_URL='postgres://postgres@127.0.0.1:55432/erp_local'
python manage.py test hr.tests_dec24_loan_freeze --noinput --parallel 1 --keepdb
```

`--nomigrations` غير مدعوم: `TEST_RUNNER` المخصص (`TimeoutDiscoverRunner`)
يرفضه، والترحيلات مطلوبة أصلًا لإنشاء `btree_gist`.

## ٤. صورة شاشة حقيقية بـPlaywright

الصور في `frontend/e2e/` تعترض كل `/api/**` ببيانات واقعية وتصوّر الشاشة
الحقيقية بلا سيرفر ولا داتا:

```bash
cd frontend
npm ci
npx playwright install chromium
npx playwright test loan-freeze-shot      # الصور في frontend/e2e/shots/
```

لو `vite` رفض الإقلاع بـ«Found another Vite dev process»، امسح القفل:

```bash
rm -rf frontend/node_modules/.vite/lock
```
