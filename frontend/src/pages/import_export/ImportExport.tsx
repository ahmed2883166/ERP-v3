// استيراد وتصدير Excel — على طريقة أودو.
// التدفق: اختيار الكيان ← رفع الملف ← مطابقة الأعمدة (ما لا يُطابَق يُتجاهل)
// ← معاينة ← استيراد ← تقرير الأخطاء لكل صف.
import { useState } from "react";
import {
  importExportApi,
  type ImportColumn,
  type ImportExportEntity,
  type ImportPreview,
  type ImportResult,
  type ImportRowError,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, Notice, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import OpeningBalances from "./OpeningBalances";

/**
 * اقتراح تلقائي للمطابقة: عنوان العمود يحوي اسم الحقل أو العكس.
 *
 * العمود بلا عنوان يُستثنى من الفرعين معًا: الشرط القديم
 * `label.includes("")` صحيح دائمًا، فأول عمود فارغ العنوان كان يُطابق أول
 * حقل (الاسم) ويُسقط ما بعده (السعر) — استيراد بلا أسعار وأسماء من عمود
 * فاضي. الاختبار في __tests__/importMapping.test.ts يثبت الحالتين.
 */
export function suggestMapping(
  entity: ImportExportEntity,
  columns: ImportColumn[],
): Record<string, number> {
  const norm = (s: string | null | undefined) => String(s ?? "").replace(/\s+/g, "");
  const mapping: Record<string, number> = {};
  const used = new Set<number>();
  for (const field of entity.fields) {
    const label = norm(field.label_ar);
    if (!label) continue;
    const hit = columns.find((c) => {
      const header = norm(c.header);
      if (!header || used.has(c.index)) return false;
      return header.includes(label) || label.includes(header);
    });
    // عمود واحد لحقل واحد: المطابقة المكررة كانت تربط حقلين بنفس العمود
    // فيُكتب نفس الرقم في حقلين عند الاستيراد.
    if (hit) {
      mapping[field.key] = hit.index;
      used.add(hit.index);
    }
  }
  return mapping;
}

function ErrorsTable({ errors }: { errors: ImportRowError[] }) {
  if (errors.length === 0) return null;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>الصف</th>
            <th>الحقل</th>
            <th>السبب</th>
          </tr>
        </thead>
        <tbody>
          {errors.map((e, i) => (
            <tr key={i}>
              <td>{e.row}</td>
              <td>{e.field}</td>
              <td>{e.message}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ImportExportPage() {
  const { user } = useAuth();
  const { hasPerm, loading: permLoading } = usePermissions();
  const canCreate = hasPerm("import_export:create");
  void user;

  // شاشتان تحت نفس القائمة: الاستيراد العام، واستيراد الأرصدة الافتتاحية
  // (له معاينة إلزامية وحفظ «الكل أو لا شيء»). تبويب واحد بدل تكرار نفس
  // منطق الرفع/المطابقة في صفحتين.
  const [view, setView] = useState<"general" | "opening">("general");

  // زر «استيراد Excel» في شاشتي الفواتير يفتح الشاشة على كيانه مباشرة.
  const [entityKey, setEntityKey] = useState(
    () => new URLSearchParams(window.location.search).get("entity") || "products",
  );
  const [file, setFile] = useState<File | null>(null);
  const [columns, setColumns] = useState<ImportColumn[]>([]);
  const [totalRows, setTotalRows] = useState(0);
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const entitiesLoad = useLoad(() => importExportApi.entities(), []);
  const entities = entitiesLoad.data?.entities ?? [];
  const entity = entities.find((e) => e.key === entityKey);

  function resetAfterEntity() {
    setFile(null);
    setColumns([]);
    setTotalRows(0);
    setMapping({});
    setPreview(null);
    setResult(null);
    setError(null);
  }

  async function handleUpload(f: File) {
    if (!entity) return;
    setError(null);
    setPreview(null);
    setResult(null);
    setBusy(true);
    try {
      const res = await importExportApi.upload(entity.key, f);
      setFile(f);
      setColumns(res.columns);
      setTotalRows(res.total_rows);
      setMapping(suggestMapping(entity, res.columns));
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر رفع الملف.");
    } finally {
      setBusy(false);
    }
  }

  async function handlePreview() {
    if (!entity || !file) return;
    setError(null);
    setBusy(true);
    try {
      const res = await importExportApi.preview(entity.key, file, mapping);
      setPreview(res);
      setResult(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّرت المعاينة.");
    } finally {
      setBusy(false);
    }
  }

  async function handleImport() {
    if (!entity || !file) return;
    if (!window.confirm("تأكيد استيراد الصفوف الصالحة؟ الصفوف الفاسدة ستُتخطَّى.")) return;
    setError(null);
    setBusy(true);
    try {
      const res = await importExportApi.run(entity.key, file, mapping);
      setResult(res);
      setPreview(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الاستيراد.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDownload(kind: "export" | "template") {
    if (!entity) return;
    setError(null);
    try {
      if (kind === "export") await importExportApi.export(entity.key);
      else await importExportApi.template(entity.key);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر التنزيل.");
    }
  }

  if (entitiesLoad.loading) return <Loading />;
  if (entitiesLoad.error)
    return <ErrorBox message={entitiesLoad.error} />;

  // شاشتان تحت نفس القائمة: الاستيراد العام، واستيراد الأرصدة الافتتاحية
  // (له معاينة إلزامية وحفظ «الكل أو لا شيء»). تبويب واحد بدل تكرار نفس
  // منطق الرفع/المطابقة في صفحتين.
  const tabs = (
    <div className="row" style={{ marginBottom: "0.75rem" }}>
      <Button
        variant={view === "general" ? "primary" : "secondary"}
        type="button"
        onClick={() => setView("general")}
      >
        استيراد وتصدير عام
      </Button>
      <Button
        variant={view === "opening" ? "primary" : "secondary"}
        type="button"
        onClick={() => setView("opening")}
      >
        أرصدة افتتاحية
      </Button>
    </div>
  );

  if (view === "opening") {
    return (
      <div>
        {tabs}
        <OpeningBalances />
      </div>
    );
  }

  return (
    <div>
      {tabs}
      <PageHeader
        title="استيراد وتصدير Excel"
        subtitle="ارفع ملف Excel وطابِق الأعمدة التي تحتاجها فقط — الأعمدة الزيادة تُتجاهل، وكل صف فاسد يُدرَج في تقرير الأخطاء برقمه."
      />
      <ErrorBox message={error} />

      <Card title="1 — اختر البيانات">
        <div className="row">
          <label className="field">
            <span>الكيان</span>
            <select
              value={entityKey}
              onChange={(e) => {
                setEntityKey(e.target.value);
                resetAfterEntity();
              }}
            >
              {entities.map((e) => (
                <option key={e.key} value={e.key}>
                  {e.label_ar}
                </option>
              ))}
            </select>
          </label>
          <div className="field">
            <span>تصدير وقوالب</span>
            <div style={{ display: "flex", gap: "0.5rem" }}>
              <Button variant="secondary" type="button" onClick={() => handleDownload("export")}
              >
                تصدير البيانات الحالية
              </Button>
              <Button variant="secondary" type="button" onClick={() => handleDownload("template")}
              >
                تنزيل قالب فارغ
              </Button>
            </div>
          </div>
        </div>
      </Card>

      {canCreate && entity && (
        <>
          <Card title="2 — ارفع ملف Excel">
            <p className="muted">
              ملف ‎.xlsx فقط، حتى 10MB و5000 صف. الصف الأول في الملف هو صف
              العناوين.
            </p>
            <input
              type="file"
              accept=".xlsx"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void handleUpload(f);
              }}
            />
            {busy && <Loading label="جارٍ المعالجة…" />}
            {file && (
              <p className="muted">
                الملف: {file.name} — {totalRows} صف بيانات — {columns.length}{" "}
                عمودًا مكتشفًا.
              </p>
            )}
          </Card>

          {columns.length > 0 && (
            <Card title="3 — طابِق الأعمدة (مثل أودو)">
              <p className="muted">
                لكل حقل اختر عمودًا من الملف أو «تجاهل». الأعمدة غير
                المطابَقة لا تُقرأ أصلًا — ملف من 10 أعمدة بمطابقة 5 يُعامَل
                كأنه 5 أعمدة فقط.
              </p>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الحقل في النظام</th>
                      <th>عمود الملف</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entity.fields.map((f) => (
                      <tr key={f.key}>
                        <td>
                          {f.label_ar}
                          {f.required && (
                            <span className="badge badge-danger"> مطلوب</span>
                          )}
                        </td>
                        <td>
                          <select
                            value={
                              mapping[f.key] === undefined
                                ? ""
                                : String(mapping[f.key])
                            }
                            onChange={(e) => {
                              const v = e.target.value;
                              setMapping((m) => {
                                const next = { ...m };
                                if (v === "") delete next[f.key];
                                else {
                                  const column = Number(v);
                                  // إزالة العمود من أي حقل آخر اختاره من قبل.
                                  for (const key of Object.keys(next)) {
                                    if (next[key] === column) delete next[key];
                                  }
                                  next[f.key] = column;
                                }
                                return next;
                              });
                              setPreview(null);
                              setResult(null);
                            }}
                          >
                            <option value="">— تجاهل —</option>
                            {columns.map((c) => (
                              <option key={c.index} value={String(c.index)}>
                                {c.header}
                              </option>
                            ))}
                          </select>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem" }}>
                <Button variant="secondary" type="button" onClick={() => void handlePreview()}
                  disabled={busy}
                >
                  معاينة قبل الاستيراد
                </Button>
                <Button variant="primary" type="button" onClick={() => void handleImport()}
                  disabled={busy}
                >
                  استيراد الصفوف الصالحة
                </Button>
              </div>
            </Card>
          )}

          {preview && (
            <Card title="المعاينة">
              <p>
                إجمالي الصفوف: {preview.total_rows} — صالحة:{" "}
                {preview.valid_rows} — فاسدة: {preview.invalid_rows}
                {preview.valid_invoices != null &&
                  ` — ستُنشأ ${preview.valid_invoices} فاتورة مسودة (تجميع بمرجع الفاتورة)`}
              </p>
              {preview.preview.length > 0 && (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الصف</th>
                        {Object.keys(preview.preview[0].values).map((k) => (
                          <th key={k}>{k}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {preview.preview.map((r) => (
                        <tr key={r.row_no}>
                          <td>{r.row_no}</td>
                          {Object.values(r.values).map((v, i) => (
                            <td key={i}>{v}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {preview.errors.length > 0 && (
                <>
                  <h4>أخطاء الصفوف (أول 50)</h4>
                  <ErrorsTable errors={preview.errors} />
                </>
              )}
            </Card>
          )}

          {result && (
            <Card title="نتيجة الاستيراد">
              <p>
                تم إنشاء: {result.created}
                {result.created_rows != null && result.created_rows !== result.created
                  ? ` فاتورة مسودة من ${result.created_rows} صف بند`
                  : ""}{" "}
                — تم تخطّيه: {result.skipped} صف
              </p>
              {result.errors.length > 0 && (
                <>
                  <h4>الصفوف المتخطاة وأسبابها</h4>
                  <ErrorsTable errors={result.errors} />
                </>
              )}
              {result.errors.length === 0 && (
                <p className="muted">كل الصفوف استُورِدت بنجاح.</p>
              )}
            </Card>
          )}
        </>
      )}

      {permLoading && <Loading label="جارٍ التحقق من الصلاحيات…" />}
      {!permLoading && !canCreate && (
        <Card title="الاستيراد">
          <Notice tone="warning">
            ليس لديك صلاحية الاستيراد — يمكنك التصدير وتنزيل القوالب فقط.
          </Notice>
        </Card>
      )}
    </div>
  );
}
