// مطالبات تأمين الأصول: حادث/تلف ← مطالبة (بلا قيد) ← اعتماد شركة
// التأمين يثبت الاستحقاق ← تحصيل جزئي/كامل للخزينة بلا إيراد ثانٍ.
import { useRef, useState, type FormEvent } from "react";
import { useBusyGuard } from "../../hooks/useBusyGuard";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  assetsApi,
  companyIdOf,
  fmtMoney,
  type Asset,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { fmtDateDMY } from "../../dates";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink, LoadError,
  DataTable,
} from "../../components/ui";
import { today } from "../commercial";
import { insuranceClaimsApi, type AssetInsuranceClaim } from "./api";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";
import { TablePrintPreview } from "../../components/TablePrint";

export default function InsuranceClaimsPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("assets:create");
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/assets/insurance-claims/new"));
  const navigate = useNavigate();
  const canPost = hasPerm("assets:post");
  const companyId = companyIdOf(user);

  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // بند ٦٦: ضغطتان على «تسجيل المطالبة» كانتا تُنشئان مطالبتين.
  const { busy, guard } = useBusyGuard();
  const [assetId, setAssetId] = useState("");
  const [incidentDate, setIncidentDate] = useState(today());
  const [incidentType, setIncidentType] = useState("DAMAGE");
  const [description, setDescription] = useState("");
  const [claimed, setClaimed] = useState("");
  const [damageLoss, setDamageLoss] = useState("");
  const [postDamage, setPostDamage] = useState(false);

  const [selected, setSelected] = useState<AssetInsuranceClaim | null>(null);
  const [approvedAmount, setApprovedAmount] = useState("");
  const [approvalDate, setApprovalDate] = useState(today());
  const [collectAmount, setCollectAmount] = useState("");
  const [settleAmount, setSettleAmount] = useState("");
  const [settleDate, setSettleDate] = useState(today());
  const [collectDate, setCollectDate] = useState(today());
  const [treasuryId, setTreasuryId] = useState("");

  const list = useLoad<AssetInsuranceClaim[]>(
    () => insuranceClaimsApi.list(companyId ?? 0),
    [companyId],
  );
  const assets = useLoad<Asset[]>(() => assetsApi.assets.list(companyId ?? 0), [companyId]);
  const treasury = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  const reload = async () => {
    const rows = await insuranceClaimsApi.list(companyId ?? 0);
    list.setData(rows);
    if (selected) setSelected(rows.find((r) => r.id === selected.id) ?? null);
  };

  const run = async (fn: () => Promise<unknown>, msg: string) => {
    await guard(async () => {
      setError(null);
      setSuccess(null);
      try {
        await fn();
        setSuccess(msg);
        await reload();
        // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
        navigate("/assets/insurance-claims");
      } catch (err) {
        setError(err instanceof Error ? err.message : "تعذّرت العملية");
      }
    });
  };

  const create = (e: FormEvent) => {
    e.preventDefault();
    void run(
      () =>
        insuranceClaimsApi.create(companyId ?? 0, {
          asset: Number(assetId),
          incident_date: incidentDate,
          incident_type: incidentType,
          description,
          claimed_amount: Number(claimed),
          damage_loss_amount: Number(damageLoss || 0),
          post_damage_loss: postDamage,
        }),
      "سُجّلت المطالبة — بلا قيد حتى تعتمدها شركة التأمين",
    );
  };

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return (
    <div>
      <PageHeader
        title={isNew ? "تسجيل حادث ومطالبة" : "مطالبات تأمين الأصول"}
        subtitle={isNew ? "حادث أو تلف مرتبط بالأصل ثم مطالبة — التعويض يُعتمد عند موافقة شركة التأمين" : "حادث أو تلف مرتبط بالأصل، ثم مطالبة. التعويض لا يُثبت إيرادًا إلا عند اعتماد شركة التأمين، والتحصيل يدخل الخزينة بلا إيراد ثانٍ ولا مساس بقيمة الأصل."}
      />

      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
          طباعة / PDF
        </button>
      </div>
      <div ref={printRef}>      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/assets/insurance-claims">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />
      {success && <div className="success-box">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات الحادث والمطالبة">
          <form onSubmit={create} className="form-grid">
            <label>
              الأصل
              <select value={assetId} onChange={(e) => setAssetId(e.target.value)} required>
                <option value="">اختر الأصل</option>
                {(assets.data ?? []).map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} — {a.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label>
              تاريخ الحادث
              <DateInput value={incidentDate} onChange={setIncidentDate} required />
            </label>
            <label>
              النوع
              <select value={incidentType} onChange={(e) => setIncidentType(e.target.value)}>
                <option value="ACCIDENT">حادث</option>
                <option value="DAMAGE">تلف</option>
                <option value="FIRE">حريق</option>
                <option value="THEFT">سرقة</option>
                <option value="OTHER">أخرى</option>
              </select>
            </label>
            <label>
              المبلغ المطالب به
              <input type="number" min="0" step="0.01" value={claimed} onChange={(e) => setClaimed(e.target.value)} required />
            </label>
            <label>
              خسارة التلف (منفصلة عن التعويض)
              <input type="number" min="0" step="0.01" value={damageLoss} onChange={(e) => setDamageLoss(e.target.value)} />
            </label>
            <label>
              وصف الحادث
              <input value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <label>
              <input type="checkbox" checked={postDamage} onChange={(e) => setPostDamage(e.target.checked)} />{" "}
              ترحيل خسارة التلف الآن (انخفاض قيمة يخفض القيمة الدفترية)
            </label>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "جارٍ التسجيل…" : "تسجيل المطالبة"}
            </button>
          </form>
        </Card>
      )}

