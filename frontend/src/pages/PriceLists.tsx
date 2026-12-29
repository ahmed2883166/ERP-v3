// قوائم الأسعار: قائمة مسماة ببنود وأسعار، وخصومات على ثلاثة مستويات:
// خصم القائمة (نسبة/مبلغ على إجمالي المستند)، خصم البند (نسبة/مبلغ)،
// وشرائح كمية لكل بند (من كمية ← إلى كمية + خصم). السعر والخصم يُحلّان
// في فاتورة البيع من القائمة السارية — قائمة العميل أولًا ثم العامة.
import { Fragment, useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  apiPut,
  companyIdOf,
  fmtMoney,
  type PriceList,
  type PriceListDiscountType,
  type PriceListLine,
  type PriceListTier,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink, StatusBadge } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { useLookups } from "./commercial";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { SearchSelect } from "../components/SearchSelect";

interface TierDraft {
  min_quantity: string;
  max_quantity: string;
  discount_type: "PERCENT" | "AMOUNT";
  discount_value: string;
}

interface LineDraft {
  product: string;
  price: string;
  min_quantity: string;
  discount_type: PriceListDiscountType;
  discount_value: string;
  valid_from: string;
  valid_to: string;
  tiers: TierDraft[];
}

const emptyLine = (): LineDraft => ({
  product: "",
  price: "",
  min_quantity: "1",
  discount_type: "",
  discount_value: "",
  valid_from: "",
  valid_to: "",
  tiers: [],
});

const emptyTier = (): TierDraft => ({
  min_quantity: "",
  max_quantity: "",
  discount_type: "PERCENT",
  discount_value: "",
});

const DISCOUNT_TYPES: { value: PriceListDiscountType; label: string }[] = [
  { value: "", label: "بلا خصم" },
  { value: "PERCENT", label: "نسبة %" },
  { value: "AMOUNT", label: "مبلغ مقطوع" },
];

