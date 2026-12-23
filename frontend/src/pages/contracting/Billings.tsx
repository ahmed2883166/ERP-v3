import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { inputValue, readInput } from "../commercial";
import {
  apiGet,
  contractingApi,
  fmtMoney,
  type BillingCollection,
  type BoqItem,
  type ContractingAdjustmentItem,
  type ProgressBilling,
  type RetentionRelease,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import {
  BILLING_STATUS_AR,
  POSTED_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
  useRowFilter,
} from "./shared";
import { DateInput } from "../../components/DateInput";
import { DocumentHistoryPanel } from "../../components/DocumentHistory";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";

interface BillingLineDraft {
  boq_item: string;
  executed_quantity: number;
  unit_price: number;
}

const EMPTY_LINE: BillingLineDraft = { boq_item: "", executed_quantity: 1, unit_price: 0 };

export default function BillingsPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("contracting:create");
  const canDelete = hasPerm("contracting:delete");
  const canPost = hasPerm("contracting:post");
  const canApprove = hasPerm("contracting:approve");
  const canReverse = hasPerm("contracting:reverse");
  const { companyId, projects, contracts, branches, treasury } = useContractingLookups();
  // شاشتان: قائمة المستخلصات ومسار الإنشاء (التفاصيل والتحصيل في القائمة).
  const isNew = Boolean(useMatch("/contracting/billings/new"));
  const navigate = useNavigate();

  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [selected, setSelected] = useState<ProgressBilling | null>(null);
  const [projectFilter, setProjectFilter] = useState("");

  // Create form
  const [project, setProject] = useState("");
  const [contract, setContract] = useState("");
  const [billingDate, setBillingDate] = useState(today());
  const [retentionRate, setRetentionRate] = useState("5");
  const [taxRate, setTaxRate] = useState("0");
  // نوع المستخلص: بوابة إنهاء العقد تشترط مستخلصًا ختاميًا معتمدًا، وكان
  // الحقل غير موجود في الشاشة ولا في السيريالايزر فبقي PARTIAL دائمًا.
  const [kind, setKind] = useState<"PARTIAL" | "FINAL">("PARTIAL");
  const [lines, setLines] = useState<BillingLineDraft[]>([EMPTY_LINE]);
  const [adjItems, setAdjItems] = useState<ContractingAdjustmentItem[]>([]);
  const [adjSelected, setAdjSelected] = useState<Record<number, string>>({});
  const projectClient = (projects.data ?? []).find((p) => String(p.id) === project)?.client;
  useEffect(() => {
    if (!companyId || !projectClient) { setAdjItems([]); setAdjSelected({}); return; }
    apiGet<ContractingAdjustmentItem[]>(`/contracting/invoice-adjustment-items/?company=${companyId}&customer=${projectClient}`)
      .then((rows) => {
        const active = (Array.isArray(rows) ? rows : []).filter((r) => r.is_active);
        setAdjItems(active);
        setAdjSelected(Object.fromEntries(active.filter((r) => r.apply_by_default).map((r) => [r.id, ""])));
      })
      .catch(() => setAdjItems([]));
  }, [companyId, projectClient]);

  // Collect form
  // فرع التحصيل يبدأ بفرع الترويسة بدل حقل فارغ (بند ٩٩).
  const [collectBranch, setCollectBranch] = useState(() => resolveDefaultBranch());
  const [collectTreasury, setCollectTreasury] = useState("");
  const [collectDate, setCollectDate] = useState(today());
  const [collectAmount, setCollectAmount] = useState("");
  const [collectNotes, setCollectNotes] = useState("");

  // Release form
  const [releaseAmount, setReleaseAmount] = useState("");
  const [releaseDate, setReleaseDate] = useState(today());

  const list = useLoad<ProgressBilling[]>(
    () =>
      contractingApi.billings.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  )
  const { search, setSearch, filtered } = useRowFilter(list.data ?? [], (b) => [
    b.display_number,
    b.number,
    b.project_name,
  ]);;

  const boqItems = useLoad<BoqItem[]>(
    () =>
      project
        ? contractingApi.boqItems.list(companyId ?? 0, { project: Number(project) })
        : Promise.resolve([] as BoqItem[]),
    [companyId, project],
  );

  const collections = useLoad<BillingCollection[]>(
    () =>
      selected
        ? contractingApi.billingCollections.list(companyId ?? 0, { billing: selected.id })
        : Promise.resolve([] as BillingCollection[]),
    [selected?.id, companyId],
  );

  const releases = useLoad<RetentionRelease[]>(
    () =>
      selected
        ? contractingApi.retentionReleases.list(companyId ?? 0, { billing: selected.id })
        : Promise.resolve([] as RetentionRelease[]),
    [selected?.id, companyId],
  );

  const refresh = async () => {
    const fresh = await contractingApi.billings.list(companyId ?? 0, {
      project: projectFilter ? Number(projectFilter) : undefined,
    });
    list.setData(fresh);
    if (selected) {
      const hit = fresh.find((b) => b.id === selected.id);
      if (hit) setSelected(hit);
    }
  };

  const refreshDetailLists = async (billingId: number) => {
    collections.setData(
      await contractingApi.billingCollections.list(companyId ?? 0, { billing: billingId }),
    );
    releases.setData(
      await contractingApi.retentionReleases.list(companyId ?? 0, { billing: billingId }),
    );
  };

  const setLine = (i: number, patch: Partial<BillingLineDraft>) =>
    setLines(lines.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const pickBoq = (i: number, boqId: string) => {
    const item = (boqItems.data ?? []).find((b) => String(b.id) === boqId);
    setLine(i, {
      boq_item: boqId,
      unit_price: item ? Number(item.unit_price) : lines[i].unit_price,
    });
  };

  const linesGross = lines.reduce(
    (s, l) => s + Number(l.executed_quantity || 0) * Number(l.unit_price || 0),
    0,
  );

  const submitCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      for (let i = 0; i < lines.length; i += 1) {
        const l = lines[i];
        if (!l.boq_item) continue;
        if (!Number.isFinite(l.executed_quantity) || l.executed_quantity <= 0) {
          setFormError(`السطر ${i + 1}: أدخل كمية منفَّذة أكبر من صفر.`);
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
        .filter((l) => l.boq_item)
        .map((l) => ({
          boq_item: Number(l.boq_item),
          executed_quantity: Number(l.executed_quantity || 0),
          unit_price: Number(l.unit_price || 0),
        }));
      if (payloadLines.length === 0) throw new Error("أضف سطرًا واحدًا على الأقل من بنود المقايسة.");
      await contractingApi.billings.create({
        project: Number(project),
        contract: contract ? Number(contract) : null,
        billing_date: billingDate,
        retention_rate: Number(retentionRate || 0),
        tax_rate: Number(taxRate || 0),
        kind,
        lines: payloadLines,
        adjustments: Object.entries(adjSelected).map(([item, amount]) => ({
          item: Number(item),
          ...(amount !== "" ? { amount: Number(amount) } : {}),
        })),
      });
      setProject("");
      setContract("");
      setBillingDate(today());
      setRetentionRate("5");
      setTaxRate("0");
      setLines([EMPTY_LINE]);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/billings");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المستخلص");
    } finally {
      setSaving(false);
    }
  };

  const act = async (b: ProgressBilling, action: "submit" | "approve" | "reverse") => {
    setError(null);
    setBusyId(b.id);
    setBusyAction(action);
    try {
      if (action === "submit") await contractingApi.billings.submit(b.id);
      else if (action === "approve") await contractingApi.billings.approve(b.id);
      else await contractingApi.billings.reverse(b.id);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const remove = async (b: ProgressBilling) => {
    if (!window.confirm(`حذف المستخلص ${b.display_number ?? b.number}؟`)) return;
    try {
      await contractingApi.billings.remove(b.id);
      if (selected?.id === b.id) setSelected(null);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف المستخلص");
    }
  };

  const submitCollect = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    setError(null);
    setBusyId(selected.id);
    setBusyAction("collect");
    try {
      await contractingApi.billings.collect(selected.id, {
        branch: Number(collectBranch),
        treasury_account: Number(collectTreasury),
        collection_date: collectDate,
        amount: Number(collectAmount),
        notes: collectNotes || "",
      });
      setCollectAmount("");
      setCollectNotes("");
      await refresh();
      await refreshDetailLists(selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل التحصيل");
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const submitRelease = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    setError(null);
    setBusyId(selected.id);
    setBusyAction("release");
    try {
      await contractingApi.billings.release(selected.id, {
        amount: Number(releaseAmount),
        release_date: releaseDate,
      });
      setReleaseAmount("");
      await refresh();
      await refreshDetailLists(selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الإفراج عن المحجوز");
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const reverseCollection = async (c: BillingCollection) => {
    if (!window.confirm(`عكس التحصيل ${c.display_number ?? c.number ?? c.id}؟`)) return;
    try {
      await contractingApi.billingCollections.reverse(c.id);
      if (selected) {
        await refresh();
        await refreshDetailLists(selected.id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر عكس التحصيل");
    }
  };

  const reverseRelease = async (r: RetentionRelease) => {
    if (!window.confirm(`عكس الإفراج عن المحجوز ${fmtMoney(r.amount)}؟`)) return;
    try {
      await contractingApi.retentionReleases.reverse(r.id);
      if (selected) {
        await refresh();
        await refreshDetailLists(selected.id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر عكس الإفراج");
    }
  };

  const busy = (id: number, action: string) => busyId === id && busyAction === action;
  const projectContracts = (contracts.data ?? []).filter(
    (c) => !project || c.project === Number(project),
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "مستخلص جديد" : "المستخلصات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مستخلصات الأعمال — التقديم والاعتماد والتحصيل والإفراج عن محجوز الضمان"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/billings">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />

      {isNew && canCreate && (
        <Card title="بيانات المستخلص">
          <form className="form-grid" onSubmit={submitCreate}>
            <label className="field">
              <span>المشروع *</span>
              <select value={project} onChange={(e) => { setProject(e.target.value); setContract(""); setLines([EMPTY_LINE]); }} required>
                <option value="">— اختر المشروع —</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>العقد</span>
              <select value={contract} onChange={(e) => setContract(e.target.value)}>
                <option value="">— بدون عقد —</option>
                {projectContracts.map((c) => (
                  <option key={c.id} value={String(c.id)}>{c.display_number ?? c.number} — {c.title}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ المستخلص *</span>
              <DateInput value={billingDate} onChange={(v) => setBillingDate(v)} required />
            </label>
            <label className="field">
              <span>نسبة محجوز الضمان %</span>
              <input type="number" step="0.01" min="0" max="100" value={retentionRate} onChange={(e) => setRetentionRate(e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة ضريبة القيمة المضافة %</span>
              <input type="number" step="0.01" min="0" max="100" value={taxRate} onChange={(e) => setTaxRate(e.target.value)} />
            </label>
            <label className="field">
              <span>نوع المستخلص</span>
              <select value={kind} onChange={(e) => setKind(e.target.value === "FINAL" ? "FINAL" : "PARTIAL")}>
                <option value="PARTIAL">جزئي (تنفيذ)</option>
                <option value="FINAL">ختامي (إنهاء العقد)</option>
              </select>
              {kind === "FINAL" && (
                <small className="muted">مستخلص ختامي واحد لكل عقد، وإنهاء العقد يشترطه معتمدًا.</small>
              )}
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving || !project}>
                {saving ? "جارٍ الحفظ…" : "حفظ المستخلص"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/billings">رجوع للقائمة</Link>
            </div>
          </form>

          <h3 className="card-subtitle">سطور المستخلص — الكميات المنفَّذة</h3>
          {!project ? (
            <p className="muted">اختر المشروع أولًا لعرض بنود مقايسته.</p>
          ) : (
            <div>
              {lines.map((l, i) => (
                <div key={i} className="line-row">
                  <select value={l.boq_item} onChange={(e) => pickBoq(i, e.target.value)}>
                    <option value="">— اختر بند المقايسة —</option>
                    {(boqItems.data ?? []).map((b) => (
                      <option key={b.id} value={String(b.id)}>
                        {b.code} — {b.description} (المقايسة {Number(b.quantity)})
                      </option>
                    ))}
                  </select>
                  <input
                    type="number"
                    min="0"
                    step="0.001"
                    placeholder="الكمية المنفَّذة"
                    value={inputValue(l.executed_quantity)}
                    onChange={(e) => setLine(i, { executed_quantity: readInput(e.target.value) })}
                  />
                  <input
                    type="number"
                    min="0"
                    step="0.01"
                    placeholder="سعر الوحدة"
                    value={inputValue(l.unit_price)}
                    onChange={(e) => setLine(i, { unit_price: readInput(e.target.value) })}
                  />
                  <span className="line-total">
                    {fmtMoney(Number(l.executed_quantity || 0) * Number(l.unit_price || 0))}
                  </span>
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
                إجمالي المنفَّذ: <strong>{fmtMoney(linesGross)}</strong>
              </div>
              {adjItems.length > 0 && (
                <div>
                  <h3 className="card-subtitle">إضافات وخصومات العميل</h3>
                  {adjItems.map((item) => (
                    <div key={item.id} className="line-row">
                      <label>
                        <input
                          type="checkbox"
                          checked={item.id in adjSelected}
                          onChange={(e) => setAdjSelected((prev) => {
                            const next = { ...prev };
                            if (e.target.checked) next[item.id] = ""; else delete next[item.id];
                            return next;
                          })}
                        />{" "}
                        {item.kind === "DEDUCTION" ? "خصم" : "إضافة"}: {item.name} (
                        {item.calc_type === "PERCENT" ? `${item.value}%` : fmtMoney(item.value)})
                      </label>
                      <input
                        type="number" min="0" step="0.01" placeholder="مبلغ بديل (اختياري)"
                        disabled={!(item.id in adjSelected)}
                        value={adjSelected[item.id] ?? ""}
                        onChange={(e) => setAdjSelected((prev) => ({ ...prev, [item.id]: e.target.value }))}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          <ErrorBox message={formError} />
          <p className="muted small">
            الإجمالي والمحجوز والصافي تُحسب من السطور عند الاعتماد — لا تُدخل يدويًا.
          </p>
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/contracting/billings/new">+ مستخلص جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم المستخلص أو اسم المشروع…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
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
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : filtered.length === 0 ? (
          <EmptyState
            title={
              search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد مستخلصات بعد."
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <colgroup>
                <col className="col-code" />
                <col />
                <col className="col-date" />
                <col className="col-money" />
                <col className="col-money" />
                <col className="col-money" />
                <col className="col-status" />
                <col className="col-actions" />
              </colgroup>
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>المشروع</th>
                  <th>التاريخ</th>
                  <th className="num">الإجمالي</th>
                  <th className="num">الصافي</th>
                  <th className="num">المستحق</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((b) => (
                  <tr key={b.id} className={selected?.id === b.id ? "row-selected" : undefined}>
                    <td>{b.display_number ?? b.number}</td>
                    <td>{b.project_name ?? "—"}</td>
                    <td className="nowrap">{fmtDateDMY(b.billing_date)}</td>
                    <td className="num">{fmtMoney(b.amount)}</td>
                    {/* الخلية سطرين: الصافي في سطر، والتفصيل تحته — بدل ما
                        السطر الواحد يتقص (كان بيقص رقمًا). */}
                    <td className="num text-cell">
                      {fmtMoney(b.net_amount)}
                      <div className="muted small">
                        محجوز {fmtMoney(b.retention_amount)} · محصَّل {fmtMoney(b.collected)}
                      </div>
                    </td>
                    <td className="num">{fmtMoney(b.outstanding)}</td>
                    <td><StatusPill status={b.status} labels={BILLING_STATUS_AR} /></td>
                    <td>
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => setSelected(b)}>
                        التفاصيل
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected && (
        <Card title={`المستخلص ${selected.display_number ?? selected.number} — ${selected.project_name ?? ""}`}>
          <div className="table-wrap">
            <table className="table">
              <tbody>
                <tr><th className="num">الإجمالي المنفَّذ</th><td className="num">{fmtMoney(selected.amount)}</td><th className="num">المحجوز</th><td className="num">{fmtMoney(selected.retention_amount)}</td></tr>
                {Number(selected.late_penalty_amount ?? 0) > 0 && (
                  <tr><th>غرامة تأخير مخصومة</th><td className="num">{fmtMoney(selected.late_penalty_amount)}</td><th>الصافي قبل الغرامة</th><td className="num">{fmtMoney(Number(selected.amount) + Number(selected.late_penalty_amount ?? 0))}</td></tr>
                )}
                <tr><th className="num">الصافي القابل للتحصيل</th><td className="num">{fmtMoney(selected.net_amount)}</td><th className="num">المحصَّل</th><td className="num">{fmtMoney(selected.collected)}</td></tr>
                <tr><th className="num">المستحق المتبقي</th><td className="num">{fmtMoney(selected.outstanding)}</td><th>المحجوز المتبقي</th><td className="num">{fmtMoney(selected.retention_remaining)}</td></tr>
                <tr><th>الضريبة</th><td className="num">{fmtMoney(selected.tax_total)} ({Number(selected.tax_rate ?? 0)}%)</td><th>نسبة المحجوز</th><td>{Number(selected.retention_rate ?? 0)}%</td><th>الحالة</th><td><StatusPill status={selected.status} labels={BILLING_STATUS_AR} /></td></tr>
              </tbody>
            </table>
          </div>

          <h3 className="card-subtitle">سطور المستخلص</h3>
          {(selected.lines ?? []).length === 0 ? (
            <EmptyState title="لا توجد سطور." />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>البند</th><th>البيان</th><th>الكمية المنفَّذة</th><th className="num">سعر الوحدة</th><th className="num">المبلغ</th></tr>
                </thead>
                <tbody>
                  {(selected.lines ?? []).map((l, i) => (
                    <tr key={l.id ?? i}>
                      <td>{l.boq_code ?? l.boq_item}</td>
                      <td>{l.boq_description ?? "—"}</td>
                      <td>{Number(l.executed_quantity ?? 0)}</td>
                      <td className="num">{fmtMoney(l.unit_price)}</td>
                      <td className="num">{fmtMoney(l.amount ?? Number(l.executed_quantity ?? 0) * Number(l.unit_price ?? 0))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {(selected.status === "APPROVED" || selected.status === "PAID") && canPost && (
            <>
              <h3 className="card-subtitle">تحصيل من المستخلص</h3>
              <form className="form-grid" onSubmit={submitCollect}>
                <label className="field">
                  <span>الفرع *</span>
                  <select value={collectBranch} onChange={(e) => setCollectBranch(e.target.value)} required>
                    <option value="">— اختر الفرع —</option>
                    {(branches.data ?? []).map((b) => (
                      <option key={b.id} value={String(b.id)}>{b.name}</option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>حساب الخزينة *</span>
                  <select value={collectTreasury} onChange={(e) => setCollectTreasury(e.target.value)} required>
                    <option value="">— اختر حساب الخزينة —</option>
                    {(treasury.data ?? []).map((t) => (
                      <option key={t.id} value={String(t.id)}>{t.name}</option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>التاريخ *</span>
                  <DateInput value={collectDate} onChange={(v) => setCollectDate(v)} required />
                </label>
                <label className="field">
                  <span>المبلغ * (المستحق {fmtMoney(selected.outstanding)})</span>
                  <input type="number" step="0.01" min="0" value={collectAmount} onChange={(e) => setCollectAmount(e.target.value)} required />
                </label>
                <label className="field">
                  <span>ملاحظات</span>
                  <input value={collectNotes} onChange={(e) => setCollectNotes(e.target.value)} />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={busy(selected.id, "collect")}>
                    {busy(selected.id, "collect") ? "جارٍ…" : "تسجيل التحصيل"}
                  </Button>
                </div>
              </form>

              <h3 className="card-subtitle">الإفراج عن محجوز الضمان</h3>
              <form className="form-grid" onSubmit={submitRelease}>
                <label className="field">
                  <span>المبلغ * (المحجوز المتبقي {fmtMoney(selected.retention_remaining)})</span>
                  <input type="number" step="0.01" min="0" value={releaseAmount} onChange={(e) => setReleaseAmount(e.target.value)} required />
                </label>
                <label className="field">
                  <span>التاريخ</span>
                  <DateInput value={releaseDate} onChange={(v) => setReleaseDate(v)} />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={busy(selected.id, "release")}>
                    {busy(selected.id, "release") ? "جارٍ…" : "إفراج عن المحجوز"}
                  </Button>
                </div>
              </form>
            </>
          )}

          <h3 className="card-subtitle">التحصيلات</h3>
          {collections.loading ? (
            <Loading />
          ) : (collections.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد تحصيلات بعد." />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>الرقم</th><th>التاريخ</th><th className="num">المبلغ</th><th>الحالة</th><th></th></tr>
                </thead>
                <tbody>
                  {(collections.data ?? []).map((c) => (
                    <tr key={c.id}>
                      <td>{c.display_number ?? c.number ?? "—"}</td>
                      <td className="nowrap">{fmtDateDMY(c.collection_date)}</td>
                      <td className="num">{fmtMoney(c.amount)}</td>
                      <td><StatusPill status={c.status} labels={POSTED_STATUS_AR} /></td>
                      <td>
                        {canReverse && c.status === "POSTED" && (
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => void reverseCollection(c)}>
                            عكس
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h3 className="card-subtitle">إفراجات محجوز الضمان</h3>
          {releases.loading ? (
            <Loading />
          ) : (releases.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد إفراجات بعد." />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>التاريخ</th><th className="num">المبلغ</th><th>الحالة</th><th></th></tr>
                </thead>
                <tbody>
                  {(releases.data ?? []).map((r) => (
                    <tr key={r.id}>
                      <td className="nowrap">{fmtDateDMY(r.release_date)}</td>
                      <td className="num">{fmtMoney(r.amount)}</td>
                      <td><StatusPill status={r.status} labels={POSTED_STATUS_AR} /></td>
                      <td>
                        {canReverse && r.status === "POSTED" && (
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => void reverseRelease(r)}>
                            عكس
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <DocumentHistoryPanel endpoint={`/contracting/billings/${selected.id}/history/`} title="سجل المستخلص" />
          <div className="form-actions">
            {selected.status === "DRAFT" && canPost && (
              <Button variant="outline-primary" type="button" disabled={busy(selected.id, "submit")} onClick={() => void act(selected, "submit")}
              >
                {busy(selected.id, "submit") ? "جارٍ…" : "تقديم"}
              </Button>
            )}
            {(selected.status === "DRAFT" || selected.status === "SUBMITTED") && canApprove && (
              <Button variant="primary" type="button" disabled={busy(selected.id, "approve")} onClick={() => void act(selected, "approve")}
              >
                {busy(selected.id, "approve") ? "جارٍ…" : "اعتماد"}
              </Button>
            )}
            {selected.status === "APPROVED" && canReverse && (
              <Button variant="outline-danger" type="button" disabled={busy(selected.id, "reverse")} onClick={() => void act(selected, "reverse")}
              >
                {busy(selected.id, "reverse") ? "جارٍ…" : "عكس"}
              </Button>
            )}
            {selected.status === "DRAFT" && canDelete && (
              <Button variant="outline-danger" type="button" onClick={() => void remove(selected)}>
                حذف
              </Button>
            )}
            <Button variant="outline-secondary" type="button" onClick={() => setSelected(null)}>
              إغلاق التفاصيل
            </Button>
          </div>
        </Card>
      )}
        </>
      )}
    </div>
  );
}
