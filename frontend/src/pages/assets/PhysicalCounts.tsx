// الجرد الفعلي للأصول — يقارن المتوقع (من السجل) بالمعدود فعليًا
// (موجود/مفقود/منقول)، ثم تُسوَّى الفروقات سطرًا سطرًا بعد الإتمام:
// تأكيد النقل (ينشئ نقلًا مكتملًا) أو تصحيح العدّ أو تثبيت الفقدان.
import { useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { assetsApi, companyIdOf, type Asset } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { today, useLookups } from "../commercial";
import { fmtDateDMY } from "../../dates";
import {
  COUNT_RESULT_LABELS,
  assetPhysicalApi,
  type AssetPhysicalInventory,
  type AssetPhysicalInventoryLine,
} from "./api";
import { DateInput } from "../../components/DateInput";
import { AssetCountCard } from "./Assets";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { TablePrintPreview } from "../../components/TablePrint";

interface LineDraft {
  counted_branch: string;
  counted_location: string;
  counted_custodian: string;
  found: boolean;
}

function draftOf(line: AssetPhysicalInventoryLine): LineDraft {
  return {
    counted_branch: line.counted_branch ? String(line.counted_branch) : "",
    counted_location: line.counted_location ?? "",
    counted_custodian: line.counted_custodian ?? "",
    found: line.found,
  };
}

/** معاينة نطاق الجرد: الأصول النشطة اللي هتدخل الجلسة قبل إنشائها. */
function ScopePreview({ assets, branch }: { assets: Asset[]; branch: string }) {
  const scoped = assets.filter(
    (a) => a.status === "ACTIVE" && (!branch || String(a.branch) === branch),
  );
  return (
    <div style={{ marginTop: 12 }}>
      <p className="muted">
        هيدخل الجرد <strong>{scoped.length}</strong> أصل نشط
        {branch ? " في الفرع المختار" : " في كل الفروع"} — الفروقات تُسوَّى سطرًا
        سطرًا بعد الإتمام.
      </p>
      {scoped.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>الكود</th>
                <th>الأصل</th>
                <th>الفرع</th>
                <th>الموقع</th>
                <th>الأمين</th>
              </tr>
            </thead>
            <tbody>
              {scoped.slice(0, 10).map((a) => (
                <tr key={a.id}>
                  <td>{a.code}</td>
                  <td>{a.name_ar}</td>
                  <td>{a.branch_name ?? "—"}</td>
                  <td>{a.location || "—"}</td>
                  <td>{a.custodian || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {scoped.length > 10 && (
            <p className="muted">و{scoped.length - 10} أصلًا آخر في نفس النطاق.</p>
          )}
        </div>
      )}
    </div>
  );
}

export default function PhysicalCountsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("assets:create");
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/assets/physical-counts/new"));
  const navigate = useNavigate();
  const canPost = hasPerm("assets:post");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [filterStatus, setFilterStatus] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [drafts, setDrafts] = useState<Record<number, LineDraft>>({});
  // الصفوف المعدّلة فقط: زرار «حفظ العدّ» يظهر على الصف اللي اتغيّر، لا كل الصفوف.
  const [dirty, setDirty] = useState<Record<number, boolean>>({});
  const [resolveNotes, setResolveNotes] = useState<Record<number, string>>({});

  const [countDate, setCountDate] = useState(today());
  const [branch, setBranch] = useState("");
  const [notes, setNotes] = useState("");

  // قائمة الأصول — لمعاينة نطاق الجرد قبل إنشائه (مين هيدخل الجلسة).
  const assets = useLoad<Asset[]>(
    () => assetsApi.assets.list(companyId ?? 0),
    [companyId],
  );
  const list = useLoad<AssetPhysicalInventory[]>(
    () =>
      assetPhysicalApi.list(companyId ?? 0, {
        status: filterStatus || undefined,
      }),
    [companyId, filterStatus],
  );

  const reload = async () => {
    list.setData(
      await assetPhysicalApi.list(companyId ?? 0, {
        status: filterStatus || undefined,
      }),
    );
  };

  const reloadOne = async (id: number) => {
    const fresh = await assetPhysicalApi.get(id);
    list.setData((prev) =>
      (prev ?? []).map((inv) => (inv.id === id ? fresh : inv)),
    );
    return fresh;
  };

  const expand = (inv: AssetPhysicalInventory) => {
    if (expandedId === inv.id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(inv.id);
    const next: Record<number, LineDraft> = {};
    for (const line of inv.lines ?? []) next[line.id] = draftOf(line);
    setDrafts(next);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const created = await assetPhysicalApi.create({
        count_date: countDate,
        branch: branch ? Number(branch) : null,
        notes: notes.trim(),
      });
      setSuccess(
        `أُنشئ الجرد ${created.document_number} بـ ${created.lines.length} سطرًا.`,
      );
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة — لا عند الفشل،
      // وإلا اختفت رسالة الخطأ وبدا الزر كأنه لم يفعل شيئًا.
      navigate("/assets/physical-counts");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الجرد");
    } finally {
      setSaving(false);
    }
  };

  const saveLine = async (
    inv: AssetPhysicalInventory,
    line: AssetPhysicalInventoryLine,
  ) => {
    const draft = drafts[line.id];
    if (!draft) return;
    setActionError(null);
    try {
      await assetPhysicalApi.markLine(inv.id, line.id, {
        counted_branch: draft.counted_branch
          ? Number(draft.counted_branch)
          : null,
        counted_location: draft.counted_location,
        counted_custodian: draft.counted_custodian,
        found: draft.found,
      });
      await reloadOne(inv.id);
      setDirty((prev) => ({ ...prev, [line.id]: false }));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حفظ العدّ");
    }
  };

  const complete = async (inv: AssetPhysicalInventory) => {
    setActionError(null);
    try {
      const summary = await assetPhysicalApi.complete(inv.id);
      setSuccess(
        `اكتمل الجرد ${inv.document_number}: موجود ${summary.found} — ` +
          `مفقود ${summary.missing} — منقول ${summary.moved} — ` +
          `بلا تسوية ${summary.unresolved}.`,
      );
      await reloadOne(inv.id);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر إتمام الجرد");
    }
  };

  const resolve = async (
    inv: AssetPhysicalInventory,
    line: AssetPhysicalInventoryLine,
    resolution: string,
  ) => {
    setActionError(null);
    try {
      await assetPhysicalApi.resolveLine(inv.id, line.id, {
        resolution,
        note: resolveNotes[line.id] ?? "",
      });
      setSuccess(`سُوّي سطر ${line.asset_code}.`);
      await reloadOne(inv.id);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تسوية السطر");
    }
  };

  const setDraft = (lineId: number, patch: Partial<LineDraft>) => {
    setDrafts((prev) => ({
      ...prev,
      [lineId]: { ...prev[lineId], ...patch },
    }));
    setDirty((prev) => ({ ...prev, [lineId]: true }));
  };

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  // (قبل أي return شرطي: الخطّافات لا تُنادى بعد خروج مبكر.)
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  if (list.loading) return <Loading />;
  return (
    <div>
      <PageHeader
        title={isNew ? "جرد أصول جديد" : "جرد الأصول الفعلي"}
        subtitle={isNew ? "اختر نطاق الجرد وابدأ الجلسة — التسوية بعد العد" : "مقارنة المتوقع بالمعدود فعليًا وتسوية الفروقات (منقول/مفقود)"}
      />

      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
          طباعة / PDF
        </button>
      </div>
      <div ref={printRef}>      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/assets/physical-counts">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={list.error} />
      <ErrorBox message={actionError} />
      {success && <Card title="تم">{success}</Card>}

      {isNew && canCreate && (
        <Card title="بيانات الجرد">
          <form onSubmit={submit}>
            <ErrorBox message={formError} />
            <div
              style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}
            >
              <label>
                تاريخ الجرد
                <DateInput value={countDate} onChange={setCountDate} />
              </label>
              <label>
                الفرع (فارغ = كل الفروع)
                <select
                  value={branch}
                  onChange={(e) => setBranch(e.target.value)}
                  style={{ width: "100%" }}
                >
                  <option value="">كل الفروع</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                ملاحظات
                <input
                  type="text"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  style={{ width: "100%" }}
                />
              </label>
            </div>
            <ScopePreview assets={assets.data ?? []} branch={branch} />
            <Button variant="primary" type="submit" disabled={saving} style={{ marginTop: 12 }}>
              {saving ? "جارٍ الإنشاء…" : "إنشاء الجرد (مسودة)"}
            </Button>
          </form>
        </Card>
      )}

{!isNew && (
        <>
      {/* الجرد السريع (موجود/مفقود) انتقل من صفحة سجل الأصول إلى هنا:
          صفحة السجل غرضها واحد (القائمة)، وأدوات الجرد مكانها صفحة الجرد. */}
      <AssetCountCard companyId={companyId ?? 0} canCreate={canCreate} canPost={canPost} />
      <Card title="جلسات الجرد">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/assets/physical-counts/new">+ جرد جديد</CreateLink>
        </div>
        <label>
          الحالة
          <select
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value)}
            style={{ marginInlineStart: 8 }}
          >
            <option value="">الكل</option>
            <option value="DRAFT">مسودة</option>
            <option value="COMPLETED">مكتمل</option>
          </select>
        </label>
        {(list.data ?? []).map((inv) => (
          <div
            key={inv.id}
            style={{ borderTop: "1px solid #ddd", paddingTop: 12, marginTop: 12 }}
          >
            <div>
              <strong>{inv.document_number}</strong> — {fmtDateDMY(inv.count_date)} —{" "}
              {inv.branch_name ?? "كل الفروع"} — {inv.status_label} — موجود{" "}
              {inv.found_count ?? 0} / مفقود {inv.missing_count ?? 0} / منقول{" "}
              {inv.moved_count ?? 0} / بلا تسوية {inv.unresolved_count ?? 0}{" "}
              <Button variant="outline-secondary" size="sm" type="button" onClick={() => expand(inv)}>
                {expandedId === inv.id ? "إخفاء الأسطر" : "عرض الأسطر"}
              </Button>{" "}
              {inv.status === "DRAFT" && canPost && (
                <Button variant="primary" size="sm" type="button" onClick={() => complete(inv)}>إتمام الجرد</Button>
              )}
            </div>
            {expandedId === inv.id && (
              <div className="table-wrap">
              <table className="table" style={{ marginTop: 12 }}>
                <thead>
                  <tr>
                    <th>الأصل</th>
                    <th>المتوقع (فرع/موقع/أمين)</th>
                    <th>المعدود (فرع/موقع/أمين)</th>
                    <th>موجود؟</th>
                    <th>النتيجة</th>
                    <th>التسوية</th>
                  </tr>
                </thead>
                <tbody>
                  {(inv.lines ?? []).map((line) => {
                    const draft = drafts[line.id] ?? draftOf(line);
                    return (
                      <tr key={line.id}>
                        <td>
                          {line.asset_code} — {line.asset_name}
                        </td>
                        <td>
                          {line.expected_branch_name ?? "—"} /{" "}
                          {line.expected_location || "—"} /{" "}
                          {line.expected_custodian || "—"}
                        </td>
                        <td>
                          {inv.status === "DRAFT" ? (
                            <>
                              <select
                                value={draft.counted_branch}
                                onChange={(e) =>
                                  setDraft(line.id, {
                                    counted_branch: e.target.value,
                                  })
                                }
                              >
                                <option value="">—</option>
                                {(lookups.branches.data ?? []).map((b) => (
                                  <option key={b.id} value={b.id}>
                                    {b.name}
                                  </option>
                                ))}
                              </select>{" "}
                              <input
                                type="text"
                                value={draft.counted_location}
                                onChange={(e) =>
                                  setDraft(line.id, {
                                    counted_location: e.target.value,
                                  })
                                }
                                placeholder="الموقع المعدود"
                                size={10}
                              />{" "}
                              <input
                                type="text"
                                value={draft.counted_custodian}
                                onChange={(e) =>
                                  setDraft(line.id, {
                                    counted_custodian: e.target.value,
                                  })
                                }
                                placeholder="الأمين المعدود"
                                size={10}
                              />
                            </>
                          ) : (
                            <>
                              {line.counted_branch_name ?? "—"} /{" "}
                              {line.counted_location || "—"} /{" "}
                              {line.counted_custodian || "—"}
                            </>
                          )}
                        </td>
                        <td>
                          {inv.status === "DRAFT" ? (
                            <input
                              type="checkbox"
                              checked={draft.found}
                              onChange={(e) =>
                                setDraft(line.id, { found: e.target.checked })
                              }
                            />
                          ) : line.found ? (
                            "نعم"
                          ) : (
                            "لا"
                          )}
                        </td>
                        <td>{COUNT_RESULT_LABELS[line.result] ?? line.result}</td>
                        <td>
                          {inv.status === "DRAFT" ? (
                            dirty[line.id] ? (
                              <Button variant="primary" size="sm" type="button" onClick={() => saveLine(inv, line)}>
                                حفظ العدّ
                              </Button>
                            ) : (
                              <span className="muted">محفوظ</span>
                            )
                          ) : line.resolved ? (
                            <>
                              {line.resolution_label}
                              {line.movement_number
                                ? ` (${line.movement_number})`
                                : ""}
                            </>
                          ) : (
                            line.result !== "FOUND" && (
                              <>
                                {line.result === "MOVED" && (
                                  <>
                                    <Button
                                      variant="outline-secondary"
                                      size="sm"
                                      type="button"
                                      onClick={() => resolve(inv, line, "CONFIRM_MOVE")}
                                    >
                                      تأكيد النقل
                                    </Button>{" "}
                                    <Button
                                      variant="outline-secondary"
                                      size="sm"
                                      type="button"
                                      onClick={() => resolve(inv, line, "CORRECT_COUNT")}
                                    >
                                      تصحيح العدّ
                                    </Button>
                                  </>
                                )}
                                {line.result === "MISSING" && (
                                  <>
                                    <input
                                      type="text"
                                      value={resolveNotes[line.id] ?? ""}
                                      onChange={(e) =>
                                        setResolveNotes((prev) => ({
                                          ...prev,
                                          [line.id]: e.target.value,
                                        }))
                                      }
                                      placeholder="ملاحظة الفقدان (إلزامية)"
                                      size={18}
                                    />{" "}
                                    <Button
                                      variant="outline-danger"
                                      size="sm"
                                      type="button"
                                      onClick={() => resolve(inv, line, "MARK_MISSING")}
                                    >
                                      تثبيت الفقدان
                                    </Button>
                                  </>
                                )}
                              </>
                            )
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              </div>
            )}
          </div>
        ))}
        {(list.data ?? []).length === 0 && <EmptyState title="لا توجد جلسات جرد بعد." />}
      </Card>
        </>
      )}
      </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="assets_register"
          title="الجرد الفعلي للأصول"
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
