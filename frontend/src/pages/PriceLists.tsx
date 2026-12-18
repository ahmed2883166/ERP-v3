// قوائم الأسعار (الحزمة ب): قائمة مسماة + بنود لكل منتج (سعر + حد أدنى
// للكمية + فترة صلاحية). السعر الصريح في بند فاتورة/أمر يلغيها دائمًا.
import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type PriceList,
  type PriceListLine,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { useLookups } from "./commercial";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { StatusBadge } from "../components/ui";

export default function PriceListsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canCreate = hasPerm("price_lists:create") && companyWide;
  const canEdit = hasPerm("price_lists:edit") && companyWide;
  const canDelete = hasPerm("price_lists:delete") && companyWide;
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/price-lists/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [kind, setKind] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [listKind, setListKind] = useState<"SALE" | "PURCHASE">("SALE");
  const [target, setTarget] = useState("");
  // سريان القائمة على مستوى الهيدر (سريان البند يظل لكل بند على حدة)،
  // والافتراضية تُستخدم تلقائيًا عند عدم وجود قائمة أخرى مناسبة.
  const [listValidFrom, setListValidFrom] = useState("");
  const [listValidTo, setListValidTo] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [notes, setNotes] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [lineProduct, setLineProduct] = useState("");
  const [linePrice, setLinePrice] = useState("");
  const [lineMinQty, setLineMinQty] = useState("1");
  const [lineValidFrom, setLineValidFrom] = useState("");
  const [lineValidTo, setLineValidTo] = useState("");
  const [lineError, setLineError] = useState<string | null>(null);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (kind) q.set("kind", kind);
    return `/price_lists/price-lists/?${q.toString()}`;
  };
  const lists = useLoad<PriceList[]>(() => apiGet<PriceList[]>(listUrl()), [
    companyId,
    debouncedSearch,
    kind,
  ], listUrl());
  const reload = async () => {
    lists.setData(await apiGet<PriceList[]>(listUrl()));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!name.trim()) return setFormError("اكتب اسم القائمة.");
    setFormError(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        company: companyId,
        name: name.trim(),
        kind: listKind,
        is_default: isDefault,
        valid_from: listValidFrom || null,
        valid_to: listValidTo || null,
        notes: notes.trim() || null,
      };
      if (target) {
        if (listKind === "SALE") body.customer = Number(target);
        else body.supplier = Number(target);
      }
      await apiPost<PriceList>("/price_lists/price-lists/", body);
      setName("");
      setTarget("");
      setListValidFrom("");
      setListValidTo("");
      setIsDefault(false);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/price-lists");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ القائمة");
    } finally {
      setSaving(false);
    }
  };

  const setDefault = async (id: number) => {
    const target = (lists.data ?? []).find((l) => l.id === id);
    if (
      !window.confirm(
        `تعيين قائمة «${target?.name ?? id}» كقائمة أسعار افتراضية؟ ستنطبق أسعارها على البيع في كل الفروع حيث لا قائمة أخرى.`,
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

  const addLine = async (list: PriceList) => {
    if (!lineProduct) return setLineError("اختر المنتج.");
    if (!(Number(linePrice) > 0)) return setLineError("أدخل سعرًا أكبر من صفر.");
    setLineError(null);
    try {
      await apiPost(`/price_lists/price-lists/${list.id}/lines/`, {
        product: lineProduct ? Number(lineProduct) : null,
        price: Number(linePrice),
        // أقل كمية لا تكون سالبة ولا صفرًا: تُقيَّد بواحد.
        min_quantity: Math.max(1, Number(lineMinQty) || 1),
        valid_from: lineValidFrom || null,
        valid_to: lineValidTo || null,
      });
      setLineProduct("");
      setLinePrice("");
      setLineMinQty("1");
      setLineValidFrom("");
      setLineValidTo("");
      await reload();
    } catch (err) {
      setLineError(err instanceof Error ? err.message : "تعذّر إضافة البند");
    }
  };

  const deleteLine = async (listId: number, lineId: number) => {
    // حذف بند سعر يغيّر سعر كل فاتورة لاحقة بلا أثر مرئي — يُؤكَّد.
    if (!window.confirm("حذف بند السعر من القائمة؟ سيؤثر على أسعار الفواتير التالية.")) return;
    try {
      await apiDelete(`/price_lists/price-lists/${listId}/lines/${lineId}/`);
      await reload();
    } catch (err) {
      setLineError(err instanceof Error ? err.message : "تعذّر حذف البند");
    }
  };

  const deleteList = async (id: number) => {
    if (!window.confirm("حذف قائمة الأسعار؟")) return;
    try {
      await apiDelete(`/price_lists/price-lists/${id}/`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف القائمة");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "قائمة أسعار جديدة" : "قوائم الأسعار"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "قائمة بيع أو شراء مسماة — سعر المنتج يُحلّ منها تلقائيًا في الفواتير والأوامر ما لم تُدخل سعرًا صريحًا"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/price-lists">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات القائمة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>اسم القائمة *</span>
                <input value={name} onChange={(e) => setName(e.target.value)} required />
              </label>
              <label className="field">
                <span>النوع *</span>
                <select
                  value={listKind}
                  onChange={(e) => setListKind(e.target.value as "SALE" | "PURCHASE")}
                >
                  <option value="SALE">بيع</option>
                  <option value="PURCHASE">شراء</option>
                </select>
              </label>
              <label className="field">
                <span>خاص بشريك (اختياري)</span>
                <select value={target} onChange={(e) => setTarget(e.target.value)}>
                  <option value="">— كل الشركاء —</option>
                  {(listKind === "SALE"
                    ? (lookups.customers.data ?? [])
                    : (lookups.suppliers.data ?? [])
                  ).map((p) => (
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
                <span>الافتراضية</span>
                <input
                  type="checkbox"
                  checked={isDefault}
                  onChange={(e) => setIsDefault(e.target.checked)}
                />
              </label>
            </div>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ القائمة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/price-lists">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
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
          status={kind}
          onStatusChange={setKind}
          count={(lists.data ?? []).length}
          onClear={() => {
            setSearch("");
            setKind("");
          }}
        />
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
                  <th>البنود</th>
                  <th>افتراضية</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(lists.data ?? []).map((l) => (
                  <Fragment key={l.id}>
                    <tr>
                      <td>{l.name}</td>
                      <td>{l.kind === "SALE" ? "بيع" : "شراء"}</td>
                      <td>{l.target_display ?? "—"}</td>
                      <td>{l.lines_count ?? (l.lines ?? []).length}</td>
                      <td>{l.is_default ? <StatusBadge tone="green">افتراضية</StatusBadge> : "—"}</td>
                      <td className="row-actions">
                        <RowActions
                          primary={
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpandedId(expandedId === l.id ? null : l.id)}
                            >
                              {expandedId === l.id ? "إخفاء البنود" : "البنود"}
                            </Button>
                          }
                        >
                          {canEdit && !l.is_default && (
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => setDefault(l.id)}>
                              تعيين افتراضية
                            </Button>
                          )}
                          {canDelete && (
                            <Button variant="outline-danger" size="sm" type="button" onClick={() => deleteList(l.id)}>
                              حذف
                            </Button>
                          )}
                        </RowActions>
                      </td>
                    </tr>
                    {expandedId === l.id && (
                      <tr>
                        <td colSpan={6}>
                          {(l.lines ?? []).length === 0 ? (
                            <EmptyState title="لا توجد بنود في هذه القائمة." />
                          ) : (
                            <table className="table">
                              <thead>
                                <tr>
                                  <th>المنتج</th>
                                  <th>السعر</th>
                                  <th>حد أدنى للكمية</th>
                                  <th>صالح من</th>
                                  <th>صالح حتى</th>
                                  <th></th>
                                </tr>
                              </thead>
                              <tbody>
                                {(l.lines ?? []).map((ln: PriceListLine) => (
                                  <tr key={ln.id}>
                                    <td>{ln.product_name ?? ln.product}</td>
                                    <td className="num">{fmtMoney(ln.price)}</td>
                                    <td>{ln.min_quantity ?? 1}</td>
                                    <td>{ln.valid_from ?? "—"}</td>
                                    <td>{ln.valid_to ?? "—"}</td>
                                    <td>
                                      {canDelete && (
                                        <Button variant="danger" size="sm" type="button" onClick={() => deleteLine(l.id, ln.id!)}
                                        >
                                          حذف
                                        </Button>
                                      )}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          )}
                          {canEdit && (
                            <div className="form-grid" style={{ marginTop: "0.5rem" }}>
                              <label className="field">
                                <span>المنتج</span>
                                <select value={lineProduct} onChange={(e) => setLineProduct(e.target.value)}>
                                  <option value="">— اختر المنتج —</option>
                                  {(lookups.products.data ?? []).map((p) => (
                                    <option key={p.id} value={String(p.id)}>
                                      {p.name}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="field">
                                <span>السعر</span>
                                <input
                                  type="number"
                                  step="0.01"
                                  min="0"
                                  value={linePrice}
                                  onChange={(e) => setLinePrice(e.target.value)}
                                />
                              </label>
                              <label className="field">
                                <span>حد أدنى للكمية</span>
                                <input
                                  type="number"
                                  step="0.001"
                                  min="1"
                                  value={lineMinQty}
                                  onChange={(e) => setLineMinQty(e.target.value)}
                                />
                              </label>
                              <label className="field">
                                <span>صالح من</span>
                                <DateInput value={lineValidFrom} onChange={(v) => setLineValidFrom(v)} />
                              </label>
                              <label className="field">
                                <span>صالح حتى</span>
                                <DateInput value={lineValidTo} onChange={(v) => setLineValidTo(v)} />
                              </label>
                              <div className="field">
                                <span>&nbsp;</span>
                                <Button variant="primary" type="button" onClick={() => addLine(l)}>
                                  إضافة / تحديث البند
                                </Button>
                              </div>
                            </div>
                          )}
                          <ErrorBox message={lineError} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="muted small">
        ترتيب حلّ السعر: قائمة صريحة على المستند ← قائمة الشريك ← القائمة الافتراضية.
      </p>
        </>
      )}
    </div>
  );
}
