// استيراد الأرصدة الافتتاحية من Excel — شاشة مستقلة داخل «استيراد وتصدير».
//
// التدفق: نوع الأرصدة ← تنزيل قالب عربي جاهز ← رفع الملف ← مطابقة الأعمدة
// ← معاينة إلزامية بحالة كل سطر (صحيح/تحذير/خطأ) ← تنزيل ملف الأخطاء إن وجد
// ← حفظ «الكل أو لا شيء» بعد تأكيد صريح. لا حفظ بلا معاينة، ولا حفظ جزئي.
import { useState } from "react";
import {
  openingImportApi,
  type ImportColumn,
  type OpeningImportEntity,
  type OpeningImportResult,
  type OpeningPreview,
  type OpeningRowStatus,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, Notice, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { suggestMapping } from "./ImportExport";

const STATUS_LABEL: Record<OpeningRowStatus, string> = {
  ok: "صحيح",
  warning: "تحذير",
  error: "خطأ",
};

const STATUS_CLASS: Record<OpeningRowStatus, string> = {
  ok: "badge badge-success",
  warning: "badge badge-warning",
  error: "badge badge-danger",
};

export default function OpeningBalances() {
  const { hasPerm, loading: permLoading } = usePermissions();
  const canCreate = hasPerm("import_export:create");

  const entitiesLoad = useLoad(() => openingImportApi.entities(), []);
  const entities: OpeningImportEntity[] = entitiesLoad.data?.entities ?? [];
  const [entityKey, setEntityKey] = useState("customer_opening_balances");
  const entity = entities.find((e) => e.key === entityKey);

  const [file, setFile] = useState<File | null>(null);
  const [columns, setColumns] = useState<ImportColumn[]>([]);
  const [totalRows, setTotalRows] = useState(0);
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [preview, setPreview] = useState<OpeningPreview | null>(null);
  const [result, setResult] = useState<OpeningImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function reset() {
    setFile(null);
    setColumns([]);
    setTotalRows(0);
    setMapping({});
    setPreview(null);
    setResult(null);
    setError(null);
  }

  // قراءة الأعمدة تحتاج الخادم (xlsx): نرفع الملف لاكتشاف أعمدته ثم
  // نقترح المطابقة من عناوين الحقول، ويعدّلها المستخدم قبل المعاينة.
  async function handleFile(f: File) {
    setError(null);
    setPreview(null);
    setResult(null);
    setFile(f);
    setColumns([]);
    setMapping({});
    setBusy(true);
    try {
      const res = await openingImportApi.upload(entityKey, f);
      setColumns(res.columns);
      setTotalRows(res.total_rows);
      if (entity) setMapping(suggestMapping(entity, res.columns));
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
      const res = await openingImportApi.preview(entityKey, file, mapping);
      setPreview(res);
      setResult(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّرت المعاينة.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSave() {
    if (!entity || !file || !preview) return;
    const ok = window.confirm(
      `تأكيد حفظ ${preview.summary.ok + preview.summary.warning} سطرًا كأرصدة افتتاحية؟ ` +
        "الحفظ يُرحّل قيودًا محاسبية ولا يمكن التراجع عنه من هذه الشاشة.",
    );
    if (!ok) return;
    setError(null);
    setBusy(true);
    try {
      const res = await openingImportApi.run(entityKey, file, mapping);
      setResult(res);
      if (res.created > 0) setPreview(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الحفظ.");
    } finally {
      setBusy(false);
    }
  }

  async function handleErrorsFile() {
    if (!entity || !file) return;
    setError(null);
    try {
      await openingImportApi.errorsFile(entityKey, file, mapping);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تنزيل ملف الأخطاء.");
    }
  }

  async function handleTemplate() {
    if (!entity) return;
    setError(null);
    try {
      await openingImportApi.template(entityKey);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تنزيل القالب.");
    }
  }

  if (entitiesLoad.loading) return <Loading />;
  if (entitiesLoad.error) return <ErrorBox message={entitiesLoad.error} />;

  const rows = preview?.rows ?? [];
  const rowsWithIssues = rows.filter((r) => r.status !== "ok").length;

  return (
    <div>
      <PageHeader
        title="استيراد أرصدة افتتاحية"
        subtitle="قالب عربي جاهز ← رفع ← معاينة كل سطر بحالته ← تصحيح ← حفظ الكل مرة واحدة. لا يُحفظ شيء قبل المعاينة والتأكيد."
      />
      <ErrorBox message={error} />

      <Card title="1 — نوع الأرصدة والقالب">
        <div className="row">
          <label className="field">
            <span>النوع</span>
            <select
              value={entityKey}
              onChange={(e) => {
                setEntityKey(e.target.value);
                reset();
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
            <span>القالب</span>
            <Button variant="secondary" type="button" onClick={() => void handleTemplate()}>
              تنزيل قالب Excel (أعمدة عربية)
            </Button>
          </div>
        </div>
        <p className="muted">
          املأ القالب كما هو ثم ارفعه. الأعمدة الزيادة تُتجاهل، والأعمدة غير
          المطابَقة لا تُقرأ أصلًا.
        </p>
      </Card>

      {canCreate && entity && (
        <>
          <Card title="2 — ارفع الملف وطابِق الأعمدة">
            <input
              type="file"
              accept=".xlsx"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void handleFile(f);
              }}
            />
            {busy && <Loading label="جارٍ المعالجة…" />}
            {file && (
              <p className="muted">
                الملف: {file.name}
                {totalRows > 0 ? ` — ${totalRows} صف` : ""}
                {columns.length > 0 ? ` — ${columns.length} عمودًا` : ""}
              </p>
            )}
            <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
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
                        {f.required && <span className="badge badge-danger"> مطلوب</span>}
                      </td>
                      <td>
                        <select
                          value={mapping[f.key] === undefined ? "" : String(mapping[f.key])}
                          onChange={(e) => {
                            const v = e.target.value;
                            setMapping((m) => {
                              const next = { ...m };
                              if (v === "") delete next[f.key];
                              else {
                                const column = Number(v);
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
              <Button variant="secondary" type="button" onClick={() => void handlePreview()} disabled={busy}>
                معاينة (إلزامية قبل الحفظ)
              </Button>
            </div>
          </Card>

          {preview && (
            <Card title="3 — المعاينة: حالة كل سطر">
              {preview.blocking && <Notice tone="warning">{preview.blocking}</Notice>}
              <p>
                إجمالي السطور: {preview.summary.total} — صحيح: {preview.summary.ok} — تحذير:{" "}
                {preview.summary.warning} — خطأ: {preview.summary.error}
                {preview.branch ? ` — الفرع: ${preview.branch}` : ""}
              </p>
              {preview.balancing && (
                <Notice tone="warning">
                  {preview.balancing.note_ar} المبلغ {preview.balancing.amount} على{" "}
                  {preview.balancing.side === "credit" ? "دائن" : "مدين"} — يُضاف تلقائيًا لأن القيد
                  الافتتاحي يجب أن يتوازن.
                </Notice>
              )}
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>السطر</th>
                      <th>الحالة</th>
                      <th>الرسالة (العمود)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.row_no}>
                        <td>{r.row_no}</td>
                        <td>
                          <span className={STATUS_CLASS[r.status]}>{STATUS_LABEL[r.status]}</span>
                        </td>
                        <td>
                          {r.messages.length === 0
                            ? "—"
                            : r.messages.map((m, i) => (
                                <div key={i}>
                                  {m.column ? <strong>{m.column}: </strong> : null}
                                  {m.message}
                                </div>
                              ))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem" }}>
                {rowsWithIssues > 0 && (
                  <Button variant="secondary" type="button" onClick={() => void handleErrorsFile()}>
                    تنزيل ملف الأخطاء (يُصحَّح ويُعاد رفعه)
                  </Button>
                )}
                <Button
                  variant="primary"
                  type="button"
                  onClick={() => void handleSave()}
                  disabled={busy || !preview.can_import}
                >
                  حفظ كل السطور الصحيحة
                </Button>
              </div>
              {!preview.can_import && (
                <p className="muted">
                  الحفظ معطّل: صلّح السطور التي فيها خطأ (أو نزّل ملف الأخطاء) ثم أعد الرفع — لا يُحفظ
                  جزء من الملف.
                </p>
              )}
            </Card>
          )}

          {result && (
            <Card title="نتيجة الحفظ">
              {result.created > 0 ? (
                <Notice tone="warning">
                  تم حفظ {result.created} سطرًا كأرصدة افتتاحية، ورُحّل القيد/القيود المحاسبية عبر خدمات
                  النظام.
                </Notice>
              ) : (
                <Notice tone="warning">
                  لم يُحفظ شيء — تراجع الحفظ كله (rollback). راجع الرسالة أدناه.
                </Notice>
              )}
              {result.errors.length > 0 && (
                <ul>
                  {result.errors.map((e, i) => (
                    <li key={i}>
                      {e.row ? `سطر ${e.row}: ` : ""}
                      {e.message}
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
        </>
      )}

      {permLoading && <Loading label="جارٍ التحقق من الصلاحيات…" />}
      {!permLoading && !canCreate && (
        <Card title="الاستيراد">
          <Notice tone="warning">
            ليس لديك صلاحية استيراد الأرصدة الافتتاحية — تحتاج import_export:create مع صلاحية إنشاء
            الموديول الذي تملكه البيانات (شركاء/حسابات/مخزون).
          </Notice>
        </Card>
      )}
    </div>
  );
}
