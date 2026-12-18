// ضريبة المرتبات: الإعفاء وشرائح الضريبة كإصدارات مؤرخة، بدل خانة JSON.
// الإصدار العام (المبذور) مرجع، وإصدار الشركة يتقدّم عليه ويقرأه المحرك أولًا.
import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Employee,
  type TaxBracketGroup,
  type TaxSettings,
  type TaxSettingsPreview,
  type TaxVersion,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader } from "../../components/ui";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY, todayISO } from "../../dates";

interface GroupForm {
  income_max: string;
  brackets: { up_to: string; rate: string }[];
}

interface VersionForm {
  valid_from: string;
  valid_to: string;
  annual_personal_exemption: string;
  groups: GroupForm[];
}

function groupsToForm(groups: TaxBracketGroup[]): GroupForm[] {
  return groups.map((group) => ({
    income_max: group.income_max ?? "",
    brackets: group.brackets.map((bracket) => ({
      up_to: bracket.up_to ?? "",
      rate: bracket.rate,
    })),
  }));
}

function groupsToPayload(groups: GroupForm[]): TaxBracketGroup[] {
  return groups.map((group) => ({
    income_max: group.income_max === "" ? null : group.income_max,
    brackets: group.brackets.map((bracket) => ({
      up_to: bracket.up_to === "" ? null : bracket.up_to,
      rate: bracket.rate,
    })),
  }));
}