{!isNew && (
        <>
      <Card title="المطالبات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/assets/insurance-claims/new">+ مطالبة جديدة</CreateLink>
        </div>
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <LoadError error={list.error} onRetry={list.retry} />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الأصل", render: (c) => <>{c.asset_code} — {c.asset_name}</> },
                       {
                key: "c2",
                header: "الحادث",
                className: "nowrap",
                render: (c) => <>{c.incident_type_label} {fmtDateDMY(c.incident_date)}</>,
              },
                       {
                key: "c3",
                header: "القيمة الدفترية",
                numeric: true,
                render: (c) => fmtMoney(c.net_book_value_at_incident),
              },
                       {
                key: "c4",
                header: "خسارة التلف",
                numeric: true,
                render: (c) => fmtMoney(c.damage_loss_amount),
              },
                       {
                         key: "c9",
                         header: "الحالة",
                         render: (c) => (
                           <>
                             {c.status_label}
                             {c.entitlement_journal ? (
                               <div>
                                 <JournalInlineLink
                                   number={c.entitlement_journal_number}
                                   onClick={() => setJournalFor(Number(c.entitlement_journal))}
                                 />
                               </div>
                             ) : null}
                           </>
                         ),
                       },
                       {
                key: "actions",
                header: "إجراءات",
                render: (c) => (
                  <Button variant="outline-primary" size="sm" type="button" onClick={() => setSelected(c)}>
                    إجراءات
                  </Button>
                ),
              },
                     ]}
            rows={list.data ?? []}
            rowKey={(c) => c.id}
  tableClassName="table--mobile-cards"
