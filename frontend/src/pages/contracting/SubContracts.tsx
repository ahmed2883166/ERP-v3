import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { inputValue, readInput } from "../commercial";
import {
  contractingApi,
  fmtMoney,
  type BoqItem,
  type SubcontractorContract,
  type SubcontractorContractLine,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import {
  CONTRACT_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
  useRowFilter,
} from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";

interface LineDraft {
  boq_item: string;
  description: string;
  unit: string;
  quantity: number;
  unit_price: number;
}

const EMPTY_LINE: LineDraft = {
  boq_item: "",
  description: "",
  unit: "م",
  quantity: 1,
  unit_price: 0,
};

interface ContractForm {
  subcontractor: string;
  project: string;
  number: string;
  display_number?: string;
  title: string;
  amount: string;
  retention_rate: string;
  start_date: string;
  end_date: string;
  status: string;
}

const EMPTY_FORM: ContractForm = {
  subcontractor: "",
  project: "",
  number: "",
  title: "",
  amount: "",
  retention_rate: "5",
  start_date: today(),
  end_date: "",
  status: "DRAFT",
};

function lineTotal(l: LineDraft): number {
  return Number(l.quantity || 0) * Number(l.unit_price || 0);
}

export default function SubContractsPage() {
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canEdit = hasPerm("contracting:edit");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, projects, subcontractors } = useContractingLookups();
  // شاشتان: قائمة عقود مقاولي الباطن ومسار الإنشاء (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/contracting/sub-contracts/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<SubcontractorContract | null>(null);
  const [form, setForm] = useState<ContractForm>(EMPTY_FORM);
  const [lines, setLines] = useState<LineDraft[]>([EMPTY_LINE]);
  const [projectFilter, setProjectFilter] = useState("");

  const list = useLoad<SubcontractorContract[]>(
    () =>
      contractingApi.subContracts.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const boqItems = useLoad<BoqItem[]>(
    () =>
      form.project
        ? contractingApi.boqItems.list(companyId ?? 0, { project: Number(form.project) })
        : Promise.resolve([] as BoqItem[]),
    [companyId, form.project],
  );

  const refresh = async () => {
    list.setData(
      await contractingApi.subContracts.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    );
  };

  const setF = <K extends keyof ContractForm>(key: K, value: ContractForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const setLine = (i: number, patch: Partial<LineDraft>) =>
    setLines(lines.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const pickBoq = (i: number, boqId: string) => {
    const item = (boqItems.data ?? []).find((b) => String(b.id) === boqId);
    setLine(i, {
      boq_item: boqId,
      description: item ? `${item.code} — ${item.description}` : lines[i].description,
      unit: item ? item.unit : lines[i].unit,
      unit_price: item ? Number(item.unit_price) : lines[i].unit_price,
    });
  };

  const linesTotal = lines.reduce((s, l) => s + lineTotal(l), 0);

  const startCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setLines([EMPTY_LINE]);
    setFormError(null);
  };

  const startEdit = (c: SubcontractorContract) => {
    setEditing(c);
    setForm({
      subcontractor: String(c.subcontractor),
      project: String(c.project),
      number: c.number,
      title: c.title,
      amount: String(c.amount ?? 0),
      retention_rate: String(c.retention_rate ?? 5),
      start_date: c.start_date ?? "",
      end_date: c.end_date ?? "",
      status: c.status ?? "DRAFT",
    });
    setLines(
      (c.lines ?? []).length > 0
        ? (c.lines ?? []).map((l: SubcontractorContractLine) => ({
            boq_item: l.boq_item ? String(l.boq_item) : "",
            description: l.description,
            unit: l.unit,
            quantity: Number(l.quantity ?? 0),
            unit_price: Number(l.unit_price ?? 0),
          }))
        : [EMPTY_LINE],
    );
    setFormError(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      for (let i = 0; i < lines.length; i += 1) {
        const l = lines[i];
        if (!l.description.trim()) continue;
        if (!Number.isFinite(l.quantity) || l.quantity <= 0) {
          setFormError(`السطر ${i + 1}: أدخل كمية أكبر من صفر.`);
          setSaving(false);
          return;
        }
        if (!Number.isFinite(l.unit_price) || l.unit_price < 0) {
          setFormError(`السطر ${i + 1}: أدخل سعرًا صحيحًا.`);
          setSaving(false);
          return;
        }
      }
      const payloadLines = lines
        .filter((l) => l.description.trim() !== "")
        .map((l) => ({
          boq_item: l.boq_item ? Number(l.boq_item) : null,
          description: l.description,
          unit: l.unit || "م",
          quantity: Number(l.quantity || 0),
          unit_price: Number(l.unit_price || 0),
        }));
      const body = {
        subcontractor: Number(form.subcontractor),
        project: Number(form.project),
        title: form.title,
        amount: Number(form.amount || linesTotal),
        retention_rate: Number(form.retention_rate || 0),
        start_date: form.start_date || null,
        end_date: form.end_date || null,
        status: form.status,
        lines: payloadLines,
      };
      if (editing) await contractingApi.subContracts.update(editing.id, body);
      else await contractingApi.subContracts.create(body);
      setForm(EMPTY_FORM);
      setLines([EMPTY_LINE]);
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/sub-contracts");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ العقد");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (c: SubcontractorContract) => {
    if (!window.confirm(`حذف العقد ${c.display_number ?? c.number} — ${c.title}؟`)) return;
    try {
      await contractingApi.subContracts.remove(c.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف العقد");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "عقد مقاول باطن جديد" : "عقود مقاولي الباطن"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "عقود مقاولي الباطن — البنود والمبالغ والمستحق المتبقي"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/sub-contracts">← رجوع للقائمة</Link>
        </div>
      )}

      {(isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل العقد ${editing.display_number ?? editing.number}` : "بيانات العقد"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>مقاول الباطن *</span>
              <select value={form.subcontractor} onChange={(e) => setF("subcontractor", e.target.value)} required>
                <option value="">— اختر مقاول الباطن —</option>
                {(subcontractors.data ?? []).map((s) => (
                  <option key={s.id} value={String(s.id)}>{s.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المشروع *</span>
              <select value={form.project} onChange={(e) => setF("project", e.target.value)} required>
                <option value="">— اختر المشروع —</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>رقم العقد</span>
              <input value={editing ? editing.display_number ?? editing.number : "يُرقَّم عند تفعيل العقد"} readOnly disabled />
            </label>
            <label className="field">
              <span>عنوان العقد *</span>
              <input value={form.title} onChange={(e) => setF("title", e.target.value)} required />
            </label>
            <label className="field">
              <span>قيمة العقد (فارغ = مجموع البنود)</span>
              <input type="number" step="0.01" min="0" value={form.amount} onChange={(e) => setF("amount", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة محجوز الضمان %</span>
              <input type="number" step="0.01" min="0" max="100" value={form.retention_rate} onChange={(e) => setF("retention_rate", e.target.value)} />
            </label>
            <label className="field">
              <span>تاريخ البداية</span>
              <DateInput value={form.start_date} onChange={(v) => setF("start_date", v)} />
            </label>
            <label className="field">
              <span>تاريخ النهاية</span>
              <DateInput value={form.end_date} onChange={(v) => setF("end_date", v)} />
            </label>
            <label className="field">
              <span>الحالة *</span>
              <select value={form.status} onChange={(e) => setF("status", e.target.value)}>
                {Object.entries(CONTRACT_STATUS_AR).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ العقد"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/sub-contracts">رجوع للقائمة</Link>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={startCreate}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>

          <h3 className="card-subtitle">بنود العقد</h3>
          <div>
            {lines.map((l, i) => (
              <div key={i} className="line-row">
                <select value={l.boq_item} onChange={(e) => pickBoq(i, e.target.value)}>
                  <option value="">— بند مقايسة (اختياري) —</option>
                  {(boqItems.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.code} — {b.description}
                    </option>
                  ))}
                </select>
                <input
                  placeholder="البيان"
                  value={l.description}
                  onChange={(e) => setLine(i, { description: e.target.value })}
                />
                <input
                  placeholder="الوحدة"
                  value={l.unit}
                  onChange={(e) => setLine(i, { unit: e.target.value })}
                />
                <input
                  type="number"
                  min="0"
                  step="0.001"
                  placeholder="الكمية"
                  value={inputValue(l.quantity)}
                  onChange={(e) => setLine(i, { quantity: readInput(e.target.value) })}
                />
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  placeholder="سعر الوحدة"
                  value={inputValue(l.unit_price)}
                  onChange={(e) => setLine(i, { unit_price: readInput(e.target.value) })}
                />
                <span className="line-total">{fmtMoney(lineTotal(l))}</span>
                <Button variant="outline-secondary" size="sm" type="button" onClick={() => setLines(lines.filter((_, idx) => idx !== i))}
                  disabled={lines.length === 1}
                >
                  حذف
                </Button>
              </div>
            ))}
            <Button variant="outline-secondary" type="button" onClick={() => setLines([...lines, EMPTY_LINE])}
            >
              + إضافة سطر
            </Button>
            <div className="total-bar">
              إجمالي البنود: <strong>{fmtMoney(linesTotal)}</strong>
            </div>
          </div>
          <ErrorBox message={formError} />
          {editing && editing.status !== "DRAFT" && (
            <p className="muted small">العقد ليس مسودة — لا يمكن تعديل بنوده من الخادم.</p>
          )}
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/contracting/sub-contracts/new">+ عقد مقاول باطن جديد</CreateLink>
        </div>
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); void refresh(); }}>
          <label className="field">
            <span>المشروع</span>
            <select value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)}>
              <option value="">— كل المشاريع —</option>
              {(projects.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>{p.name}</option>
              ))}
            </select>
          </label>
        </form>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم العقد أو المقاول…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : filtered.length === 0 ? (
          <EmptyState
            title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد عقود مقاولي باطن بعد."}
          />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الرقم", render: (c) => c.display_number ?? c.number },
                       { key: "c2", header: "العنوان", render: (c) => c.title },
                       { key: "c3", header: "مقاول الباطن", render: (c) => c.subcontractor_name ?? "—" },
                       {
                key: "c6",
                header: "المستحق المتبقي",
                numeric: true,
                render: (c) => fmtMoney(c.outstanding),
              },
                       {
                key: "c7",
                header: "الحالة",
                render: (c) => <StatusPill status={c.status} labels={CONTRACT_STATUS_AR} />,
              },
                       {
                key: "actions",
                header: "إجراءات",
                render: (c) => (
                  <RowActions
                    primary={
                      canEdit ? (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(c)}>
                          تعديل
                        </Button>
                      ) : null
                    }
                  >
                    {canDelete && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(c)}>
                        حذف
                      </Button>
                    )}
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === c.id ? null : c.id)}
                    >
                      {expandedId === c.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
                     ]}
            rows={filtered}
        renderDetailRow={(c) =>
          expandedId === c.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>المشروع: <strong>{c.project_name ?? "—"}</strong></span>
            <span>القيمة: <strong>{fmtMoney(c.amount)}</strong></span>
          </div>
          ) : null
        }
            rowKey={(c) => c.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
