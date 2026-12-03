import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { apiGet, apiPost } from "../api";
import { usePermissions } from "../permissions";

export function PageHeader({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div className="page-header">
      <h1>{title}</h1>
      {subtitle && <p className="muted">{subtitle}</p>}
    </div>
  );
}

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="card">
      {title && <h2 className="card-title">{title}</h2>}
      {children}
    </section>
  );
}

export function ErrorBox({ message }: { message: string | null }) {
  if (!message) return null;
  return <div className="error-box">{message}</div>;
}

export function Loading({ label = "جارٍ التحميل…" }: { label?: string }) {
  return <div className="loading">{label}</div>;
}

export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    let alive = true;
    setLoading(true);
    loader()
      .then((d) => {
        if (alive) {
          setData(d);
          setError(null);
        }
      })
      .catch((e: unknown) => {
        if (alive) setError(e instanceof Error ? e.message : "حدث خطأ غير متوقع");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, loading, error, setData };
}

// ---------- Generic list + create form (used by stub modules) ----------

export type FieldType = "text" | "number" | "date" | "select" | "textarea";

export interface FieldDef {
  key: string;
  label: string;
  type: FieldType;
  required?: boolean;
  /** Static options for select fields. */
  options?: { value: string | number; label: string }[];
  /** API path (relative, e.g. "/partners/customers/?company=1") to load select options from. */
  optionsEndpoint?: string;
  /** Key on the option objects to show as label (default: name). */
  optionLabelKey?: string;
}

interface Row {
  id: number;
  [key: string]: unknown;
}

function displayValue(
  row: Row,
  f: FieldDef,
  optionsMap: Record<string, { value: string | number; label: string }[]>,
): string {
  const v = row[f.key];
  if (v == null || v === "") return "—";
  if (f.type === "select") {
    const opts = optionsMap[f.key] ?? f.options ?? [];
    const hit = opts.find((o) => String(o.value) === String(v));
    if (hit) return hit.label;
  }
  if (typeof v === "object") {
    const o = v as { name?: string; title?: string; label?: string };
    return o.name ?? o.title ?? o.label ?? JSON.stringify(v);
  }
  return String(v);
}

export function CrudPage({
  title,
  endpoint,
  fields,
  companyId,
  createPerm,
}: {
  title: string;
  endpoint: string; // e.g. "/services/contracts/"
  fields: FieldDef[];
  companyId: number;
  /** Hide the create form unless the user has this "module:action" permission. */
  createPerm?: string;
}) {
  const { hasPerm } = usePermissions();
  const canCreate = !createPerm || hasPerm(createPerm);
  const [rows, setRows] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState<Record<string, string>>({});
  const [optionsMap, setOptionsMap] = useState<
    Record<string, { value: string | number; label: string }[]>
  >({});

  const listUrl = `${endpoint}?company=${companyId}`;

  const load = async () => {
    setLoading(true);
    try {
      const data = await apiGet<Row[]>(listUrl);
      setRows(Array.isArray(data) ? data : []);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تحميل البيانات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // Load select options from API endpoints.
    const loadOptions = async () => {
      const map: Record<string, { value: string | number; label: string }[]> = {};
      for (const f of fields) {
        if (f.type === "select" && f.optionsEndpoint) {
          try {
            const rawUrl = f.optionsEndpoint;
            const url = rawUrl.includes("company=")
              ? rawUrl.replace(/company=\d+/, `company=${companyId}`)
              : `${rawUrl}${rawUrl.includes("?") ? "&" : "?"}company=${companyId}`;
            const items = await apiGet<Row[]>(url);
            map[f.key] = (Array.isArray(items) ? items : []).map((it) => ({
              value: it.id,
              label: String(
                it[f.optionLabelKey ?? "name"] ?? it.title ?? it.id,
              ),
            }));
          } catch {
            map[f.key] = [];
          }
        }
      }
      setOptionsMap(map);
    };
    void loadOptions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listUrl]);

  const setField = (key: string, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = { company: companyId };
      for (const f of fields) {
        const raw = form[f.key];
        if (raw == null || raw === "") continue;
        if (f.type === "number") body[f.key] = Number(raw);
        else if (f.type === "select" && f.optionsEndpoint) body[f.key] = Number(raw);
        else if (raw === "true" || raw === "false") body[f.key] = raw === "true";
        else body[f.key] = raw;
      }
      await apiPost<Row>(endpoint, body);
      setForm({});
      await load();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title={title} />
      <ErrorBox message={error} />
      {canCreate && (
        <Card title="إضافة جديد">
          <form className="form-grid" onSubmit={submit}>
          {fields.map((f) => (
            <label key={f.key} className="field">
              <span>{f.label}</span>
              {f.type === "select" ? (
                <select
                  value={form[f.key] ?? ""}
                  onChange={(e) => setField(f.key, e.target.value)}
                  required={f.required}
                >
                  <option value="">— اختر —</option>
                  {(optionsMap[f.key] ?? f.options ?? []).map((o) => (
                    <option key={String(o.value)} value={String(o.value)}>
                      {o.label}
                    </option>
                  ))}
                </select>
              ) : f.type === "textarea" ? (
                <textarea
                  value={form[f.key] ?? ""}
                  onChange={(e) => setField(f.key, e.target.value)}
                  required={f.required}
                  rows={3}
                />
              ) : (
                <input
                  type={f.type}
                  value={form[f.key] ?? ""}
                  onChange={(e) => setField(f.key, e.target.value)}
                  required={f.required}
                  step={f.type === "number" ? "0.01" : undefined}
                />
              )}
            </label>
          ))}
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "حفظ"}
            </button>
          </div>
        </form>
        <ErrorBox message={formError} />
        </Card>
      )}

      <Card title="القائمة">
        {loading ? (
          <Loading />
        ) : rows.length === 0 ? (
          <p className="muted">لا توجد بيانات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  {fields.map((f) => (
                    <th key={f.key}>{f.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>{r.id}</td>
                    {fields.map((f) => (
                      <td key={f.key}>{displayValue(r, f, optionsMap)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