export default function TaxSettingsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // إصدار الجدول الضريبي نظامي ويؤثر على مرتبات كل الشركة: الحارس الأضيق
  // (سوبر يوزر + الصلاحيتين) — كان في Rules.tsx superuser فقط قبل نقله هنا.
  const canEdit = user?.is_superuser === true && hasPerm("hr:create") && hasPerm("hr:edit");

  const [settings, setSettings] = useState<TaxSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [mode, setMode] = useState<"view" | "new" | "edit">("view");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<VersionForm>({
    valid_from: todayISO(),
    valid_to: "",
    annual_personal_exemption: "0",
    groups: [{ income_max: "", brackets: [{ up_to: "", rate: "0" }] }],
  });

  const [employees, setEmployees] = useState<Employee[]>([]);
  const [previewEmployee, setPreviewEmployee] = useState("");
  const [previewDate, setPreviewDate] = useState(todayISO());
  const [preview, setPreview] = useState<TaxSettingsPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      setSettings(await hrApi.taxSettings.get(companyId ?? 0));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل إعدادات الضريبة");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  useEffect(() => {
    void (async () => {
      try {
        setEmployees(await apiGet<Employee[]>(`/hr/employees/?company=${companyId ?? 0}`));
      } catch {
        setEmployees([]);
      }
    })();
  }, [companyId]);

  const versions = settings?.versions ?? [];
  const current = useMemo(
    () => versions.find((version) => version.id === settings?.current_id) ?? versions[0] ?? null,
    [versions, settings],
  );

  const startNew = () => {
    const source = current;
    setMode("new");
    setEditingId(null);
    setForm({
      valid_from: todayISO(),
      valid_to: "",
      annual_personal_exemption: source?.annual_personal_exemption ?? "0",
      groups: source ? groupsToForm(source.bracket_groups) : [{ income_max: "", brackets: [{ up_to: "", rate: "0" }] }],
    });
  };

  const startEdit = (version: TaxVersion) => {
    setMode("edit");
    setEditingId(version.id);
    setForm({
      valid_from: version.valid_from,
      valid_to: version.valid_to ?? "",
      annual_personal_exemption: version.annual_personal_exemption,
      groups: groupsToForm(version.bracket_groups),
    });
  };

  const setGroup = (index: number, patch: Partial<GroupForm>) =>
    setForm((previous) => ({
      ...previous,
      groups: previous.groups.map((group, position) => (position === index ? { ...group, ...patch } : group)),
    }));

  const setBracket = (groupIndex: number, bracketIndex: number, patch: Partial<{ up_to: string; rate: string }>) =>
    setForm((previous) => ({
      ...previous,
      groups: previous.groups.map((group, position) =>
        position === groupIndex
          ? {
              ...group,
              brackets: group.brackets.map((bracket, index) =>
                index === bracketIndex ? { ...bracket, ...patch } : bracket,
              ),
            }
          : group,
      ),
    }));

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const body = {
        valid_from: form.valid_from,
        valid_to: form.valid_to || null,
        annual_personal_exemption: form.annual_personal_exemption,
        bracket_groups: groupsToPayload(form.groups),
      };
      if (mode === "edit" && editingId) {
        await hrApi.taxSettings.update(editingId, body);
        setFlash("تم حفظ تعديل إصدار الضريبة.");
      } else {
        await hrApi.taxSettings.create(body);
        setFlash("تمت إضافة إصدار ضريبة جديد بتاريخ سريانه.");
      }
      setMode("view");
      setEditingId(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ إصدار الضريبة");
    } finally {
      setSaving(false);
    }
  };

  const runPreview = async () => {
    if (!previewEmployee) return;
    setPreviewError(null);
    try {
      setPreview(await hrApi.taxSettings.preview(Number(previewEmployee), previewDate));
    } catch (err) {
      setPreview(null);
      setPreviewError(err instanceof Error ? err.message : "تعذّر حساب المعاينة");
    }
  };

  return (
    <div>
      <PageHeader
        title="ضريبة المرتبات"
        subtitle="الإعفاء الشخصي وشرائح الضريبة كإصدارات مؤرخة — الحساب على الخادم، والشاشة تعرض فقط"
      />

      {flash && (
        <div className="success-box" role="status">
          {flash}
        </div>
      )}
      <ErrorBox message={error} />

      {loading ? (
        <Loading />
      ) : (
        <>
          <Card title="الإصدار الساري">
            {current ? (
              <>
                <div className="form-grid">
                  <div className="field">
                    <span>الإعفاء الشخصي السنوي</span>
                    <strong>{fmtMoney(current.annual_personal_exemption)}</strong>
                  </div>
                  <div className="field">
                    <span>سارية من</span>
                    <strong>{fmtDateDMY(current.valid_from)}</strong>
                  </div>
                  <div className="field">
                    <span>سارية حتى</span>
                    <strong>{current.valid_to ? fmtDateDMY(current.valid_to) : "مفتوحة"}</strong>
                  </div>
                  <div className="field">
                    <span>المصدر</span>
                    <strong>{current.scope === "company" ? "إصدار الشركة" : "الإصدار العام"}</strong>
                  </div>
                </div>
                {current.bracket_groups.length > 1 && (
                  <p className="muted small" style={{ marginTop: "0.75rem" }}>
                    الإصدار فيه {current.bracket_groups.length} مجموعات شرائح: تسقط الشرائح الدنيا تدريجيًا مع
                    ارتفاع الدخل السنوي (قاعدة الـ600 ألف في مصر). المجموعة المنطبقة تُختار على الخادم.
                  </p>
                )}
                {canEdit && (
                  <div className="form-actions">
                    {current.scope === "company" && !current.locked && (
                      <Button variant="outline-secondary" type="button" onClick={() => startEdit(current)}>
                        تعديل الإصدار
                      </Button>
                    )}
                    <Button variant="primary" type="button" onClick={startNew}>
                      إصدار جديد بتاريخ سريان
                    </Button>
                  </div>
                )}
                {current.scope === "global" && (
                  <p className="muted small">
                    هذا هو الإصدار المبذور من حزمة البلد. تعديل أرقامك يبدأ من «إصدار جديد» — إصدار الشركة
                    يتقدّم على العام في الاحتساب.
                  </p>
                )}
              </>
            ) : (
              <p className="muted">لا يوجد إصدار ضريبة. أضف إصدارًا بشرائحه وتاريخ سريانه.</p>
            )}
          </Card>

          {mode !== "view" && (
            <Card title={mode === "edit" ? "تعديل إصدار الضريبة" : "إصدار ضريبة جديد"}>
              <form onSubmit={save}>
                <div className="form-grid">
                  <label className="field">
                    <span>سارية من *</span>
                    <DateInput
                      value={form.valid_from}
                      onChange={(value) => setForm({ ...form, valid_from: value })}
                      required
                    />
                  </label>
                  <label className="field">
                    <span>سارية حتى (فارغ = مفتوحة)</span>
                    <DateInput value={form.valid_to} onChange={(value) => setForm({ ...form, valid_to: value })} />
                  </label>
                  <label className="field">
                    <span>الإعفاء الشخصي السنوي *</span>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      required
                      value={form.annual_personal_exemption}
                      onChange={(event) => setForm({ ...form, annual_personal_exemption: event.target.value })}
                    />
                  </label>
                </div>

                <div className="table-wrap" style={{ marginTop: "1rem", maxHeight: "none" }}>
                  <table className="table" style={{ tableLayout: "fixed" }}>
                    <colgroup>
                      <col style={{ width: "34%" }} />
                      <col style={{ width: "30%" }} />
                      <col style={{ width: "18%" }} />
                      <col style={{ width: "18%" }} />
                    </colgroup>
                    <thead>
                      <tr>
                        <th>المجموعة</th>
                        <th className="num">حتى (سنوي)</th>
                        <th className="num">النسبة %</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {form.groups.map((group, groupIndex) =>
                        group.brackets.map((bracket, bracketIndex) => (
                          <tr key={`${groupIndex}-${bracketIndex}`}>
                            <td>
                              {bracketIndex === 0 && (
                                <>
                                <input
                                  type="number"
                                  step="0.01"
                                  min="0"
                                  placeholder="بلا حد"
                                  value={group.income_max}
                                  onChange={(event) => setGroup(groupIndex, { income_max: event.target.value })}
                                  title="تنطبق المجموعة حتى هذا الدخل السنوي (فارغ = بلا حد)"
                                />
                                {form.groups.length > 1 && (
                                  <Button
                                    variant="outline-secondary"
                                    size="sm"
                                    type="button"
                                    onClick={() =>
                                      setForm((previous) => ({
                                        ...previous,
                                        groups: previous.groups.filter((_, position) => position !== groupIndex),
                                      }))
                                    }
                                  >
                                    حذف المجموعة
                                  </Button>
                                )}
                                </>
                              )}
                            </td>
                            <td>
                              <input
                                type="number"
                                step="0.01"
                                min="0"
                                placeholder="بلا حد (مفتوحة)"
                                value={bracket.up_to}
                                onChange={(event) =>
                                  setBracket(groupIndex, bracketIndex, { up_to: event.target.value })
                                }
                              />
                            </td>
                            <td>
                              <input
                                type="number"
                                step="0.01"
                                min="0"
                                max="100"
                                value={bracket.rate}
                                onChange={(event) => setBracket(groupIndex, bracketIndex, { rate: event.target.value })}
                              />
                            </td>
                            <td>
                              {group.brackets.length > 1 && (
                                <Button
                                  variant="outline-secondary"
                                  size="sm"
                                  type="button"
                                  onClick={() =>
                                    setGroup(groupIndex, {
                                      brackets: group.brackets.filter((_, position) => position !== bracketIndex),
                                    })
                                  }
                                >
                                  حذف
                                </Button>
                              )}
                            </td>
                          </tr>
                        )),
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="form-actions">
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() =>
                      setGroup(form.groups.length - 1, {
                        brackets: [...form.groups[form.groups.length - 1].brackets, { up_to: "", rate: "0" }],
                      })
                    }
                  >
                    + شريحة
                  </Button>
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() =>
                      setForm((previous) => ({
                        ...previous,
                        groups: [...previous.groups, { income_max: "", brackets: [{ up_to: "", rate: "0" }] }],
                      }))
                    }
                  >
                    + مجموعة
                  </Button>
                </div>
                <p className="muted small">
                  آخر شريحة في كل مجموعة تُترك بلا حد أعلى. حدود الشرائح والمجموعات تصاعدية، والنسب بين صفر
                  و100 — والخادم يرفض أي إصدار غير مكتمل برسالة عربية.
                </p>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={saving}>
                    {saving ? "جارٍ الحفظ…" : "حفظ"}
                  </Button>
                  <Button
                    variant="outline-secondary"
                    type="button"
                    onClick={() => {
                      setMode("view");
                      setEditingId(null);
                    }}
                  >
                    إلغاء
                  </Button>
                </div>
              </form>
            </Card>
          )}

          {mode === "view" && current && (
            <Card title="شرائح الإصدار الساري">
              <div className="table-wrap" style={{ maxHeight: "none" }}>
                <table className="table" style={{ tableLayout: "fixed" }}>
                  <colgroup>
                    <col style={{ width: "30%" }} />
                    <col style={{ width: "45%" }} />
                    <col style={{ width: "25%" }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>المجموعة</th>
                      <th className="num">حتى (سنوي)</th>
                      <th className="num">النسبة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {current.bracket_groups.map((group, groupIndex) =>
                      group.brackets.map((bracket, bracketIndex) => (
                        <tr key={`${groupIndex}-${bracketIndex}`}>
                          <td className="num">{group.income_max ? fmtMoney(group.income_max) : "أعلى من الكل"}</td>
                          <td className="num">{bracket.up_to ? fmtMoney(bracket.up_to) : "بلا حد"}</td>
                          <td className="num">{bracket.rate}%</td>
                        </tr>
                      )),
                    )}
                  </tbody>
                </table>
              </div>
              <p className="muted small">
                عمود «المجموعة» هو حد الدخل السنوي التي تنطبق عليه المجموعة: كل مجموعة تحذف الشريحة الدنيا
                تدريجيًا مع ارتفاع الدخل (قاعدة الـ600 ألف في مصر). المجموعة المنطبقة تُختار على الخادم.
              </p>
            </Card>
          )}

          <Card title="الربط ببند الاستقطاع">
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th>طريقة الاحتساب</th>
                    <th>يقرأ من</th>
                    <th>الحالة</th>
                  </tr>
                </thead>
                <tbody>
                  {(settings?.components ?? []).map((component) => (
                    <tr key={component.id}>
                      <td>
                        {component.code} — {component.name_ar}
                      </td>
                      <td>ضريبة شرائح حسب القواعد</td>
                      <td>الإصدار الساري في تاريخ الدورة</td>
                      <td>{component.is_active ? "نشط" : "موقوف"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted small">
              الضريبة تُحسب على الوعاء السنوي (الأجر الشهري الخاضع بعد التأمينات × 12 − الإعفاء)، ثم تُقسم على
              12. ومكافأة خاضعة للضريبة تُحسب فرقًا سنويًا في شهر صرفها.
            </p>
          </Card>

          <Card title="معاينة على الخادم">
            <div className="form-grid">
              <label className="field">
                <span>موظف</span>
                <select value={previewEmployee} onChange={(event) => setPreviewEmployee(event.target.value)}>
                  <option value="">— اختر موظفًا —</option>
                  {employees.map((employee) => (
                    <option key={employee.id} value={String(employee.id)}>
                      {employee.code} — {employee.full_name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>تاريخ الاحتساب</span>
                <DateInput value={previewDate} onChange={setPreviewDate} />
              </label>
            </div>
            <ErrorBox message={previewError} />
            <div className="form-actions">
              <Button variant="outline-secondary" type="button" onClick={runPreview} disabled={!previewEmployee}>
                احسب المعاينة
              </Button>
            </div>
            {preview && (
              <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
                <table className="table">
                  <tbody>
                    <tr>
                      <th>الراتب الأساسي</th>
                      <td className="num">{fmtMoney(preview.basic_salary)}</td>
                    </tr>
                    <tr>
                      <th>حصة الموظف في التأمينات</th>
                      <td className="num">{fmtMoney(preview.insurance_share)}</td>
                    </tr>
                    <tr>
                      <th>الوعاء الشهري الخاضع</th>
                      <td className="num">{fmtMoney(preview.monthly_taxable)}</td>
                    </tr>
                    <tr>
                      <th>الوعاء السنوي بعد الإعفاء</th>
                      <td className="num">{fmtMoney(preview.annual_taxable)}</td>
                    </tr>
                    <tr>
                      <th>الضريبة الشهرية</th>
                      <td className="num">{fmtMoney(preview.monthly_tax)}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