/>
        )}
        {!list.error && (list.data ?? []).length === 0 && <EmptyState title="لا توجد مطالبات بعد — اضغط «+ مطالبة جديدة» لتسجيل أول حادث ومطالبة." />}
      </Card>
        </>
      )}

      {selected && canPost && (
        <Card title={`إجراءات مطالبة ${selected.asset_code} — ${selected.status_label}`}>
          {selected.status === "SUBMITTED" && (
            <div className="form-grid">
              <label>
                المبلغ المعتمد من شركة التأمين
                <input type="number" min="0" step="0.01" value={approvedAmount} onChange={(e) => setApprovedAmount(e.target.value)} />
              </label>
              <label>
                تاريخ الاعتماد
                <DateInput value={approvalDate} onChange={setApprovalDate} />
              </label>
              <Button variant="primary" className="btn-success" type="button" onClick={() => {
                  if (
                    !window.confirm(
                      `اعتماد تعويض تأمين بمبلغ ${fmtMoney(Number(approvedAmount) || 0)}` +
                        ` على مطالبة الأصل ${selected.asset_code} بتاريخ ${fmtDateDMY(approvalDate)}؟` +
                        " سيُثبت الاستحقاق بقيد محاسبي ويصبح قابلًا للتحصيل.",
                    )
                  )
                    return;
                  void run(
                    () => insuranceClaimsApi.approve(selected.id, {
                      approved_amount: Number(approvedAmount),
                      approval_date: approvalDate,
                    }),
                    "اعتُمد التعويض وأُثبت استحقاقه",
                  );
                }}
              >
                اعتماد التعويض
              </Button>
              <Button variant="outline-danger" type="button" onClick={() => void run(() => insuranceClaimsApi.reject(selected.id), "رُفضت المطالبة")}
              >
                رفض المطالبة
              </Button>
            </div>
          )}
          {selected.status === "REJECTED" && (
            <div className="form-actions">
              <Button variant="outline-primary" type="button" onClick={() => {
                  if (!window.confirm("فتح منازعة على المطالبة المرفوضة؟ تُفتح للتسوية مع شركة التأمين بلا قيد.")) return;
                  void run(() => insuranceClaimsApi.dispute(selected.id), "فُتحت منازعة على المطالبة");
                }}
              >
                فتح منازعة
              </Button>
            </div>
          )}
          {selected.status === "DISPUTED" && (
            <div className="form-grid">
              <label>
                مبلغ التسوية المتفق عليه (المطالب به {fmtMoney(selected.claimed_amount)})
                <input type="number" min="0" step="0.01" value={settleAmount} onChange={(e) => setSettleAmount(e.target.value)} />
              </label>
              <label>
                تاريخ التسوية
                <DateInput value={settleDate} onChange={setSettleDate} />
              </label>
              <Button variant="primary" className="btn-success" type="button" onClick={() => {
                  if (!window.confirm(`تسوية المطالبة بمبلغ ${fmtMoney(Number(settleAmount) || 0)}؟ سيُثبت الاستحقاق بقيد محاسبي مرة واحدة.`)) return;
                  void run(
                    () => insuranceClaimsApi.settle(selected.id, {
                      settlement_amount: Number(settleAmount),
                      settlement_date: settleDate,
                    }),
                    "سُوّيت المطالبة وأُثبت استحقاقها",
                  );
                }}
              >
                تسوية المطالبة
              </Button>
            </div>
          )}
          {(selected.status === "APPROVED" || selected.status === "PARTIALLY_COLLECTED" || selected.status === "SETTLED_PARTIAL" || selected.status === "SETTLED_FULL") && (
            <div className="form-grid">
              <label>
                مبلغ التحصيل (المتبقي {fmtMoney(selected.outstanding_amount)})
                <input type="number" min="0" step="0.01" value={collectAmount} onChange={(e) => setCollectAmount(e.target.value)} />
              </label>
              <label>
                تاريخ التحصيل
                <DateInput value={collectDate} onChange={setCollectDate} />
              </label>
              <label>
                حساب الخزينة
                <select value={treasuryId} onChange={(e) => setTreasuryId(e.target.value)}>
                  <option value="">اختر الحساب</option>
                  {(treasury.data ?? []).map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </label>
              <Button variant="primary" className="btn-success" type="button" onClick={() =>
                  void run(
                    () => insuranceClaimsApi.collect(selected.id, {
                      amount: Number(collectAmount),
                      collection_date: collectDate,
                      treasury_account: Number(treasuryId),
                    }),
                    "حُصّل التعويض في الخزينة",
                  )
                }
              >
                تحصيل
              </Button>
            </div>
          )}
          {selected.status === "APPROVED" && (
            <Button variant="outline-danger" type="button" onClick={() => {
                if (
                  !window.confirm(
                    `عكس اعتماد التعويض ${fmtMoney(Number(selected.approved_amount) || 0)}` +
                      ` للأصل ${selected.asset_code}؟ سيُعكس قيد الاستحقاق وتعود المطالبة «مقدمة».`,
                  )
                )
                  return;
                void run(
                  () => insuranceClaimsApi.reverseApproval(selected.id),
                  "عُكس اعتماد التعويض وعادت المطالبة مقدمة",
                );
              }}
            >
              عكس الاعتماد
            </Button>
          )}
          {selected.collections.length > 0 && (
            <div>
              <p>التحصيلات:</p>
              <ul>
                {selected.collections.map((x) => (
                  <li key={x.id}>
                    {fmtMoney(x.amount)} ({fmtDateDMY(x.collection_date)}، {x.treasury_name ?? ""})
                    {x.is_reversed ? (
                      " — معكوس"
                    ) : (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => {
                          if (
                            !window.confirm(
                              `عكس تحصيل ${fmtMoney(Number(x.amount) || 0)} بتاريخ ${fmtDateDMY(x.collection_date)}` +
                                (x.treasury_name ? ` من ${x.treasury_name}` : "") +
                                "؟ سيُرد المبلغ من الخزينة ويعود المتبقي على المطالبة.",
                            )
                          )
                            return;
                          void run(
                            () => insuranceClaimsApi.reverseCollection(selected.id, x.id),
                            "عُكس التحصيل ورُدّ للخزينة والذمة",
                          );
                        }}
                      >
                        عكس التحصيل
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الأصل" onClose={() => setJournalFor(null)} />
      )}
    </Card>
      )}
      </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="assets_register"
          title="مطالبات التأمين"
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
