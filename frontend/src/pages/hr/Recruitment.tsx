import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Branch } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { fmtDateDMY, fmtDateTimeDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { labelOfStatus } from "../../labels";

// التوظيف: طلب ← مرشح ← مقابلة ← عرض ← تعيين (فجوة HR 5).

interface RecruitRequest {
  id: number; title: string; headcount: number; hired_count: number;
  justification: string; status: string; department_name: string | null; position_name: string | null;
}
interface Candidate {
  id: number; request: number; full_name: string; email: string; phone: string; status: string; employee: number | null;
}
interface Interview {
  id: number; candidate: number; scheduled_at: string; interviewer_name: string;
  evaluation: string; score: string | null; result: string;
}
interface Offer {
  id: number; candidate: number; salary: string; start_date: string; status: string; employee: number | null;
}

const REQUEST_STATUS: Record<string, string> = {
  draft: "مسودة", approved: "معتمد", open: "مفتوح للترشيح", filled: "تم شغل الوظيفة", cancelled: "ملغي",
};
const CANDIDATE_STATUS: Record<string, string> = {
  applied: "تقدّم", interview: "في المقابلات", offer: "صدر له عرض", hired: "تم تعيينه", rejected: "مرفوض",
};
const OFFER_STATUS: Record<string, string> = {
  draft: "مسودة", sent: "أُرسل للمرشح", accepted: "قبله المرشح", declined: "رفضه المرشح",
};

export default function RecruitmentPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // شاشتان: طلبات التوظيف ومرشحيها، وإنشاء الطلب في مسار مستقل.
  const isNew = Boolean(useMatch("/hr/recruitment/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create");
  const canEdit = hasPerm("hr:edit");
  const canApprove = hasPerm("hr:approve");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedRequest, setSelectedRequest] = useState<number | null>(null);
  const [selectedCandidate, setSelectedCandidate] = useState<number | null>(null);

  const requests = useLoad<RecruitRequest[]>(() => apiGet(`/hr/recruitment-requests/?company=${companyId}`), [companyId, reloadKey]);
  const candidates = useLoad<Candidate[]>(
    () => (selectedRequest ? apiGet(`/hr/recruitment-candidates/?request=${selectedRequest}`) : Promise.resolve([])),
    [selectedRequest, reloadKey],
  );
  const interviews = useLoad<Interview[]>(
    () => (selectedCandidate ? apiGet(`/hr/recruitment-interviews/?candidate=${selectedCandidate}`) : Promise.resolve([])),
    [selectedCandidate, reloadKey],
  );
  const offers = useLoad<Offer[]>(
    () => (selectedCandidate ? apiGet(`/hr/recruitment-offers/?candidate=${selectedCandidate}`) : Promise.resolve([])),
    [selectedCandidate, reloadKey],
  );
  const branches = useLoad<Branch[]>(() => apiGet(`/core/branches/?company=${companyId}`), [companyId]);

  const [title, setTitle] = useState("");
  const [headcount, setHeadcount] = useState("1");
  const [justification, setJustification] = useState("");
  const [candName, setCandName] = useState("");
  const [candPhone, setCandPhone] = useState("");
  const [candEmail, setCandEmail] = useState("");
  const [interviewAt, setInterviewAt] = useState("");
  const [interviewer, setInterviewer] = useState("");
  // تقييم المقابلة (درجة/نتيجة/ملاحظات) — كان الخادم يدعمه بلا واجهة.
  const [evaluatingId, setEvaluatingId] = useState<number | null>(null);
  const [evalScore, setEvalScore] = useState("");
  const [evalResult, setEvalResult] = useState("passed");
  const [evalNotes, setEvalNotes] = useState("");
  const [offerSalary, setOfferSalary] = useState("");
  const [offerStart, setOfferStart] = useState("");
  const [offerBranch, setOfferBranch] = useState("");

  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (err) { setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء"); }
    finally { setBusy(false); }
  };

  const submitRequest = (e: FormEvent) => {
    e.preventDefault();
    const count = Number(headcount);
    if (!Number.isInteger(count) || count < 1) {
      setError("العدد المطلوب يجب أن يكون عددًا صحيحًا 1 فأكثر.");
      return;
    }
    void run(async () => {
      await apiPost("/hr/recruitment-requests/", { title, headcount: count, justification });
      setTitle(""); setJustification(""); setHeadcount("1");
      // الشاشتان منفصلتان: بعد الإنشاء نرجع للطلبات.
      navigate("/hr/recruitment");
    });
  };
  const submitCandidate = (e: FormEvent) => {
    e.preventDefault();
    if (!selectedRequest) return;
    void run(async () => {
      await apiPost("/hr/recruitment-candidates/", { request: selectedRequest, full_name: candName, phone: candPhone, email: candEmail });
      setCandName(""); setCandPhone(""); setCandEmail("");
    });
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "طلب توظيف جديد" : "التوظيف"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للطلبات تلقائيًا" : "طلبات التوظيف والمرشحون والمقابلات والعروض — قبول العرض يحوّل المرشح إلى موظف"}
      />
      <ErrorBox message={error} />
      {isNew && canCreate && (
        <Card title="بيانات الطلب">
          <form className="form-grid" onSubmit={submitRequest}>
            <label className="field"><span>العنوان *</span><input value={title} onChange={(e) => setTitle(e.target.value)} required /></label>
            <label className="field"><span>العدد المطلوب *</span><input type="number" min="1" value={headcount} onChange={(e) => setHeadcount(e.target.value)} required /></label>
            <label className="field"><span>المبرر</span><input value={justification} onChange={(e) => setJustification(e.target.value)} /></label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>إنشاء مسودة</button>
              <Link className="btn btn-outline-secondary" to="/hr/recruitment">رجوع للطلبات</Link>
            </div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/recruitment/new">+ طلب توظيف جديد</CreateLink>
        </div>
        {requests.loading ? <Loading /> : requests.error ? <ErrorBox message={requests.error} /> : (requests.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد طلبات توظيف بعد." />
        ) : (
          <DataTable
            columns={[
              { key: "c1", header: "العنوان", render: (r) => r.title },
              { key: "c2", header: "العدد", render: (r) => r.headcount },
              { key: "c3", header: "تم تعيينه", render: (r) => r.hired_count },
              {
                key: "c4",
                header: "الحالة",
                render: (r) => labelOfStatus(REQUEST_STATUS, r.status),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <><button type="button" className="btn btn-sm" onClick={() => { setSelectedRequest(r.id); setSelectedCandidate(null); }}>المرشحون</button>{" "}{r.status === "draft" && canApprove && (
                    <button type="button" className="btn btn-sm" disabled={busy} onClick={() => {
                      if (!window.confirm(`اعتماد طلب التوظيف «${r.title}»؟`)) return;
                      void run(() => apiPost(`/hr/recruitment-requests/${r.id}/approve/`, {}));
                    }}>اعتماد</button>
                  )}{" "}{r.status === "approved" && canEdit && <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void run(() => apiPost(`/hr/recruitment-requests/${r.id}/open/`, {}))}>فتح للترشيح</button>}{" "}{(r.status === "draft" || r.status === "approved" || r.status === "open") && canEdit && (
                    // الخادم يشترط hr:edit للإلغاء: بوابة canCreate كانت
                    // تُظهر الزر لمن لا يملكها (403) وتخفيه عمن يملكها.
                    <button type="button" className="btn btn-sm" disabled={busy} onClick={() => {
                      if (!window.confirm(`إلغاء طلب التوظيف «${r.title}»؟`)) return;
                      void run(() => apiPost(`/hr/recruitment-requests/${r.id}/cancel/`, {}));
                    }}>إلغاء</button>
                  )}</>
                ),
              },
            ]}
            rows={requests.data ?? []}
            rowKey={(r) => r.id}
            rowClassName={(r) => selectedRequest === r.id ? "row-selected" : undefined}
/>
        )}
      </Card>

      {selectedRequest && (
        <Card title="المرشحون">
          {canCreate && (
            <form className="form-grid" onSubmit={submitCandidate}>
              <label className="field"><span>اسم المرشح *</span><input value={candName} onChange={(e) => setCandName(e.target.value)} required /></label>
              <label className="field"><span>الهاتف</span><input value={candPhone} onChange={(e) => setCandPhone(e.target.value)} /></label>
              <label className="field"><span>البريد</span><input type="email" value={candEmail} onChange={(e) => setCandEmail(e.target.value)} /></label>
              <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إضافة مرشح</button></div>
            </form>
          )}
          {candidates.loading ? <Loading /> : (
            <DataTable
              columns={[
                { key: "c1", header: "الاسم", render: (c) => c.full_name },
                { key: "c2", header: "الهاتف", render: (c) => c.phone || "—" },
                {
                  key: "c3",
                  header: "الحالة",
                  render: (c) => labelOfStatus(CANDIDATE_STATUS, c.status),
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (c) => (
                    <><button type="button" className="btn btn-sm" onClick={() => setSelectedCandidate(c.id)}>المقابلات والعروض</button>{" "}{c.status !== "hired" && c.status !== "rejected" && canEdit && (
                      // بوابة الخادم هنا hr:edit لا hr:create.
                      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => {
                        if (!window.confirm(`رفض المرشح ${c.full_name}؟`)) return;
                        void run(() => apiPost(`/hr/recruitment-candidates/${c.id}/reject/`, {}));
                      }}>رفض</button>
                    )}</>
                  ),
                },
              ]}
              rows={candidates.data ?? []}
              rowKey={(c) => c.id}
              rowClassName={(c) => selectedCandidate === c.id ? "row-selected" : undefined}
/>
          )}
        </Card>
      )}

      {selectedCandidate && (
        <Card title="مقابلات وعروض المرشح">
          <h3 className="card-subtitle">المقابلات</h3>
          {interviews.loading ? <Loading /> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>الموعد</th><th>المقابِل</th><th>التقييم</th><th>الدرجة</th><th>النتيجة</th><th>إجراءات</th></tr></thead>
              <tbody>
                {(interviews.data ?? []).map((i) => (
                  <Fragment key={i.id}>
                    <tr>
                      <td className="nowrap">{fmtDateTimeDMY(i.scheduled_at)}</td><td>{i.interviewer_name || "—"}</td>
                      <td>{i.evaluation || "—"}</td><td>{i.score ?? "—"}</td>
                      <td>{i.result === "passed" ? "اجتاز" : i.result === "failed" ? "لم يجتز" : "لم تُقيَّم بعد"}</td>
                      <td>
                        {canEdit && i.result === "pending" && (
                          <Button variant="outline-primary" size="sm" type="button" onClick={() => {
                              setEvaluatingId(evaluatingId === i.id ? null : i.id);
                              setEvalScore(i.score == null ? "" : String(i.score));
                              setEvalResult("passed");
                              setEvalNotes(i.evaluation ?? "");
                            }}
                          >
                            {evaluatingId === i.id ? "إخفاء" : "تقييم"}
                          </Button>
                        )}
                      </td>
                    </tr>
                    {evaluatingId === i.id && (
                      <tr>
                        <td colSpan={6}>
                          <div className="form-grid">
                            <label className="field">
                              <span>الدرجة (من 100)</span>
                              <input type="number" min="0" max="100" step="0.01" value={evalScore} onChange={(e) => setEvalScore(e.target.value)} />
                            </label>
                            <label className="field">
                              <span>النتيجة *</span>
                              <select value={evalResult} onChange={(e) => setEvalResult(e.target.value)}>
                                <option value="passed">اجتاز</option>
                                <option value="failed">لم يجتز</option>
                              </select>
                            </label>
                            <label className="field">
                              <span>ملاحظات التقييم</span>
                              <input value={evalNotes} onChange={(e) => setEvalNotes(e.target.value)} />
                            </label>
                            <div className="form-actions">
                              <Button variant="primary" type="button" disabled={busy} onClick={() => {
                                  if (!window.confirm("حفظ تقييم المقابلة؟ لا يُعدَّل التقييم بعد الحفظ.")) return;
                                  void run(async () => {
                                    await apiPost(`/hr/recruitment-interviews/${i.id}/evaluate/`, {
                                      evaluation: evalNotes,
                                      score: evalScore === "" ? null : Number(evalScore),
                                      result: evalResult,
                                    });
                                    setEvaluatingId(null);
                                    interviews.setData(await apiGet(`/hr/recruitment-interviews/?candidate=${selectedCandidate}`));
                                  });
                                }}
                              >
                                حفظ التقييم
                              </Button>
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table></div>
          )}
          {canCreate && (
            <form className="form-grid" onSubmit={(e) => {
              e.preventDefault();
              void run(async () => {
                await apiPost(`/hr/recruitment-candidates/${selectedCandidate}/schedule-interview/`, {
                  scheduled_at: new Date(interviewAt).toISOString(), interviewer_name: interviewer,
                });
                setInterviewAt(""); setInterviewer("");
              });
            }}>
              <label className="field"><span>موعد المقابلة *</span><input type="datetime-local" value={interviewAt} onChange={(e) => setInterviewAt(e.target.value)} required /></label>
              <label className="field"><span>المقابِل</span><input value={interviewer} onChange={(e) => setInterviewer(e.target.value)} /></label>
              <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>جدولة مقابلة</button></div>
            </form>
          )}
          <h3 className="card-subtitle">العروض</h3>
          {offers.loading ? <Loading /> : (
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "الراتب",
                  numeric: true,
                  render: (o) => fmtMoney(o.salary),
                },
                {
                  key: "c2",
                  header: "بدء العمل",
                  render: (o) => fmtDateDMY(o.start_date),
                },
                {
                  key: "c3",
                  header: "الحالة",
                  render: (o) => labelOfStatus(OFFER_STATUS, o.status),
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (o) => (
                    <>{o.status === "sent" && canApprove && (
                      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { if (window.confirm("قبول العرض سيُنشئ ملف موظف للمرشح. متابعة؟")) void run(() => apiPost(`/hr/recruitment-offers/${o.id}/accept/`, {})); }}>
                        قبول وتحويل لموظف
                      </Button>
                    )}{" "}{o.status === "sent" && canCreate && (
                      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void run(() => apiPost(`/hr/recruitment-offers/${o.id}/decline/`, {}))}>رفض المرشح</button>
                    )}</>
                  ),
                },
              ]}
              rows={offers.data ?? []}
              rowKey={(o) => o.id}
/>
          )}
          {canCreate && (
            <form className="form-grid" onSubmit={(e) => {
              e.preventDefault();
              const branchName = (branches.data ?? []).find((b) => String(b.id) === offerBranch)?.name ?? "الفرع";
              if (
                !window.confirm(
                  `إصدار عرض للمرشح براتب ${fmtMoney(Number(offerSalary) || 0)}` +
                    ` يبدأ في ${offerStart} في ${branchName}؟ العرض يثبّت الراتب المقترح، وقبوله يُنشئ ملف موظف.`,
                )
              )
                return;
              void run(async () => {
                await apiPost(`/hr/recruitment-candidates/${selectedCandidate}/create-offer/`, {
                  salary: Number(offerSalary), start_date: offerStart, branch: Number(offerBranch),
                });
                setOfferSalary(""); setOfferStart("");
              });
            }}>
              <label className="field"><span>الراتب المعروض *</span><input type="number" step="0.01" min="0" value={offerSalary} onChange={(e) => setOfferSalary(e.target.value)} required /></label>
              <label className="field"><span>تاريخ بدء العمل *</span><DateInput value={offerStart} onChange={(v) => setOfferStart(v)} required /></label>
              <label className="field"><span>الفرع *</span>
                <select value={offerBranch} onChange={(e) => setOfferBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(branches.data ?? []).map((b) => <option key={b.id} value={String(b.id)}>{b.name}</option>)}
                </select></label>
              <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إصدار عرض</button></div>
            </form>
          )}
        </Card>
      )}
        </>
      )}
    </div>
  );
}
