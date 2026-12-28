// نقل الأصول بين الفروع/الأمناء — إنشاء نقل مفتوح ← إكمال (يطبَّق على
// الأصل) أو إلغاء. أصل مستبعد لا يُنقل، ونقل مفتوح واحد فقط لكل أصل.
import { useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  assetsApi,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Asset,
  type Employee,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { today, useLookups } from "../commercial";
import { fmtDateDMY } from "../../dates";
import {
  MOVEMENT_STATUS_LABELS,
  assetMovementsApi,
  type AssetMovement,
} from "./api";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { TablePrintPreview } from "../../components/TablePrint";
import { labelOfStatus } from "../../labels";

export default function TransfersPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("assets:create");
  const canPost = hasPerm("assets:post");
  const companyId = companyIdOf(user);
  // شاشتان: سجل النقل ومسار النقل الجديد.
  const isNew = Boolean(useMatch("/assets/movements/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [filterStatus, setFilterStatus] = useState("");

  const [assetId, setAssetId] = useState("");
  const [moveDate, setMoveDate] = useState(today());
  const [toBranch, setToBranch] = useState("");
  const [toEmployee, setToEmployee] = useState("");
  const [toCustodian, setToCustodian] = useState("");
  const [toLocation, setToLocation] = useState("");
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState("");

  const list = useLoad<AssetMovement[]>(
    () => assetMovementsApi.list(companyId ?? 0, {
      status: filterStatus || undefined,
    }),
    [companyId, filterStatus],
  );
  const assets = useLoad<Asset[]>(
    () => assetsApi.assets.list(companyId ?? 0),
    [companyId],
  );
  const employees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0, { status: "active" }),
    [companyId],
  );

  const reload = async () => {
    list.setData(await assetMovementsApi.list(companyId ?? 0, {
      status: filterStatus || undefined,
    }));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!assetId) return setFormError("اختر الأصل.");
    if (!toBranch && !toEmployee && !toCustodian.trim() && !toLocation.trim()) {
      return setFormError(
        "حدّد وجهة واحدة على الأقل: فرع أو موظف أو أمين أو موقع.",
      );
    }
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const created = await assetMovementsApi.create({
        asset: Number(assetId),
        movement_date: moveDate,
        to_branch: toBranch ? Number(toBranch) : null,
        to_employee: toEmployee ? Number(toEmployee) : null,
        to_custodian: toCustodian.trim() || null,
        to_location: toLocation.trim() || null,
        reason: reason.trim(),
        notes: notes.trim(),
      });
      setSuccess(`أُنشئ النقل ${created.document_number} (مفتوح).`);
      setAssetId("");
      setToBranch("");
      setToEmployee("");
      setToCustodian("");
      setToLocation("");
      setReason("");
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للسجل.
      navigate("/assets/movements");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء النقل");
    } finally {
      setSaving(false);
    }
  };

  const doAction = async (
    movement: AssetMovement,
    kind: "complete" | "cancel",
  ) => {
    setActionError(null);
    try {
      if (kind === "complete") {
        await assetMovementsApi.complete(movement.id);
        setSuccess(`اكتمل النقل ${movement.document_number} وطُبّق على الأصل.`);
      } else {
        await assetMovementsApi.cancel(movement.id);
        setSuccess(`أُلغي النقل ${movement.document_number}.`);
      }
      await reload();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    }
  };

  const placeOf = (m: AssetMovement, side: "from" | "to") => {
    const branch = side === "from" ? m.from_branch_name : m.to_branch_name;
    const employee =
      side === "from" ? m.from_employee_name : m.to_employee_name;
    const custodian = side === "from" ? m.from_custodian : m.to_custodian;
    const location = side === "from" ? m.from_location : m.to_location;
    const parts = [
      branch,
      employee,
      custodian || undefined,
      location || undefined,
    ].filter(Boolean);
    return parts.length > 0 ? parts.join(" — ") : "—";
  };

  // الأصل المختار في مسار الإنشاء — تُعرض حالته الحالية قبل الحفظ حتى
  // يعرف المستخدم من أين يُنقل، بدل نموذج أعمى.
  const selectedAsset = (assets.data ?? []).find((a) => String(a.id) === assetId);

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  // (قبل أي return شرطي: الخطّافات لا تُنادى بعد خروج مبكر.)
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  if (list.loading || assets.loading) return <Loading />;
  return (
    <div>
      <PageHeader
        title={isNew ? "نقل أصل جديد" : "نقل الأصول"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للسجل تلقائيًا" : "نقل أصل بين فرع/موظف/أمين/موقع مع سجل كامل لكل نقل"}
      />

      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
          طباعة / PDF
        </button>
      </div>
      <div ref={printRef}>      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/assets/movements">← رجوع للسجل</Link>
        </div>
      )}
      <ErrorBox message={list.error} />
      <ErrorBox message={actionError} />
      {success && <Card title="تم">{success}</Card>}

      {isNew && canCreate && (
        <Card title="بيانات النقل">
          <form onSubmit={submit}>
            <ErrorBox message={formError} />
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
              <label>
                الأصل
                <select
                  value={assetId}
                  onChange={(e) => setAssetId(e.target.value)}
                  style={{ width: "100%" }}
                >
                  <option value="">— اختر —</option>
                  {(assets.data ?? [])
                    .filter((a) => a.status === "ACTIVE")
                    .map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.code} — {a.name_ar}
                        {a.location ? ` (${a.location})` : ""}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                تاريخ النقل
                <DateInput value={moveDate} onChange={setMoveDate} />
              </label>
              <label>
                فرع الوجهة
                <select
                  value={toBranch}
                  onChange={(e) => setToBranch(e.target.value)}
                  style={{ width: "100%" }}
                >
                  <option value="">— بلا تغيير —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                موظف الوجهة (يصبح أمين الأصل)
                <select
                  value={toEmployee}
                  onChange={(e) => setToEmployee(e.target.value)}
                  style={{ width: "100%" }}
                >
                  <option value="">— بلا تغيير —</option>
                  {(employees.data ?? []).map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.full_name_ar} ({emp.code})
                    </option>
                  ))}
                </select>
              </label>
              <label>
                أمين الوجهة
                <input
                  type="text"
                  value={toCustodian}
                  onChange={(e) => setToCustodian(e.target.value)}
                  placeholder="اسم الأمين الجديد"
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                موقع الوجهة
                <input
                  type="text"
                  value={toLocation}
                  onChange={(e) => setToLocation(e.target.value)}
                  placeholder="الموقع الجديد"
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                سبب النقل
                <input
                  type="text"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  style={{ width: "100%" }}
                />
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
            {selectedAsset && (
              <div className="table-wrap" style={{ marginTop: 12 }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>الأصل</th>
                      <th>الفرع الحالي</th>
                      <th>الموقع الحالي</th>
                      <th>الأمين الحالي</th>
                      <th className="num">القيمة الدفترية</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>
                        {selectedAsset.code} — {selectedAsset.name_ar}
                      </td>
                      <td>{selectedAsset.branch_name ?? "—"}</td>
                      <td>{selectedAsset.location || "—"}</td>
                      <td>{selectedAsset.custodian || "—"}</td>
                      <td className="num">{fmtMoney(selectedAsset.net_book_value)}</td>
                    </tr>
                  </tbody>
                </table>
                <p className="muted">دي حالة الأصل الحالية — النقل يتطبق عليها عند الإكمال.</p>
              </div>
            )}
            <Button variant="primary" type="submit" disabled={saving} style={{ marginTop: 12 }}>
              {saving ? "جارٍ الحفظ…" : "إنشاء النقل (مفتوح)"}
            </Button>
            <Link className="btn btn-outline-secondary" to="/assets/movements">رجوع للسجل</Link>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="سجل النقل">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/assets/movements/new">+ نقل جديد</CreateLink>
        </div>
        <label className="field" style={{ maxWidth: "16rem", marginBottom: "0.75rem" }}>
          <span>الحالة</span>
          <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
            <option value="">الكل</option>
            <option value="OPEN">مفتوح</option>
            <option value="COMPLETED">مكتمل</option>
            <option value="CANCELLED">ملغى</option>
          </select>
        </label>
        {(list.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد نقلات بعد — اضغط «+ نقل جديد» لتسجيل أول نقل أصل." />
        ) : (
        <DataTable
          columns={[
                     { key: "c1", header: "المستند", render: (m) => m.document_number },
                     { key: "c2", header: "التاريخ", className: "nowrap", render: (m) => fmtDateDMY(m.movement_date) },
                     { key: "c3", header: "الأصل", render: (m) => <>{m.asset_code} — {m.asset_name}</> },
                     { key: "c4", header: "من", render: (m) => placeOf(m, "from") },
                     {
                       key: "c7",
                       header: "الحالة",
                       render: (m) => (
                         <>
                           {labelOfStatus(MOVEMENT_STATUS_LABELS, m.status)}
                           {m.journal_entry ? (
                             <div>
                               <JournalInlineLink
                                 number={m.journal_number}
                                 onClick={() => setJournalFor(Number(m.journal_entry))}
                               />
                             </div>
                           ) : null}
                         </>
                       ),
                     },
                     {
              key: "actions",
              header: "إجراءات",
              render: (m) => (
                <>
                {m.status === "OPEN" && canPost ? (
                 <>
                   <Button variant="primary" size="sm" type="button" onClick={() => doAction(m, "complete")}>
                     إكمال النقل
                   </Button>{" "}
                   <Button variant="outline-danger" size="sm" type="button"
                     onClick={() => {
                       if (
                         !window.confirm(
                           `إلغاء نقل الأصل ${m.asset_code} — ${m.asset_name} (${m.document_number})؟` +
                             " النقل الملغى لا يُطبَّق على الأصل ولا يمكن إعادته.",
                         )
                       )
                         return;
                       void doAction(m, "cancel");
                     }}
                   >
                     إلغاء
                   </Button>
                 </>
               ) : (
                 "—"
               )}{" "}
                <Button
                  variant="outline-secondary"
                  size="sm"
                  type="button"
                  onClick={() => setExpandedId(expandedId === m.id ? null : m.id)}
                >
                  {expandedId === m.id ? "إخفاء التفاصيل" : "التفاصيل"}
                </Button>
                </>
              ),
            },
                   ]}
          rows={list.data ?? []}
        renderDetailRow={(m) =>
          expandedId === m.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>إلى: <strong>{placeOf(m, "to")}</strong></span>
            <span>السبب: <strong>{m.reason || "—"}</strong></span>
          </div>
          ) : null
        }
          rowKey={(m) => m.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
      </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="assets_register"
          title="حركات الأصول"
          onClose={() => setShowPrint(false)}
        />
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد نقل الأصل" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
