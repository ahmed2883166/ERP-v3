import { useState, type FormEvent } from "react";
import {
  apiGet,
  assetsApi,
  companyIdOf,
  fmtMoney,
  type Asset,
  type AssetCategory,
  type Branch,
  type Partner,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

const STATUS_LABELS: Record<string, string> = {
  ACTIVE: "نشط",
  DISPOSED: "مستبعد",
};

const SOURCE_LABELS: Record<string, string> = {
  NONE: "لم يُقتنَ بعد",
  CASH: "نقدي (خزينة/بنك)",
  SUPPLIER_INVOICE: "فاتورة مورّد",
};

export default function RegisterPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("assets:create");
  const canPost = hasPerm("assets:post");
  const companyId = companyIdOf(user);

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const [name, setName] = useState("");
  const [branch, setBranch] = useState("");
  const [category, setCategory] = useState("");
  const [acqDate, setAcqDate] = useState(today());
  const [cost, setCost] = useState("");
  const [salvage, setSalvage] = useState("0");
  const [life, setLife] = useState("60");
  const [location, setLocation] = useState("");
  const [custodian, setCustodian] = useState("");

  // اقتناء نقدي / فاتورة
  const [acqTreasury, setAcqTreasury] = useState("");
  const [acqSupplier, setAcqSupplier] = useState("");
  const [acqAmount, setAcqAmount] = useState("");
  const [acqInvoiceDate, setAcqInvoiceDate] = useState(today());

  // استبعاد / استبدال
  const [disposalDate, setDisposalDate] = useState(today());
  const [proceeds, setProceeds] = useState("0");
  const [disposalTreasury, setDisposalTreasury] = useState("");
  const [oldComponent, setOldComponent] = useState("");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");
  const [newCost, setNewCost] = useState("");
  const [newLife, setNewLife] = useState("60");
  const [purchaseSource, setPurchaseSource] = useState("CASH");
  const [replaceTreasury, setReplaceTreasury] = useState("");
  const [replaceSupplier, setReplaceSupplier] = useState("");
  const [isWarranty, setIsWarranty] = useState(false);
  const [valuation, setValuation] = useState("");

  const assets = useLoad<Asset[]>(
    () => assetsApi.assets.list(companyId ?? 0),
    [companyId],
  );
  const categories = useLoad<AssetCategory[]>(
    () => assetsApi.categories.list(companyId ?? 0),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}`),
    [companyId],
  );
  const schedule = useLoad(
    () =>
      selectedId != null
        ? assetsApi.assets.schedule(selectedId)
        : Promise.resolve(null),
    [selectedId],
  );

  const refresh = async () => {
    assets.setData(await assetsApi.assets.list(companyId ?? 0));
  };

  const selected = (assets.data ?? []).find((a) => a.id === selectedId) ?? null;

  const submitAsset = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const created = await assetsApi.assets.create({
        company: companyId,
        branch: Number(branch),
        category: Number(category),
        name_ar: name,
        acquisition_date: acqDate,
        original_cost: Number(cost),
        salvage_value: Number(salvage || "0"),
        useful_life_months: Number(life),
        location,
        custodian,
      });
      setSuccess(`أُنشئ الأصل ${created.code} — سجّل اقتناءه من بطاقته أدناه.`);
      setName("");
      setCost("");
      setLocation("");
      setCustodian("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الأصل");
    } finally {
      setSaving(false);
    }
  };

  const runAction = async (
    fn: () => Promise<unknown>,
    okMsg: string,
  ) => {
    setActionError(null);
    setSuccess(null);
    try {
      await fn();
      setSuccess(okMsg);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    }
  };

  return (
    <div>
      <PageHeader
        title="سجل الأصول الثابتة"
        subtitle="الأصول ومكوناتها، الاقتناء نقدًا من أي حساب خزينة أو بنك أو بفاتورة مورّد، والاستبعاد والاستبدال"
      />
      {success && <div className="alert alert-success">{success}</div>}

      {canCreate && (
        <Card title="أصل جديد">
          <ErrorBox message={formError} />
          <form onSubmit={submitAsset} className="form-grid">
            <label>
              اسم الأصل
              <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            <label>
              الفرع
              <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                <option value="">— اختر —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>{b.name}</option>
                ))}
              </select>
            </label>
            <label>
              الفئة
              <select value={category} onChange={(e) => setCategory(e.target.value)} required>
                <option value="">— اختر —</option>
                {(categories.data ?? []).map((c) => (
                  <option key={c.id} value={c.id}>{c.name_ar}</option>
                ))}
              </select>
            </label>
            <label>
              تاريخ الاقتناء
              <input type="date" value={acqDate} onChange={(e) => setAcqDate(e.target.value)} required />
            </label>
            <label>
              التكلفة الأصلية
              <input type="number" min="0" step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} required />
            </label>
            <label>
              القيمة التخريدية
              <input type="number" min="0" step="0.01" value={salvage} onChange={(e) => setSalvage(e.target.value)} />
            </label>
            <label>
              العمر الإنتاجي (شهر)
              <input type="number" min="1" value={life} onChange={(e) => setLife(e.target.value)} required />
            </label>
            <label>
              الموقع
              <input value={location} onChange={(e) => setLocation(e.target.value)} />
            </label>
            <label>
              العهدة / المسؤول
              <input value={custodian} onChange={(e) => setCustodian(e.target.value)} />
            </label>
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "إنشاء الأصل"}
            </button>
          </form>
        </Card>
      )}

      <Card title="الأصول">
        {assets.loading ? (
          <Loading />
        ) : assets.error ? (
          <ErrorBox message={assets.error} />
        ) : (assets.data ?? []).length === 0 ? (
          <p className="muted">لا توجد أصول بعد — أنشئ أول أصل من النموذج أعلاه.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الكود</th>
                  <th>الاسم</th>
                  <th>الفئة</th>
                  <th>التكلفة</th>
                  <th>مجمع الإهلاك</th>
                  <th>القيمة الدفترية</th>
                  <th>القسط الشهري</th>
                  <th>الاقتناء</th>
                  <th>الحالة</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(assets.data ?? []).map((a) => (
                  <tr key={a.id} className={selectedId === a.id ? "row-selected" : ""}>
                    <td>{a.code}</td>
                    <td>{a.name_ar}</td>
                    <td>{a.category_name}</td>
                    <td>{fmtMoney(a.original_cost)}</td>
                    <td>{fmtMoney(a.accumulated_depreciation)}</td>
                    <td>{fmtMoney(a.net_book_value)}</td>
                    <td>{fmtMoney(a.monthly_amount)}</td>
                    <td>{a.is_acquired ? SOURCE_LABELS[a.acquisition_source] ?? "مُقتنى" : "—"}</td>
                    <td>{STATUS_LABELS[a.status] ?? a.status}</td>
                    <td>
                      <button
                        className="btn btn-sm btn-outline-primary"
                        onClick={() => setSelectedId(a.id)}
                      >
                        التفاصيل
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected && (
        <Card title={`بطاقة الأصل ${selected.code} — ${selected.name_ar}`}>
          <ErrorBox message={actionError} />
          <p className="muted">
            المكونات:{" "}
            {(selected.components ?? []).length === 0
              ? "بلا مكونات (التكلفة كلها في الجزء الأساسي)"
              : (selected.components ?? [])
                  .map((c) => `${c.code} — ${c.name_ar} (${fmtMoney(c.original_cost)}، ${c.status === "ACTIVE" ? "نشط" : "مستبعد/مستبدَل"})`)
                  .join("، ")}
          </p>

          {canPost && !selected.is_acquired && (
            <div className="form-grid">
              <h3>تسجيل الاقتناء</h3>
              <label>
                حساب الخزينة / البنك (اقتناء نقدي — أي حساب نشط)
                <select value={acqTreasury} onChange={(e) => setAcqTreasury(e.target.value)}>
                  <option value="">— اختر —</option>
                  {(treasuryAccounts.data ?? []).map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} ({t.kind === "BANK" ? "بنك" : "صندوق"}) — {fmtMoney(t.current_balance)}
                      </option>
                    ))}
                </select>
              </label>
              <button
                className="btn btn-primary"
                disabled={!acqTreasury}
                onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.acquireCash(selected.id, {
                        treasury_account: Number(acqTreasury),
                      }),
                    "تم تسجيل الاقتناء النقدي: مدين الأصول الثابتة / دائن الخزينة.",
                  )
                }
              >
                اقتناء نقدي
              </button>
              <label>
                المورّد (اقتناء بفاتورة آجلة)
                <select value={acqSupplier} onChange={(e) => setAcqSupplier(e.target.value)}>
                  <option value="">— اختر —</option>
                  {(suppliers.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>{s.name}</option>
                  ))}
                </select>
              </label>
              <label>
                مبلغ الفاتورة
                <input type="number" min="0" step="0.01" value={acqAmount} onChange={(e) => setAcqAmount(e.target.value)} />
              </label>
              <label>
                تاريخ الفاتورة
                <input type="date" value={acqInvoiceDate} onChange={(e) => setAcqInvoiceDate(e.target.value)} />
              </label>
              <button
                className="btn btn-primary"
                disabled={!acqSupplier || !acqAmount}
                onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.acquireInvoice(selected.id, {
                        supplier: Number(acqSupplier),
                        amount: Number(acqAmount),
                        invoice_date: acqInvoiceDate,
                      }),
                    "تم ترحيل فاتورة المورّد: مدين الأصول الثابتة / دائن الموردين.",
                  )
                }
              >
                اقتناء بفاتورة مورّد
              </button>
            </div>
          )}

          {canPost && selected.is_acquired && selected.status === "ACTIVE" && (
            <div className="form-grid">
              <h3>استبعاد الأصل كله</h3>
              <p className="muted">
                يُرحَّل أولًا القسط الجزئي حتى تاريخ الاستبعاد، ثم قيد الاستبعاد
                (مجمع الإهلاك + ربح/خسارة مقابل التكلفة).
              </p>
              <label>
                تاريخ الاستبعاد
                <input type="date" value={disposalDate} onChange={(e) => setDisposalDate(e.target.value)} />
              </label>
              <label>
                متحصلات البيع (0 = إتلاف بلا مقابل)
                <input type="number" min="0" step="0.01" value={proceeds} onChange={(e) => setProceeds(e.target.value)} />
              </label>
              <label>
                حساب الخزينة للمتحصلات
                <select value={disposalTreasury} onChange={(e) => setDisposalTreasury(e.target.value)}>
                  <option value="">— بلا متحصلات —</option>
                  {(treasuryAccounts.data ?? []).map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </label>
              <button
                className="btn btn-danger"
                onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.dispose(selected.id, {
                        disposal_date: disposalDate,
                        proceeds: Number(proceeds || "0"),
                        treasury_account: disposalTreasury
                          ? Number(disposalTreasury)
                          : null,
                      }),
                    "تم استبعاد الأصل وترحيل قيده.",
                  )
                }
              >
                استبعاد الأصل
              </button>

              {(selected.components ?? []).some((c) => c.status === "ACTIVE") && (
                <>
                  <h3>استبدال مكوّن</h3>
                  <p className="muted">
                    يُرحَّل قسط المكوّن القديم الجزئي، ثم رجل الشراء (نقدي أو
                    فاتورة مورّد أو ضمان بتقييم صريح)، ثم تقاعد القديم.
                  </p>
                  <label>
                    المكوّن القديم
                    <select value={oldComponent} onChange={(e) => setOldComponent(e.target.value)}>
                      <option value="">— اختر —</option>
                      {(selected.components ?? [])
                        .filter((c) => c.status === "ACTIVE")
                        .map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.code} — {c.name_ar}
                          </option>
                        ))}
                    </select>
                  </label>
                  <label>
                    كود المكوّن الجديد
                    <input value={newCode} onChange={(e) => setNewCode(e.target.value)} />
                  </label>
                  <label>
                    اسم المكوّن الجديد
                    <input value={newName} onChange={(e) => setNewName(e.target.value)} />
                  </label>
                  <label>
                    تكلفة المكوّن الجديد
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={newCost}
                      onChange={(e) => setNewCost(e.target.value)}
                      disabled={isWarranty}
                    />
                  </label>
                  <label>
                    العمر (شهر)
                    <input type="number" min="1" value={newLife} onChange={(e) => setNewLife(e.target.value)} />
                  </label>
                  <label>
                    مصدر الشراء
                    <select value={purchaseSource} onChange={(e) => setPurchaseSource(e.target.value)}>
                      <option value="CASH">نقدي (خزينة/بنك)</option>
                      <option value="SUPPLIER_INVOICE">فاتورة مورّد</option>
                      <option value="WARRANTY">ضمان</option>
                    </select>
                  </label>
                  {purchaseSource === "CASH" && (
                    <label>
                      حساب الخزينة
                      <select value={replaceTreasury} onChange={(e) => setReplaceTreasury(e.target.value)}>
                        <option value="">— اختر —</option>
                        {(treasuryAccounts.data ?? []).map((t) => (
                          <option key={t.id} value={t.id}>{t.name}</option>
                        ))}
                      </select>
                    </label>
                  )}
                  {purchaseSource === "SUPPLIER_INVOICE" && (
                    <label>
                      المورّد
                      <select value={replaceSupplier} onChange={(e) => setReplaceSupplier(e.target.value)}>
                        <option value="">— اختر —</option>
                        {(suppliers.data ?? []).map((s) => (
                          <option key={s.id} value={s.id}>{s.name}</option>
                        ))}
                      </select>
                    </label>
                  )}
                  {purchaseSource === "WARRANTY" && (
                    <>
                      <label>
                        <input
                          type="checkbox"
                          checked={isWarranty}
                          onChange={(e) => setIsWarranty(e.target.checked)}
                        />{" "}
                        استبدال ضمان (بلا مقابل نقدي)
                      </label>
                      <label>
                        قيمة التقييم الصريحة (إلزامية للضمان)
                        <input type="number" min="0" step="0.01" value={valuation} onChange={(e) => setValuation(e.target.value)} />
                      </label>
                    </>
                  )}
                  <button
                    className="btn btn-primary"
                    disabled={!oldComponent || !newCode || !newName}
                    onClick={() =>
                      runAction(
                        () =>
                          assetsApi.assets.replaceComponent(selected.id, {
                            old_component: Number(oldComponent),
                            replacement_date: today(),
                            new_code: newCode,
                            new_name: newName,
                            new_cost: Number(newCost || "0"),
                            new_life_months: Number(newLife),
                            purchase_source: purchaseSource,
                            treasury_account: replaceTreasury
                              ? Number(replaceTreasury)
                              : undefined,
                            supplier: replaceSupplier
                              ? Number(replaceSupplier)
                              : undefined,
                            is_warranty: purchaseSource === "WARRANTY" && isWarranty,
                            valuation_amount: valuation ? Number(valuation) : undefined,
                          }),
                        "تم استبدال المكوّن وترحيل قيدي الشراء والتقاعد.",
                      )
                    }
                  >
                    استبدال المكوّن
                  </button>
                </>
              )}
            </div>
          )}

          {schedule.loading ? (
            <Loading />
          ) : schedule.data ? (
            <div>
              <h3>جدول الإهلاك</h3>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الوحدة</th>
                      <th>التكلفة</th>
                      <th>القسط الشهري</th>
                      <th>المجمع</th>
                      <th>المتبقي القابل للإهلاك</th>
                    </tr>
                  </thead>
                  <tbody>
                    {schedule.data.units.map((u) => (
                      <tr key={u.component ?? "base"}>
                        <td>{u.component_name}</td>
                        <td>{fmtMoney(u.cost)}</td>
                        <td>{fmtMoney(u.monthly_amount)}</td>
                        <td>{fmtMoney(u.accumulated)}</td>
                        <td>{fmtMoney(u.remaining_depreciable)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}
        </Card>
      )}
    </div>
  );
}