export default function PriceListsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canCreate = hasPerm("price_lists:create") && companyWide;
  const canEdit = hasPerm("price_lists:edit") && companyWide;
  const canDelete = hasPerm("price_lists:delete") && companyWide;
  const companyId = companyIdOf(user);
  const isNew = Boolean(useMatch("/price-lists/new"));
  const editMatch = useMatch("/price-lists/:id/edit");
  const editId = editMatch?.params.id ?? null;
  const isForm = isNew || Boolean(editId);
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [kindFilter, setKindFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadingDoc, setLoadingDoc] = useState(false);

  // — رأس القائمة —
  const [name, setName] = useState("");
  const [listKind, setListKind] = useState<"SALE" | "PURCHASE">("SALE");
  const [currency, setCurrency] = useState("");
  const [target, setTarget] = useState("");
  const [listValidFrom, setListValidFrom] = useState("");
  const [listValidTo, setListValidTo] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [isActive, setIsActive] = useState(true);
  const [discountType, setDiscountType] = useState<PriceListDiscountType>("");
  const [discountValue, setDiscountValue] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<LineDraft[]>([emptyLine()]);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (kindFilter) q.set("kind", kindFilter);
    return `/price_lists/price-lists/?${q.toString()}`;
  };
  const lists = useLoad<PriceList[]>(() => apiGet<PriceList[]>(listUrl()), [
    companyId,
    debouncedSearch,
    kindFilter,
  ], listUrl());
  const currencies = useLoad<{
    base_currency: { id: number; code: string; name_ar: string };
    currencies: { id: number; code: string; name_ar: string }[];
  }>(
    () =>
      apiGet<{
        base_currency: { id: number; code: string; name_ar: string };
        currencies: { id: number; code: string; name_ar: string }[];
      }>(`/currency/list/?company=${companyId}`),
    [companyId],
  );

  const reload = async () => {
    lists.setData(await apiGet<PriceList[]>(listUrl()));
  };

  // تحميل قائمة قائمة للتعديل: الرأس + البنود + شرائحها.
  useEffect(() => {
    if (!editId) return;
    let cancelled = false;
    setLoadingDoc(true);
    apiGet<PriceList>(`/price_lists/price-lists/${editId}/?company=${companyId}`)
      .then((doc) => {
        if (cancelled) return;
        setName(doc.name);
        setListKind(doc.kind);
        setCurrency(doc.currency ? String(doc.currency) : "");
        setTarget(doc.customer ? String(doc.customer) : doc.supplier ? String(doc.supplier) : "");
        setListValidFrom(doc.valid_from ?? "");
        setListValidTo(doc.valid_to ?? "");
        setIsDefault(Boolean(doc.is_default));
        setIsActive(doc.is_active !== false);
        setDiscountType((doc.discount_type ?? "") as PriceListDiscountType);
        setDiscountValue(doc.discount_value ? String(doc.discount_value) : "");
        setNotes(doc.notes ?? "");
        setLines(
          (doc.lines ?? []).length === 0
            ? [emptyLine()]
            : (doc.lines ?? []).map((line: PriceListLine) => ({
                product: String(line.product),
                price: String(line.price ?? ""),
                min_quantity: String(line.min_quantity ?? "1"),
                discount_type: (line.discount_type ?? "") as PriceListDiscountType,
                discount_value: line.discount_value ? String(line.discount_value) : "",
                valid_from: line.valid_from ?? "",
                valid_to: line.valid_to ?? "",
                tiers: (line.tiers ?? []).map((tier: PriceListTier) => ({
                  min_quantity: String(tier.min_quantity ?? ""),
                  max_quantity: tier.max_quantity == null ? "" : String(tier.max_quantity),
                  discount_type: tier.discount_type,
                  discount_value: String(tier.discount_value ?? ""),
                })),
              })),
        );
      })
      .catch((err) => setFormError(err instanceof Error ? err.message : "تعذّر تحميل القائمة"))
      .finally(() => {
        if (!cancelled) setLoadingDoc(false);
      });
    return () => {
      cancelled = true;
    };
    // يُحمَّل مرة لكل قائمة/شركة.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editId, companyId]);

  const setLine = (index: number, patch: Partial<LineDraft>) =>
    setLines((prev) => prev.map((line, i) => (i === index ? { ...line, ...patch } : line)));

  const setTier = (lineIndex: number, tierIndex: number, patch: Partial<TierDraft>) =>
    setLines((prev) =>
      prev.map((line, i) =>
        i === lineIndex
          ? {
              ...line,
              tiers: line.tiers.map((tier, t) => (t === tierIndex ? { ...tier, ...patch } : tier)),
            }
          : line,
      ),
    );

  const addTier = (lineIndex: number) =>
    setLines((prev) =>
      prev.map((line, i) => (i === lineIndex ? { ...line, tiers: [...line.tiers, emptyTier()] } : line)),
    );

  const removeTier = (lineIndex: number, tierIndex: number) =>
    setLines((prev) =>
      prev.map((line, i) =>
        i === lineIndex ? { ...line, tiers: line.tiers.filter((_, t) => t !== tierIndex) } : line,
      ),
    );

  const addLine = () => setLines((prev) => [...prev, emptyLine()]);
  const removeLine = (index: number) =>
    setLines((prev) => (prev.length === 1 ? [emptyLine()] : prev.filter((_, i) => i !== index)));

  // رسالة تداخل شرائح الكمية قبل الإرسال — نفس قاعدة الخادم، فالخطأ يظهر
  // عند الحدّ الذي كُتب عنده لا بعد الحفظ.
  const tiersError = (draft: LineDraft): string | null => {
    const rows = draft.tiers
      .map((tier) => ({
        min: Number(tier.min_quantity),
        max: tier.max_quantity === "" ? null : Number(tier.max_quantity),
      }))
      .filter((row) => Number.isFinite(row.min) && row.min > 0)
      .sort((a, b) => a.min - b.min);
    for (let i = 1; i < rows.length; i += 1) {
      const previous = rows[i - 1];
      if (previous.max == null) {
        return `الشريحة من ${previous.min} بلا حد أعلى — لا تُضاف شريحة بعدها.`;
      }
      if (rows[i].min < previous.max!) {
        return `الشريحة من ${rows[i].min} تتداخل مع الشريحة من ${previous.min} إلى ${previous.max}.`;
      }
    }
    return null;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!name.trim()) return setFormError("اكتب اسم القائمة.");
    if (discountValue !== "" && Number(discountValue) > 0 && !discountType) {
      return setFormError("اختر نوع خصم القائمة: نسبة أو مبلغ مقطوع.");
    }
    const filled = lines.filter((line) => line.product);
    for (const line of filled) {
      if (!(Number(line.price) >= 0) || line.price === "") {
        return setFormError("كل بند يحتاج سعرًا (صفر أو أكثر).");
      }
      if (Number(line.discount_value) > 0 && !line.discount_type) {
        return setFormError("بند فيه قيمة خصم بلا نوع — اختر نسبة أو مبلغًا مقطوعًا.");
      }
      const error = tiersError(line);
      if (error) return setFormError(error);
    }
    setFormError(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        company: companyId,
        name: name.trim(),
        kind: listKind,
        currency: currency ? Number(currency) : null,
        customer: listKind === "SALE" && target ? Number(target) : null,
        supplier: listKind === "PURCHASE" && target ? Number(target) : null,
        is_default: isDefault,
        is_active: isActive,
        valid_from: listValidFrom || null,
        valid_to: listValidTo || null,
        discount_type: discountType,
        discount_value: discountType ? Number(discountValue || 0) : 0,
        notes: notes.trim(),
        lines: filled.map((line) => ({
          product: Number(line.product),
          price: Number(line.price),
          min_quantity: Math.max(0.001, Number(line.min_quantity) || 1),
          discount_type: line.discount_type,
          discount_value: line.discount_type ? Number(line.discount_value || 0) : 0,
          valid_from: line.valid_from || null,
          valid_to: line.valid_to || null,
          tiers: line.tiers
            .filter((tier) => tier.min_quantity !== "" && tier.discount_value !== "")
            .map((tier) => ({
              min_quantity: Number(tier.min_quantity),
              max_quantity: tier.max_quantity === "" ? null : Number(tier.max_quantity),
              discount_type: tier.discount_type,
              discount_value: Number(tier.discount_value),
            })),
        })),
      };
      if (editId) {
        await apiPut<PriceList>(`/price_lists/price-lists/${editId}/`, body);
      } else {
        await apiPost<PriceList>("/price_lists/price-lists/", body);
      }
      await reload();
      navigate("/price-lists");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ القائمة");
    } finally {
      setSaving(false);
    }
  };

  const setDefault = async (id: number) => {
    const row = (lists.data ?? []).find((l) => l.id === id);
    if (
      !window.confirm(
        `تعيين قائمة «${row?.name ?? id}» كقائمة أسعار افتراضية؟ ستنطبق أسعارها على البيع في كل الفروع حيث لا قائمة أخرى.`,
      )
    )
      return;
    try {
      await apiPostNoBody(`/price_lists/price-lists/${id}/set-default/`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر التعيين");
    }
  };

  const deleteList = async (id: number) => {
    if (!window.confirm("حذف قائمة الأسعار؟ القائمة المستخدمة في فواتير أو لدى عملاء تُرفض وتُوقف بدل الحذف.")) return;
    try {
      await apiDelete(`/price_lists/price-lists/${id}/`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف القائمة");
    }
  };

  const partnerOptions = listKind === "SALE" ? lookups.customers.data ?? [] : lookups.suppliers.data ?? [];

  return (
    <div>
      <PageHeader
        title={isForm ? (editId ? `تعديل قائمة أسعار` : "قائمة أسعار جديدة") : "قوائم الأسعار"}
        subtitle={
          isForm
            ? "الرأس والبنود والخصومات معًا — السعر والخصم يُحلّان منها في فاتورة البيع"
            : "قائمة بيع أو شراء مسماة — سعر المنتج وخصمه يُحلّان منها تلقائيًا في الفواتير ما لم يُدخل سعر صريح"
        }
      />
      {isForm && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/price-lists">← رجوع للقائمة</Link>
        </div>
      )}

      {isForm && (canCreate || canEdit) && (
        <>
          {loadingDoc ? (
            <Loading />
          ) : (
            <form onSubmit={submit}>
              <Card title="بيانات القائمة">
                <div className="form-grid">
                  <label className="field">
                    <span>اسم القائمة *</span>
                    <input value={name} onChange={(e) => setName(e.target.value)} required />
                  </label>
                  <label className="field">
                    <span>النوع *</span>
                    <select
                      value={listKind}
                      onChange={(e) => {
                        setListKind(e.target.value as "SALE" | "PURCHASE");
                        setTarget("");
                      }}
                    >
                      <option value="SALE">بيع</option>
                      <option value="PURCHASE">شراء</option>
                    </select>
                  </label>
                  <label className="field">
                    <span>العملة</span>
                    <select value={currency} onChange={(e) => setCurrency(e.target.value)}>
                      <option value="">
                        عملة الشركة ({currencies.data?.base_currency?.code ?? "…"})
                      </option>
                      {(currencies.data?.currencies ?? [])
                        .filter((c) => c.id !== currencies.data?.base_currency?.id)
                        .map((c) => (
                          <option key={c.id} value={String(c.id)}>
                            {c.code} — {c.name_ar}
                          </option>
                        ))}
                    </select>
                  </label>
                  <label className="field">
                    <span>{listKind === "SALE" ? "خاص بعميل (اختياري)" : "خاص بمورّد (اختياري)"}</span>
                    <select value={target} onChange={(e) => setTarget(e.target.value)}>
                      <option value="">— قائمة عامة —</option>
                      {partnerOptions.map((p) => (
                        <option key={p.id} value={String(p.id)}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    <span>سارية من</span>
                    <DateInput value={listValidFrom} onChange={(v) => setListValidFrom(v)} />
                  </label>
                  <label className="field">
                    <span>سارية إلى</span>
                    <DateInput value={listValidTo} onChange={(v) => setListValidTo(v)} />
                  </label>
                  <label className="field">
                    <span>خصم القائمة</span>
                    <select
                      value={discountType}
                      onChange={(e) => setDiscountType(e.target.value as PriceListDiscountType)}
                    >
                      {DISCOUNT_TYPES.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    <span>{discountType === "PERCENT" ? "نسبة الخصم %" : "قيمة الخصم"}</span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={discountValue}
                      onChange={(e) => setDiscountValue(e.target.value)}
                      disabled={!discountType}
                    />
                  </label>
                  <label className="field">
                    <span>الافتراضية</span>
                    <input
                      type="checkbox"
                      checked={isDefault}
                      onChange={(e) => setIsDefault(e.target.checked)}
                    />
                  </label>
                  <label className="field">
                    <span>نشِطة</span>
                    <input
                      type="checkbox"
                      checked={isActive}
                      onChange={(e) => setIsActive(e.target.checked)}
                    />
                  </label>
                </div>
                <label className="field">
                  <span>ملاحظات</span>
                  <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
                </label>
              </Card>

              <Card title="البنود والأسعار">
                {lines.length === 0 || lines.every((line) => !line.product) ? (
                  <p className="muted small">لا بنود بعد — أضف صنفًا وسعره.</p>
                ) : null}
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الصنف</th>
                        <th className="num">سعر الوحدة</th>
                        <th className="num">من كمية</th>
                        <th>خصم البند</th>
                        <th className="num">القيمة</th>
                        <th>شرائح الكمية</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {lines.map((line, index) => (
                        <Fragment key={index}>
                          <tr>
                            <td>
                              <SearchSelect
                                bare
                                overlay="fixed"
                                ariaLabel="الصنف"
                                value={line.product}
                                onChange={(v) => setLine(index, { product: v })}
                                emptyLabel="— اختر الصنف —"
                                placeholder="اسم الصنف أو كوده"
                                options={(lookups.products.data ?? []).map((p) => ({
                                  value: String(p.id),
                                  label: p.name,
                                  code: p.sku,
                                }))}
                              />
                            </td>
                            <td>
                              <input
                                type="number"
                                min="0"
                                step="0.01"
                                value={line.price}
                                onChange={(e) => setLine(index, { price: e.target.value })}
                              />
                            </td>
                            <td>
                              <input
                                type="number"
                                min="0.001"
                                step="0.001"
                                value={line.min_quantity}
                                onChange={(e) => setLine(index, { min_quantity: e.target.value })}
                              />
                            </td>
                            <td>
                              <div style={{ display: "flex", gap: "0.25rem" }}>
                                <select
                                  value={line.discount_type}
                                  onChange={(e) =>
                                    setLine(index, {
                                      discount_type: e.target.value as PriceListDiscountType,
                                    })
                                  }
                                >
                                  {DISCOUNT_TYPES.map((option) => (
                                    <option key={option.value} value={option.value}>
                                      {option.label}
                                    </option>
                                  ))}
                                </select>
                                <input
                                  type="number"
                                  min="0"
                                  step="0.01"
                                  value={line.discount_value}
                                  disabled={!line.discount_type}
                                  onChange={(e) => setLine(index, { discount_value: e.target.value })}
                                  style={{ width: "6rem" }}
                                />
                              </div>
                            </td>
                            <td className="num">
                              {line.discount_type === "PERCENT" && Number(line.discount_value) > 0
                                ? `${Number(line.discount_value)}%`
                                : line.discount_type === "AMOUNT" && Number(line.discount_value) > 0
                                  ? fmtMoney(Number(line.discount_value))
                                  : "—"}
                            </td>
                            <td>
                              <Button
                                variant="outline-secondary"
                                size="sm"
                                type="button"
                                onClick={() => addTier(index)}
                              >
                                + شريحة ({line.tiers.length})
                              </Button>
                            </td>
                            <td>
                              <Button
                                variant="outline-danger"
                                size="sm"
                                type="button"
                                onClick={() => removeLine(index)}
                              >
                                حذف
                              </Button>
                            </td>
                          </tr>
                          {line.tiers.length > 0 && (
                            <tr>
                              <td colSpan={7}>
                                <table className="table">
                                  <thead>
                                    <tr>
                                      <th className="num">من كمية</th>
                                      <th className="num">إلى كمية (أقل من)</th>
                                      <th>نوع الخصم</th>
                                      <th className="num">القيمة</th>
                                      <th></th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {line.tiers.map((tier, tierIndex) => (
                                      <tr key={tierIndex}>
                                        <td>
                                          <input
                                            type="number"
                                            min="0.001"
                                            step="0.001"
                                            value={tier.min_quantity}
                                            onChange={(e) =>
                                              setTier(index, tierIndex, { min_quantity: e.target.value })
                                            }
                                          />
                                        </td>
                                        <td>
                                          <input
                                            type="number"
                                            min="0.001"
                                            step="0.001"
                                            value={tier.max_quantity}
                                            placeholder="بلا حد"
                                            onChange={(e) =>
                                              setTier(index, tierIndex, { max_quantity: e.target.value })
                                            }
                                          />
                                        </td>
                                        <td>
                                          <select
                                            value={tier.discount_type}
                                            onChange={(e) =>
                                              setTier(index, tierIndex, {
                                                discount_type: e.target.value as "PERCENT" | "AMOUNT",
                                              })
                                            }
                                          >
                                            <option value="PERCENT">نسبة %</option>
                                            <option value="AMOUNT">مبلغ مقطوع</option>
                                          </select>
                                        </td>
                                        <td>
                                          <input
                                            type="number"
                                            min="0"
                                            step="0.01"
                                            value={tier.discount_value}
                                            onChange={(e) =>
                                              setTier(index, tierIndex, { discount_value: e.target.value })
                                            }
                                          />
                                        </td>
                                        <td>
                                          <Button
                                            variant="outline-danger"
                                            size="sm"
                                            type="button"
                                            onClick={() => removeTier(index, tierIndex)}
                                          >
                                            حذف
                                          </Button>
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                                <p className="muted small">
                                  مثال: من 10 إلى أقل من 50 = 5%، ومن 50 وطالع = 10%. الشرائح مرتبة ولا تتداخل.
                                </p>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div style={{ marginTop: "0.5rem" }}>
                  <Button variant="outline-secondary" type="button" onClick={addLine}>
                    + بند جديد
                  </Button>
                </div>
              </Card>

              <ErrorBox message={formError} />
              <div className="form-actions">
                <Button variant="primary" type="submit" disabled={saving}>
                  {saving ? "جارٍ الحفظ…" : "حفظ القائمة"}
                </Button>
                <Link className="btn btn-outline-secondary" to="/price-lists">رجوع للقائمة</Link>
              </div>
            </form>
          )}
        </>
      )}

      {!isForm && (
        <>
          <Card title="القوائم">
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/price-lists/new">+ جديد</CreateLink>
            </div>
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث باسم القائمة…"
              statusOptions={[
                { value: "SALE", label: "بيع" },
                { value: "PURCHASE", label: "شراء" },
              ]}
              status={kindFilter}
              onStatusChange={setKindFilter}
              count={(lists.data ?? []).length}
              onClear={() => {
                setSearch("");
                setKindFilter("");
              }}
            />
            <ErrorBox message={formError} />
            {lists.loading ? (
              <Loading />
            ) : lists.error ? (
              <ErrorBox message={lists.error} />
            ) : (lists.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد قوائم أسعار بعد." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الاسم</th>
                      <th>النوع</th>
                      <th>خاص بـ</th>
                      <th className="num">البنود</th>
                      <th>خصم القائمة</th>
                      <th>الحالة</th>
                      <th>إجراءات</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(lists.data ?? []).map((row) => (
                      <tr key={row.id}>
                        <td>{row.name}</td>
                        <td>{row.kind === "SALE" ? "بيع" : "شراء"}</td>
                        <td>{row.target_display ?? "—"}</td>
                        <td className="num">{row.lines_count ?? (row.lines ?? []).length}</td>
                        <td>{row.discount_display ?? "—"}</td>
                        <td>
                          {row.is_active === false ? (
                            <StatusBadge tone="grey">موقوفة</StatusBadge>
                          ) : row.is_default ? (
                            <StatusBadge tone="green">افتراضية</StatusBadge>
                          ) : (
                            <StatusBadge tone="green">نشِطة</StatusBadge>
                          )}
                        </td>
                        <td className="row-actions">
                          <RowActions
                            primary={
                              canEdit ? (
                                <Link className="btn btn-sm btn-outline-secondary" to={`/price-lists/${row.id}/edit`}>
                                  تعديل
                                </Link>
                              ) : (
                                <span className="muted">—</span>
                              )
                            }
                          >
                            {canEdit && !row.is_default && row.is_active !== false && (
                              <Button
                                variant="outline-secondary"
                                size="sm"
                                type="button"
                                onClick={() => setDefault(row.id)}
                              >
                                تعيين افتراضية
                              </Button>
                            )}
                            {canDelete && (
                              <Button
                                variant="outline-danger"
                                size="sm"
                                type="button"
                                onClick={() => deleteList(row.id)}
                              >
                                حذف
                              </Button>
                            )}
                          </RowActions>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <p className="muted small">
            ترتيب حلّ السعر: قائمة صريحة على المستند ← قائمة العميل (الأحدث سريانًا) ← قائمة الشريك ← الافتراضية.
            والخصم يقلّل الإيراد وأساس الضريبة، لا يُقيَّد مصروفًا.
          </p>
        </>
      )}
    </div>
  );
}
