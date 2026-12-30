import { useEffect, useState } from "react";
import { apiGet, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader,
  DataTable,
} from "../../components/ui";
import { Button } from "../../components/Button";
import { JournalEntryCard } from "../../components/JournalEntryCard";
import { usePermissions } from "../../permissions";
import { DateInput } from "../../components/DateInput";

// مخصص الإجازات: الالتزام المتراكم على الشركة مقابل ما رُحّل فعليًا حتى تاريخ.
// الشاشة تعرض الفرق لكل موظف قبل الترحيل (نفس أرقام مانع الإقفال)، وزر واحد
// يرقّم الفرق — وإلا كان المانع يوقف الإقفال بلا طريق مسدود في الواجهة.

type ProvisionRow = {
  employee_code: string;
  employee_name: string;
  target: string;
  posted: string;
  delta: string;
};

type ProvisionPreview = {
  as_of: string;
  rows: ProvisionRow[];
  total_delta: string;
};

type ProvisionPostResult = {
  as_of: string;
  entry_id: number | null;
  rows: { employee_id: number; employee_code: string; target: string; delta: string }[];
};

function todayIso(): string {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

export function LeaveProvisionPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("hr:post");
  const { user } = useAuth();
  const companyId = companyIdOf(user);

  const [asOf, setAsOf] = useState(todayIso());
  const [data, setData] = useState<ProvisionPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [posting, setPosting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  // القيد المرحَّل يُفتح بسطوره من نفس الشاشة.
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const result = await apiGet<ProvisionPreview>(
        `/hr/employees/leave-provision/?company=${companyId}&as_of=${asOf}`,
      );
      setData(result);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل مخصص الإجازات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId, asOf]);

  const post = async () => {
    if (!canPost) return;
    setPosting(true);
    setError(null);
    setFlash(null);
    try {
      const result = await apiPost<ProvisionPostResult>(
        `/hr/employees/leave-provision/?company=${companyId}`,
        { as_of: asOf },
      );
      setJournalFor(result.entry_id ?? null);
      setFlash(
        result.entry_id
          ? `تم ترحيل فرق المخصص حتى ${result.as_of} — قيد رقم ${result.entry_id}.`
          : `لا يوجد فرق حتى ${result.as_of}؛ المخصص مطابق بالفعل.`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر ترحيل مخصص الإجازات");
    } finally {
      setPosting(false);
    }
  };

  const rows = data?.rows ?? [];

  return (
    <div>
      <PageHeader
        title="مخصص الإجازات"
        subtitle="رصيد الإجازات المتراكم مقابل ما رُحّل"
      />
      <ErrorBox message={error} />
      {flash ? (
        <div className="alert alert-success" role="status">
          {flash}
        </div>
      ) : null}

      <Card title="حتى تاريخ">
        <div className="form-row">
          <label htmlFor="provision-as-of">التاريخ</label>
          <DateInput
            id="provision-as-of"
            value={asOf}
            onChange={setAsOf}
            ariaLabel="التاريخ"
          />
          <Button type="button" onClick={() => void load()} disabled={loading}>
            تحديث
          </Button>
          {canPost ? (
            <Button type="button" onClick={() => void post()} disabled={posting || loading || rows.length === 0}>
              {posting ? "جارٍ الترحيل…" : "ترحيل فرق المخصص"}
            </Button>
          ) : null}
        </div>
        {data ? (
          <p className="muted">
            إجمالي الفرق المستحق الترحيل: <strong>{data.total_delta}</strong>
          </p>
        ) : null}
      </Card>

      {loading ? (
        <Loading />
      ) : rows.length === 0 ? (
        <Card title="لا فروق">
          <p>المخصص المرحَّل مطابق للالتزام المحسوب حتى هذا التاريخ.</p>
        </Card>
      ) : (
        <Card title="الموظفون عليهم فرق">
          <DataTable
            columns={[
              { key: "c1", header: "الكود", render: (row) => row.employee_code },
              { key: "c2", header: "الموظف", render: (row) => row.employee_name },
              { key: "c3", header: "الالتزام المحسوب", render: (row) => row.target },
              { key: "c4", header: "المرحَّل", render: (row) => row.posted },
              { key: "c5", header: "الفرق", render: (row) => row.delta },
            ]}
            rows={rows}
            rowKey={(row) => row.employee_code}
  tableClassName="table--mobile-cards"
/>
          <p className="muted">
            الترحيل يقيد الفرق في 6200 مصروفًا مقابل 2120 مخصصًا (أو العكس عند نقص المخصص)، ويُوسم لكل
            موظف حتى لا يختلط ببقية المستحقات.
          </p>
        </Card>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد مخصص الإجازات" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}

export default LeaveProvisionPage;
