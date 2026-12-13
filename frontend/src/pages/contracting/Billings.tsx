import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { inputValue, readInput } from "../commercial";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  contractingApi,
  fmtMoney,
  type BillingCollection,
  type BoqItem,
  type ContractingAdjustmentItem,
  type ProgressBilling,
  type RetentionRelease,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import {
  BILLING_STATUS_AR,
  POSTED_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
} from "./shared";
import { DateInput } from "../../components/DateInput";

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
  const { companyId, projects, contracts, branches, treasury, customers } = useContractingLookups();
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
  const [collectBranch, setCollectBranch] = useState("");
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
  );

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
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving || !project}>
                {saving ? "جارٍ الحفظ…" : "حفظ المستخلص"}
              </button>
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
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary"
                    onClick={() => setLines(lines.filter((_, idx) => idx !== i))}
                    disabled={lines.length === 1}
                  >
                    حذف
                  </button>
                </div>
              ))}
              <button
                type="button"
                className="btn btn-outline-secondary"
                onClick={() => setLines([...lines, EMPTY_LINE])}
              >
                + إضافة سطر
              </button>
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
      <AdjustmentItemsCard companyId={companyId} customers={customers.data ?? []} />
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/contracting/billings/new">+ مستخلص جديد</Link>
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
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : (list.data ?? []).length === 0 ? (
          <p className="muted">لا توجد مستخلصات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>المشروع</th>
                  <th>التاريخ</th>
                  <th className="num">الإجمالي</th>
                  <th className="num">المحجوز</th>
                  <th className="num">الصافي</th>
                  <th className="num">المحصَّل</th>
                  <th className="num">المستحق</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(list.data ?? []).map((b) => (
                  <tr key={b.id} className={selected?.id === b.id ? "row-selected" : undefined}>
                    <td>{b.display_number ?? b.number}</td>
                    <td>{b.project_name ?? "—"}</td>
                    <td>{fmtDateDMY(b.billing_date)}</td>
                    <td className="num">{fmtMoney(b.amount)}</td>
                    <td className="num">{fmtMoney(b.retention_amount)}</td>
                    <td className="num">{fmtMoney(b.net_amount)}</td>
                    <td className="num">{fmtMoney(b.collected)}</td>
                    <td className="num">{fmtMoney(b.outstanding)}</td>
                    <td><StatusPill status={b.status} labels={BILLING_STATUS_AR} /></td>
                    <td>
                      <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => setSelected(b)}>
                        التفاصيل
                      </button>{" "}
                      {b.status === "DRAFT" && canPost && (
                        <button type="button" className="btn btn-sm btn-outline-primary" disabled={busy(b.id, "submit")} onClick={() => void act(b, "submit")}>
                          {busy(b.id, "submit") ? "جارٍ…" : "تقديم"}
                        </button>
                      )}{" "}
                      {(b.status === "DRAFT" || b.status === "SUBMITTED") && canApprove && (
                        <button type="button" className="btn btn-sm btn-primary" disabled={busy(b.id, "approve")} onClick={() => void act(b, "approve")}>
                          {busy(b.id, "approve") ? "جارٍ…" : "اعتماد"}
                        </button>
                      )}{" "}
                      {b.status === "APPROVED" && canReverse && (
                        <button type="button" className="btn btn-sm btn-outline-danger" disabled={busy(b.id, "reverse")} onClick={() => void act(b, "reverse")}>
                          {busy(b.id, "reverse") ? "جارٍ…" : "عكس"}
                        </button>
                      )}{" "}
                      {b.status === "DRAFT" && canDelete && (
                        <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void remove(b)}>
                          حذف
                        </button>
                      )}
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
                <tr><th className="num">الصافي القابل للتحصيل</th><td className="num">{fmtMoney(selected.net_amount)}</td><th className="num">المحصَّل</th><td className="num">{fmtMoney(selected.collected)}</td></tr>
                <tr><th className="num">المستحق المتبقي</th><td className="num">{fmtMoney(selected.outstanding)}</td><th>المحجوز المتبقي</th><td className="num">{fmtMoney(selected.retention_remaining)}</td></tr>
                <tr><th>الضريبة</th><td className="num">{fmtMoney(selected.tax_total)} ({Number(selected.tax_rate ?? 0)}%)</td><th>نسبة المحجوز</th><td>{Number(selected.retention_rate ?? 0)}%</td><th>الحالة</th><td><StatusPill status={selected.status} labels={BILLING_STATUS_AR} /></td></tr>
              </tbody>
            </table>
          </div>

          <h3 className="card-subtitle">سطور المستخلص</h3>
          {(selected.lines ?? []).length === 0 ? (
            <p className="muted">لا توجد سطور.</p>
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
                  <button className="btn btn-primary" type="submit" disabled={busy(selected.id, "collect")}>
                    {busy(selected.id, "collect") ? "جارٍ…" : "تسجيل التحصيل"}
                  </button>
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
                  <button className="btn btn-primary" type="submit" disabled={busy(selected.id, "release")}>
                    {busy(selected.id, "release") ? "جارٍ…" : "إفراج عن المحجوز"}
                  </button>
                </div>
              </form>
            </>
          )}

          <h3 className="card-subtitle">التحصيلات</h3>
          {collections.loading ? (
            <Loading />
          ) : (collections.data ?? []).length === 0 ? (
            <p className="muted">لا توجد تحصيلات بعد.</p>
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
                      <td>{fmtDateDMY(c.collection_date)}</td>
                      <td className="num">{fmtMoney(c.amount)}</td>
                      <td><StatusPill status={c.status} labels={POSTED_STATUS_AR} /></td>
                      <td>
                        {canReverse && c.status === "POSTED" && (
                          <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void reverseCollection(c)}>
                            عكس
                          </button>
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
            <p className="muted">لا توجد إفراجات بعد.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>التاريخ</th><th className="num">المبلغ</th><th>الحالة</th><th></th></tr>
                </thead>
                <tbody>
                  {(releases.data ?? []).map((r) => (
                    <tr key={r.id}>
                      <td>{fmtDateDMY(r.release_date)}</td>
                      <td className="num">{fmtMoney(r.amount)}</td>
                      <td><StatusPill status={r.status} labels={POSTED_STATUS_AR} /></td>
                      <td>
                        {canReverse && r.status === "POSTED" && (
                          <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void reverseRelease(r)}>
                            عكس
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="form-actions">
            <button type="button" className="btn btn-outline-secondary" onClick={() => setSelected(null)}>
              إغلاق التفاصيل
            </button>
          </div>
        </Card>
      )}
        </>
      )}
    </div>
  );
}


function AdjustmentItemsCard({ companyId, customers }: { companyId: number | null; customers: { id: number; name: string }[] }) {
  const [items, setItems] = useState<ContractingAdjustmentItem[]>([]);
  const [accounts, setAccounts] = useState<{ id: number; code?: string; name_ar?: string; name?: string }[]>([]);
  const [customerFilter, setCustomerFilter] = useState("");
  const [form, setForm] = useState({ customer: "", name: "", kind: "ADDITION", calc_type: "FIXED", value: "", account: "", tax_rate: "0", apply_by_default: true, is_active: true, sort_order: "0" });
  const [editingId, setEditingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = () => {
    if (!companyId) return;
    const q = `company=${companyId}${customerFilter ? `&customer=${customerFilter}` : ""}`;
    apiGet<ContractingAdjustmentItem[]>(`/contracting/invoice-adjustment-items/?${q}`)
      .then((rows) => setItems(Array.isArray(rows) ? rows : []))
      .catch((e) => setError(e instanceof Error ? e.message : "تعذّر التحميل"));
  };
  useEffect(reload, [companyId, customerFilter]);
  useEffect(() => {
    if (companyId) apiGet(`/accounting/accounts/?company=${companyId}`).then((v: any) => setAccounts(Array.isArray(v) ? v : v?.results ?? [])).catch(() => {});
  }, [companyId]);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); reload(); } catch (e) { setError(e instanceof Error ? e.message : "تعذّر التنفيذ"); }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const payload = { ...form, customer: Number(form.customer), account: Number(form.account), sort_order: Number(form.sort_order || 0) };
    void run(async () => {
      if (editingId) await apiPatch(`/contracting/invoice-adjustment-items/${editingId}/`, payload);
      else await apiPost("/contracting/invoice-adjustment-items/", payload);
      setEditingId(null);
      setForm({ customer: customerFilter, name: "", kind: "ADDITION", calc_type: "FIXED", value: "", account: "", tax_rate: "0", apply_by_default: true, is_active: true, sort_order: "0" });
    });
  };
  return (
    <Card title="بنود إضافات وخصومات كل عميل">
      <p className="muted">بنود خاصة بكل عميل تظهر عند إنشاء مستخلص مشروعه، ولكل بند حسابه المقابل في دليل الحسابات.</p>
      <ErrorBox message={error} />
      <label className="field"><span>عرض بنود عميل</span>
        <select value={customerFilter} onChange={(e) => setCustomerFilter(e.target.value)}>
          <option value="">كل العملاء</option>
          {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </label>
      {items.length > 0 && (
        <div className="table-wrap"><table className="table"><thead><tr><th>العميل</th><th>البند</th><th>النوع</th><th className="num">القيمة</th><th>الحساب</th><th>ضريبة %</th><th>افتراضي</th><th>نشط</th><th></th></tr></thead><tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td>{item.customer_name}</td><td>{item.name}</td>
              <td>{item.kind === "DEDUCTION" ? "خصم" : "إضافة"}</td>
              <td>{item.calc_type === "PERCENT" ? `${item.value}%` : fmtMoney(item.value)}</td>
              <td>{item.account_name}</td><td>{item.tax_rate}</td>
              <td>{item.apply_by_default ? "نعم" : "لا"}</td><td>{item.is_active ? "نعم" : "لا"}</td>
              <td style={{ whiteSpace: "nowrap" }}>
                <button className="btn btn-sm btn-outline-primary" onClick={() => { setEditingId(item.id); setForm({ customer: String(item.customer), name: item.name, kind: item.kind, calc_type: item.calc_type, value: String(item.value), account: String(item.account), tax_rate: String(item.tax_rate), apply_by_default: item.apply_by_default, is_active: item.is_active, sort_order: String(item.sort_order) }); }}>تعديل</button>{" "}
                <button className="btn btn-sm btn-outline-secondary" onClick={() => void run(() => apiPatch(`/contracting/invoice-adjustment-items/${item.id}/`, { is_active: !item.is_active }))}>{item.is_active ? "إيقاف" : "تفعيل"}</button>{" "}
                <button className="btn btn-sm btn-outline-danger" onClick={() => { if (window.confirm(`حذف بند «${item.name}»؟`)) void run(() => apiDelete(`/contracting/invoice-adjustment-items/${item.id}/`)); }}>حذف</button>
              </td>
            </tr>
          ))}
        </tbody></table></div>
      )}
      <h3 className="card-subtitle">{editingId ? "تعديل بند" : "بند جديد"}</h3>
      <form className="form-grid" onSubmit={submit}>
        <label className="field"><span>العميل *</span>
          <select required value={form.customer} onChange={(e) => setForm({ ...form, customer: e.target.value })}>
            <option value="">— اختر العميل —</option>
            {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        <label className="field"><span>اسم البند *</span><input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label className="field"><span>النوع</span>
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="ADDITION">إضافة</option><option value="DEDUCTION">خصم</option>
          </select>
        </label>
        <label className="field"><span>طريقة الحساب</span>
          <select value={form.calc_type} onChange={(e) => setForm({ ...form, calc_type: e.target.value })}>
            <option value="FIXED">مبلغ ثابت</option><option value="PERCENT">نسبة %</option>
          </select>
        </label>
        <label className="field"><span>{form.calc_type === "PERCENT" ? "النسبة %" : "المبلغ"}</span>
          <input required type="number" step="any" min="0" value={form.value} onChange={(e) => setForm({ ...form, value: e.target.value })} />
        </label>
        <label className="field"><span>الحساب المقابل *</span>
          <select required value={form.account} onChange={(e) => setForm({ ...form, account: e.target.value })}>
            <option value="">— اختر الحساب —</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.code ? `${a.code} — ` : ""}{a.name_ar ?? a.name}</option>)}
          </select>
        </label>
        <label className="field"><span>ضريبة البند %</span><input type="number" step="any" min="0" value={form.tax_rate} onChange={(e) => setForm({ ...form, tax_rate: e.target.value })} /></label>
        <label className="field"><span>الترتيب</span><input type="number" step="1" value={form.sort_order} onChange={(e) => setForm({ ...form, sort_order: e.target.value })} /></label>
        <label><input type="checkbox" checked={form.apply_by_default} onChange={(e) => setForm({ ...form, apply_by_default: e.target.checked })} /> يُطبق افتراضيًا</label>
        <label><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> نشط</label>
        <button className="btn btn-primary" type="submit">{editingId ? "حفظ التعديل" : "إضافة البند"}</button>
        {editingId && <button type="button" className="btn btn-outline-secondary" onClick={() => setEditingId(null)}>إلغاء</button>}
      </form>
    </Card>
  );
}
