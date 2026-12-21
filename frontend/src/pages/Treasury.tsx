import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type Account,
  type TreasuryAccount,
  type TreasuryReconRow,
  type TreasuryTransfer,
  type TreasuryTx,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, CreatePermissionNotice, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { fmtDateDMY, fmtDateTimeDMY, todayISO } from "../dates";
import { TREASURY_KIND_AR, labelOf } from "../labels";
import { DateInput } from "../components/DateInput";
import { TreasuryReconciliation } from "../components/TreasuryReconciliation";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { TableEmpty } from "../components/TableEmpty";

type FxDoc = {
  id: number;
  treasury_account: number;
  treasury_account_name: string;
  kind: string;
  kind_display: string;
  currency: number;
  currency_code: string;
  amount_fc: string;
  exchange_rate: string;
  base_amount: string;
  transaction_date: string;
  description: string;
  status: string;
  status_display: string;
};

type FxPreview = {
  base_amount: string;
  amount_fc: string;
  exchange_rate: string;
  currency_code: string;
  balance_before: string;
  balance_after: string;
  negative_warning: boolean;
};

type FxUnrealized = {
  as_of: string;
  rows: {
    treasury_account: string;
    currency: string;
    fc_balance: string;
    book_value: string;
    rate: string;
    revalued: string;
    difference: string;
    // كتلة مسجّلة بالأساسي على خزينة أجنبية بلا مبلغ أجنبي محفوظ:
    // لا تدخل إعادة التقييم، وتُعرض صراحةً بدل إهمالها.
    unrevalued_base?: string;
  }[];
  total_difference: string;
  total_unrevalued_base?: string;
  journal_entry_id?: number;
};

function today(): string {
  return todayISO();
}

export default function TreasuryPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreateAccount = hasPerm("treasury:create");
  const canPostTx = hasPerm("treasury:post");
  const canViewTx = hasPerm("treasury:view");
  const canReverse = hasPerm("treasury:reverse");
  const canDelete = hasPerm("treasury:delete");
  const companyId = companyIdOf(user);
  // الخزينة ثلاث شاشات مستقلة بدل ثلاث كروت في صفحة واحدة.
  // نداءان منفصلان بلا اختصار: النداء الثاني داخل `||` كان يُتخطّى على
  // مسار /treasury، فيختلف عدد الـhooks بين المسارات ويتعطّل الانتقال
  // بين /treasury و/treasury/accounts (خطأ React في ترتيب الـhooks).
  const onTreasuryRoot = useMatch("/treasury");
  const onTreasuryAccounts = useMatch("/treasury/accounts");
  const isAccounts = Boolean(onTreasuryRoot) || Boolean(onTreasuryAccounts);
  const isNewAccount = Boolean(useMatch("/treasury/accounts/new"));
  const isMovements = Boolean(useMatch("/treasury/movements"));
  const isNewTx = Boolean(useMatch("/treasury/movements/new"));
  const isTransfers = Boolean(useMatch("/treasury/transfers"));
  const isNewTransfer = Boolean(useMatch("/treasury/transfers/new"));
  const isFx = Boolean(useMatch("/treasury/fx"));
  const isNewFx = Boolean(useMatch("/treasury/fx/new"));
  const navigate = useNavigate();
  const [accError, setAccError] = useState<string | null>(null);
  const [txError, setTxError] = useState<string | null>(null);
  const [savingAcc, setSavingAcc] = useState(false);
  const [savingTx, setSavingTx] = useState(false);

  const [accName, setAccName] = useState("");
  const [accKind, setAccKind] = useState("CASH");
  const [accCurrency, setAccCurrency] = useState("");
  // حساب الدليل مطلوب عند السيرفر: بلا اختياره يفشل الإنشاء 400.
  const [accAccount, setAccAccount] = useState("");
  const [accOpening, setAccOpening] = useState("");
  const [accOpeningFc, setAccOpeningFc] = useState("");
  const [accOpeningRate, setAccOpeningRate] = useState("");

  const [txAccount, setTxAccount] = useState("");
  const [txKind, setTxKind] = useState("RECEIPT");
  const [txAmount, setTxAmount] = useState("");
  const [txDate, setTxDate] = useState(today());
  const [txDesc, setTxDesc] = useState("");
  const [txCounterpart, setTxCounterpart] = useState("");

  const [trFrom, setTrFrom] = useState("");
  const [trTo, setTrTo] = useState("");
  const [trAmount, setTrAmount] = useState("");
  // تحويل أحد طرفيه بعملة أجنبية: المبلغ الأجنبي وسعر الصرف إلزاميان.
  const [trAmountFc, setTrAmountFc] = useState("");
  const [trRate, setTrRate] = useState("");
  const [trDate, setTrDate] = useState(today());
  const [trDesc, setTrDesc] = useState("");
  const [trError, setTrError] = useState<string | null>(null);
  // حركات العملات الأجنبية: مسودة بمعاينة ← ترحيل صريح ← عكس.
  const [fxAccount, setFxAccount] = useState("");
  const [fxKind, setFxKind] = useState("RECEIPT");
  const [fxCurrency, setFxCurrency] = useState("");
  const [fxAmountFc, setFxAmountFc] = useState("");
  const [fxRate, setFxRate] = useState("");
  const [fxDate, setFxDate] = useState(today());
  const [fxDesc, setFxDesc] = useState("");
  const [fxCounterpart, setFxCounterpart] = useState("");
  // القيمة الدفترية للذمة المقابلة (اختياري): فرقها عن المقبوض ربح/خسارة محقق.
  const [fxCounterpartBook, setFxCounterpartBook] = useState("");
  const [fxError, setFxError] = useState<string | null>(null);
  // مستند قيد الترحيل/العكس: يمنع الضغط المزدوج الذي يُنشئ مستندين.
  const [fxBusyId, setFxBusyId] = useState<number | null>(null);
  const [savingFx, setSavingFx] = useState(false);
  const [fxPreview, setFxPreview] = useState<FxPreview | null>(null);
  const [previewingFx, setPreviewingFx] = useState(false);
  const [unrealized, setUnrealized] = useState<FxUnrealized | null>(null);
  const [unrealizedDate, setUnrealizedDate] = useState(today());
  const [unrealizedError, setUnrealizedError] = useState<string | null>(null);
  const [postingUnrealized, setPostingUnrealized] = useState(false);
  const [savingTr, setSavingTr] = useState(false);

  // فلاتر القوائم (بحث + حالة + نطاق تاريخ) — تُرسل للسيرفر مع كل تحميل.
  const [accSearch, setAccSearch] = useState("");
  const debouncedAccSearch = useDebouncedValue(accSearch);
  const [txSearch, setTxSearch] = useState("");
  const debouncedTxSearch = useDebouncedValue(txSearch);
  const [txStatus, setTxStatus] = useState("");
  const [txDateFrom, setTxDateFrom] = useState("");
  const [txDateTo, setTxDateTo] = useState("");

  const accountsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId));
    if (debouncedAccSearch) q.set("search", debouncedAccSearch);
    return `/treasury/accounts/?${q.toString()}`;
  };
  const txQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId));
    if (debouncedTxSearch) q.set("search", debouncedTxSearch);
    if (txStatus) q.set("status", txStatus);
    if (txDateFrom) q.set("date_from", txDateFrom);
    if (txDateTo) q.set("date_to", txDateTo);
    return `/treasury/transactions/?${q.toString()}`;
  };

  const accounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(accountsQuery()),
    [companyId, debouncedAccSearch],
  );
  // M-108: وجهات التحويل = كل حسابات الشركة بلا فلترة فرع (الخدمة تسمح
  // بالتحويل بين الفروع، والمصدر وحده مقيّد بفرع المستخدم). لو فشل النداء
  // نرجع لقائمة الخزائن المعتادة بدل تعطيل الشاشة.
  type TreasuryDestination = {
    id: number;
    name: string;
    kind: string;
    branch_name: string;
  };
  const trDestinations = useLoad<TreasuryDestination[]>(
    () => apiGet<TreasuryDestination[]>(`/treasury/accounts/transfer-destinations/?company=${companyId}`),
    [companyId],
  );
  // حسابات نقدية/بنكية في دليل الحسابات بلا سجل خزينة — حساب أُنشئ قبل
  // الربط التلقائي. تُعرض هنا بزر واحد بدل إعادة إدخال البنك مرتين.
  const unlinked = useLoad<{ id: number; code: string; name_ar: string; kind: string }[]>(
    () => apiGet(`/treasury/accounts/unlinked/?company=${companyId}`),
    [companyId],
  );
  // مطابقة الخزينة مع الدليل: الفرق يأتي محسوبًا من الخادم ولا يُعاد حسابه هنا.
  const reconciliation = useLoad<TreasuryReconRow[]>(
    () =>
      apiGet<TreasuryReconRow[]>(
        `/treasury/accounts/reconciliation/?company=${companyId}`,
      ),
    [companyId],
  );
  const transactions = useLoad<TreasuryTx[]>(
    () => apiGet<TreasuryTx[]>(txQuery()),
    [companyId, debouncedTxSearch, txStatus, txDateFrom, txDateTo],
  );
  const transfers = useLoad<TreasuryTransfer[]>(
    () =>
      apiGet<TreasuryTransfer[]>(`/treasury/transfers/?company=${companyId}`),
    [companyId],
  );
  const fxDocs = useLoad<FxDoc[]>(
    () => apiGet<FxDoc[]>(`/treasury/fx-transactions/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}&treasury=1`),
    [companyId],
  );
  // قائمة الحسابات كاملة للحساب المقابل (مصروف/إيراد/أصل/التزام):
  // قائمة الخزينة (treasury=1) نقدية وبنوك فقط، وكانت تجعل «الحساب
  // المقابل» محصورًا في 2 من 57 حسابًا.
  const counterpartAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const negativeWeekly = useLoad<{
    count: number;
    rows: {
      confirmed_at: string;
      confirmed_by: string | null;
      journal_label: string;
      account_name: string;
      current_balance: string;
      resulting_balance: string;
    }[];
  }>(
    () =>
      apiGet(`/treasury/transactions/negative-weekly/?company=${companyId}`),
    [companyId],
  );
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

  const refreshAccounts = async () => {
    const fresh = await apiGet<TreasuryAccount[]>(accountsQuery());
    accounts.setData(fresh);
  };
  const refreshFx = async () => {
    fxDocs.setData(
      await apiGet<FxDoc[]>(`/treasury/fx-transactions/?company=${companyId}`),
    );
  };
  const refreshTx = async () => {
    const fresh = await apiGet<TreasuryTx[]>(txQuery());
    transactions.setData(fresh);
  };

  const adoptLedgerAccounts = async (payload: { account?: number; all?: boolean }) => {
    setAccError(null);
    try {
      await apiPost("/treasury/accounts/adopt/", { company: companyId, ...payload });
      await refreshAccounts();
      await refreshRecon();
      const fresh = await apiGet<{ id: number; code: string; name_ar: string; kind: string }[]>(
        `/treasury/accounts/unlinked/?company=${companyId}`,
      );
      unlinked.setData(fresh);
    } catch (err) {
      setAccError(err instanceof Error ? err.message : "تعذّر ربط الحساب");
    }
  };

  const refreshRecon = async () => {    reconciliation.setData(
      await apiGet<TreasuryReconRow[]>(
        `/treasury/accounts/reconciliation/?company=${companyId}`,
      ),
    );
  };

  const refreshTransfers = async () => {
    transfers.setData(
      await apiGet<TreasuryTransfer[]>(
        `/treasury/transfers/?company=${companyId}`,
      ),
    );
  };

  const submitTransfer = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    // الحقل الفارغ كان يُرسل صفرًا؛ التحقق هنا يعطي رسالة مفهومة قبل الحفظ.
    if (!(Number(trAmount) > 0))
      return setTrError("أدخل مبلغ تحويل أكبر من صفر.");
    if (!trFrom || !trTo) return setTrError("اختر حسابي التحويل.");
    if (trFrom === trTo) return setTrError("لا يمكن التحويل إلى نفس الحساب.");
    setTrError(null);
    setSavingTr(true);
    try {
      await apiPost<TreasuryTransfer>("/treasury/transfers/", {
        company: companyId,
        from_account: trFrom ? Number(trFrom) : null,
        to_account: trTo ? Number(trTo) : null,
        amount: Number(trAmount),
        // الحقلان يُرسلان دائمًا (بقيمة null عند عدم إدخالهما) لأن عقد شاشات الإنشاء
        // يقرأ المفاتيح من الحمولة نصًّا؛ الخادم يرفض أحدهما بلا الآخر برسالته.
        amount_fc: trAmountFc ? Number(trAmountFc) : null,
        exchange_rate: trRate ? Number(trRate) : null,
        transfer_date: trDate,
        description: trDesc,
      });
      setTrAmount("");
      setTrAmountFc("");
      setTrRate("");
      setTrDesc("");
      await refreshTransfers();
      // بعد التحويل نرجع لقائمة التحويلات.
      navigate("/treasury/transfers");
      await refreshAccounts();
      await refreshRecon();
    } catch (err) {
      setTrError(err instanceof Error ? err.message : "تعذّر تنفيذ التحويل");
    } finally {
      setSavingTr(false);
    }
  };

  // fix3-خ10: حذف مسودة تحويل/عملة كان API فقط بلا زر — مسودة في سنة
  // تُقفل تُحبس للأبد.
  const deleteDraft = async (path: string, refresh: () => Promise<void>) => {
    if (!window.confirm("حذف هذه المسودة؟ لا قيد لها ولا حركة، والحذف نهائي.")) return;
    setTrError(null);
    try {
      await apiDelete(path);
      await refresh();
    } catch (err) {
      setTrError(err instanceof Error ? err.message : "تعذّر حذف المسودة");
    }
  };

  const reverseTransfer = async (id: number) => {
    if (
      !window.confirm("عكس هذا التحويل؟ سيُرحَّل قيد عكسي وتعود الأرصدة كما كانت.")
    )
      return;
    setTrError(null);
    try {
      await apiPost<TreasuryTransfer>(`/treasury/transfers/${id}/reverse/`, {});
      await refreshTransfers();
      await refreshAccounts();
      await refreshRecon();
    } catch (err) {
      setTrError(err instanceof Error ? err.message : "تعذّر عكس التحويل");
    }
  };

  const submitAccount = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!accAccount) return setAccError("اختر حساب الدليل المرتبط بالخزينة.");
    if (accOpening && Number.isNaN(Number(accOpening)))
      return setAccError("الرصيد الافتتاحي يجب أن يكون رقمًا.");
    setAccError(null);
    setSavingAcc(true);
    try {
      // company للقراءة فقط عند السيرفر — إرساله كان يرجّع 400 دائمًا.
      await apiPost<TreasuryAccount>("/treasury/accounts/", {
        name: accName,
        kind: accKind,
        account: Number(accAccount),
        currency: accCurrency ? Number(accCurrency) : null,
        opening_balance: accOpening ? Number(accOpening) : 0,
        // ب-1: الافتتاحي الأجنبي بمبلغه الفعلي وسعره الفعلي — الخادم
        // يرفض الاشتقاق من سعر الجدول.
        opening_amount_fc: accOpeningFc ? Number(accOpeningFc) : null,
        opening_rate: accOpeningRate ? Number(accOpeningRate) : null,
      });
      setAccName("");
      setAccCurrency("");
      setAccAccount("");
      setAccOpening("");
      setAccOpeningFc("");
      setAccOpeningRate("");
      await refreshAccounts();
      await refreshRecon();
      // العنوان بيوعد بالرجوع للقائمة بعد الحفظ — نرجع فعلاً للقائمة.
      navigate("/treasury");
    } catch (err) {
      setAccError(err instanceof Error ? err.message : "تعذّر حفظ الحساب");
    } finally {
      setSavingAcc(false);
    }
  };

  const submitTx = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!(Number(txAmount) > 0)) return setTxError("أدخل مبلغًا أكبر من صفر.");
    if (!txAccount) return setTxError("اختر حساب الخزينة.");
    setTxError(null);
    // قبض على حساب إيراد = اعتبار الإيداع إيرادًا. الخادم يطلبه صريحًا،
    // وهنا نأخذه بتأكيد من المستخدم حتى لا يضخّم الإيداع الإيراد بصمت.
    const counterpartRow = (counterpartAccounts.data ?? []).find((a) => String(a.id) === txCounterpart);
    const revenueCounterpart =
      txKind === "RECEIPT" && counterpartRow?.kind === "revenue";
    if (revenueCounterpart) {
      const ok = window.confirm(
        `الحساب المقابل «${counterpartRow?.code} — ${counterpartRow?.name_ar}» حساب إيراد: ` +
          "الإيداع هيظهر إيرادًا ويزيد الربح. متأكد إن ده إيراد فعلًا؟",
      );
      if (!ok) return;
    }
    setSavingTx(true);
    try {
      await apiPost<TreasuryTx>("/treasury/transactions/", {
        company: companyId,
        treasury_account: txAccount ? Number(txAccount) : null,
        kind: txKind,
        amount: Number(txAmount),
        transaction_date: txDate,
        description: txDesc,
        counterpart_account: txCounterpart ? Number(txCounterpart) : null,
        ...(revenueCounterpart ? { confirm_revenue_counterpart: true } : {}),
      });
      setTxAmount("");
      setTxDesc("");
      setTxCounterpart("");
      await refreshTx();
      await refreshAccounts();
      await refreshRecon();
      // بعد تسجيل الحركة نرجع لسجل الحركات.
      navigate("/treasury/movements");
    } catch (err) {
      setTxError(err instanceof Error ? err.message : "تعذّر حفظ الحركة");
    } finally {
      setSavingTx(false);
    }
  };


  const previewFx = async () => {
    if (!canViewTx) return;
    setFxError(null);
    if (!companyId) return;
    setPreviewingFx(true);
    try {
      const result = await apiPost<FxPreview>("/treasury/fx-transactions/preview/", {
        company: companyId,
        treasury_account: fxAccount ? Number(fxAccount) : null,
        kind: fxKind,
        currency: fxCurrency ? Number(fxCurrency) : null,
        amount_fc: Number(fxAmountFc),
        exchange_rate: Number(fxRate),
        transaction_date: fxDate,
      });
      setFxPreview(result);
    } catch (err) {
      setFxPreview(null);
      setFxError(err instanceof Error ? err.message : "تعذّرت المعاينة");
    } finally {
      setPreviewingFx(false);
    }
  };

  const submitFx = async (e: FormEvent) => {
    e.preventDefault();
    if (!canPostTx) return;
    if (!companyId) return;
    if (!fxAccount) return setFxError("اختر حساب الخزينة.");
    if (!fxCurrency) return setFxError("اختر العملة.");
    if (!(Number(fxAmountFc) > 0)) return setFxError("أدخل مبلغًا أكبر من صفر.");
    if (!(Number(fxRate) > 0)) return setFxError("أدخل سعر صرف أكبر من صفر.");
    if (!fxCounterpart) return setFxError("اختر الحساب المقابل.");
    setFxError(null);
    setSavingFx(true);
    try {
      await apiPost<FxDoc>("/treasury/fx-transactions/", {
        company: companyId,
        treasury_account: fxAccount ? Number(fxAccount) : null,
        kind: fxKind,
        currency: fxCurrency ? Number(fxCurrency) : null,
        amount_fc: Number(fxAmountFc),
        exchange_rate: Number(fxRate),
        transaction_date: fxDate,
        description: fxDesc,
        counterpart_account: fxCounterpart ? Number(fxCounterpart) : null,
        counterpart_book_amount: fxCounterpartBook ? Number(fxCounterpartBook) : null,
      });
      setFxAmountFc("");
      setFxCounterpartBook("");
      setFxDesc("");
      setFxPreview(null);
      await refreshFx();
      navigate("/treasury/fx");
    } catch (err) {
      setFxError(err instanceof Error ? err.message : "تعذّر حفظ المسودة");
    } finally {
      setSavingFx(false);
    }
  };

  const postFxDoc = async (id: number) => {
    if (fxBusyId != null) return;
    if (
      !window.confirm(
        "ترحيل مستند فروق العملة؟ سيُنشأ قيد محاسبي، ولا يُردّ إلا بقيد عكسي.",
      )
    )
      return;
    setFxError(null);
    setFxBusyId(id);
    try {
      await apiPost<FxDoc>(`/treasury/fx-transactions/${id}/post/`, {});
      await refreshFx();
      await refreshAccounts();
    } catch (err) {
      setFxError(err instanceof Error ? err.message : "تعذّر الترحيل");
    } finally {
      setFxBusyId(null);
    }
  };

  const reverseFxDoc = async (id: number) => {
    if (fxBusyId != null) return;
    if (!window.confirm("عكس مستند فروق العملة؟ سيُنشأ قيد عكسي.")) return;
    setFxError(null);
    setFxBusyId(id);
    try {
      await apiPost<FxDoc>(`/treasury/fx-transactions/${id}/reverse/`, {});
      await refreshFx();
      await refreshAccounts();
    } catch (err) {
      setFxError(err instanceof Error ? err.message : "تعذّر العكس");
    } finally {
      setFxBusyId(null);
    }
  };

  const loadUnrealized = async () => {
    setUnrealizedError(null);
    try {
      const result = await apiGet<FxUnrealized>(
        `/treasury/fx-transactions/unrealized/?company=${companyId}&as_of=${unrealizedDate}`,
      );
      setUnrealized(result);
    } catch (err) {
      setUnrealized(null);
      setUnrealizedError(err instanceof Error ? err.message : "تعذّر حساب الفروق");
    }
  };

  const postUnrealizedFx = async () => {
    if (postingUnrealized) return;
    if (
      !window.confirm(
        `ترحيل فروق العملة غير المحققة بتاريخ ${unrealizedDate}؟ سيُنشأ قيد تسوية، ولا يُردّ إلا بقيد عكسي.`,
      )
    )
      return;
    setUnrealizedError(null);
    setPostingUnrealized(true);
    try {
      const result = await apiPost<FxUnrealized>(
        "/treasury/fx-transactions/post-unrealized/",
        { company: companyId, as_of: unrealizedDate },
      );
      setUnrealized(result);
      await refreshAccounts();
    } catch (err) {
      setUnrealizedError(err instanceof Error ? err.message : "تعذّر ترحيل الفروق");
    } finally {
      setPostingUnrealized(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={
          isNewAccount
            ? "حساب خزينة جديد"
            : isNewTx
              ? "حركة خزينة جديدة"
              : isNewTransfer
                ? "تحويل جديد بين الحسابات"
                : isNewFx
                  ? "حركة عملة أجنبية جديدة"
                : isFx
                  ? "حركات الخزينة بالعملات الأجنبية"
                : isMovements
                  ? "حركات الخزينة"
                  : isTransfers
                    ? "تحويلات الخزينة"
                    : "حسابات الخزينة والبنوك"
        }
        subtitle={
          isNewAccount || isNewTx || isNewTransfer || isNewFx
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : isMovements
              ? "سجل القبض والصرف على حسابات الخزينة والبنوك"
              : isTransfers
                ? "التحويلات بين حسابات الخزينة وحالتها"
                : "حسابات النقدية والبنوك وأرصدتها"
        }
      />
      <div className="form-actions" style={{ marginBottom: "0.75rem", justifyContent: "flex-start" }}>
        <Link className="btn btn-outline-secondary" to="/treasury">الحسابات</Link>
        <Link className="btn btn-outline-secondary" to="/treasury/movements">الحركات</Link>
        <Link className="btn btn-outline-secondary" to="/treasury/transfers">التحويلات</Link>
        <Link className="btn btn-outline-secondary" to="/treasury/fx">عملات أجنبية</Link>
      </div>
      {isAccounts && (
      <TreasuryReconciliation
        rows={reconciliation.data ?? []}
        loading={reconciliation.loading}
        error={reconciliation.error}
      />
      )}
      {isAccounts && (
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/treasury/accounts/new">+ حساب جديد</CreateLink>
        </div>
        {(unlinked.data ?? []).length > 0 && (
          <div className="alert alert-warning">
            <div style={{ marginBottom: "0.5rem" }}>
              حسابات نقدية/بنكية في دليل الحسابات بلا سجل خزينة — أضفها كخزينة/بنك بدل إنشائها مرة ثانية:
            </div>
            <ul style={{ marginBottom: "0.5rem" }}>
              {(unlinked.data ?? []).map((a) => (
                <li key={a.id}>
                  {a.code} — {a.name_ar} (
                  {labelOf(TREASURY_KIND_AR, a.kind)}){" "}
                  <Button variant="outline-primary" size="sm" type="button" onClick={() => void adoptLedgerAccounts({ account: a.id })}
                  >
                    أضِفه ك{labelOf(TREASURY_KIND_AR, a.kind)}
                  </Button>
                </li>
              ))}
            </ul>
            <Button variant="secondary" type="button" onClick={() => void adoptLedgerAccounts({ all: true })}>
              ربط الكل
            </Button>
          </div>
        )}
        <ListFilters
          search={accSearch}
          onSearchChange={setAccSearch}
          searchPlaceholder="ابحث باسم الحساب…"
          count={(accounts.data ?? []).length}
          onClear={() => setAccSearch("")}
        />
        {accounts.loading ? (
          <Loading />
        ) : accounts.error ? (
          <ErrorBox message={accounts.error} />
        ) : (accounts.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد حسابات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الاسم</th>
                  <th>النوع</th>
                  <th>حساب الدليل</th>
                  <th>العملة</th>
                  <th className="num">الرصيد الحالي</th>
                </tr>
              </thead>
              <tbody>
                {(accounts.data ?? []).map((a) => (
                  <tr key={a.id}>
                    <td>{a.name}</td>
                    <td>{labelOf(TREASURY_KIND_AR, a.kind)}</td>
                    <td className="nowrap">
                      {a.account_code ? `${a.account_code} — ${a.account_name ?? ""}` : "—"}
                    </td>
                    <td>
                      {(currencies.data?.currencies ?? []).find(
                        (c) => c.id === a.currency,
                      )?.code ??
                        currencies.data?.base_currency?.code ??
                        "—"}
                    </td>
                    <td className="num nowrap">{fmtMoney(a.current_balance)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <ErrorBox message={accError} />
      </Card>
      )}

      {isNewAccount && !canCreateAccount && (
        <CreatePermissionNotice
          subject="حساب خزينة"
          permission="treasury:create"
          returnTo="/treasury"
        />
      )}
      {isNewAccount && canCreateAccount && (
        <Card title="بيانات الحساب">
          <div style={{ marginBottom: "0.75rem" }}>
            <Link className="btn btn-outline-secondary" to="/treasury">← رجوع للقائمة</Link>
          </div>
          <form className="form-grid" onSubmit={submitAccount}>
            <label className="field">
              <span>اسم الحساب *</span>
              <input
                value={accName}
                onChange={(e) => setAccName(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>النوع *</span>
              <select
                value={accKind}
                onChange={(e) => setAccKind(e.target.value)}
              >
                <option value="CASH">نقدية (خزينة)</option>
                <option value="BANK">بنك</option>
              </select>
            </label>
            <label className="field">
              <span>حساب الدليل *</span>
              <select
                value={accAccount}
                onChange={(e) => setAccAccount(e.target.value)}
              >
                <option value="">— اختر حساب النقدية أو البنك —</option>
                {(glAccounts.data ?? [])
                  // الخادم يُصفّي بـ?treasury=1 (نقدية وبنوك)؛ الفلتر
                  // المحلي حارس إضافي لو جاءت القائمة كاملة من خادم أقدم.
                  .filter((a) => a.kind === "asset")
                  .filter(
                    (a) =>
                      !(accounts.data ?? []).some(
                        (t) => t.account != null && t.account === a.id,
                      ),
                  )
                  .map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.code} — {a.name_ar}
                    </option>
                  ))}
              </select>
            </label>
            <label className="field">
              <span>الرصيد الافتتاحي</span>
              <input
                type="number"
                step="0.01"
                value={accOpening}
                onChange={(e) => setAccOpening(e.target.value)}
                placeholder="0.00"
              />
            </label>
            <label className="field">
              <span>العملة</span>
              <select
                value={accCurrency}
                onChange={(e) => setAccCurrency(e.target.value)}
              >
                <option value="">
                  — عملة الشركة ({currencies.data?.base_currency?.code ?? "…"}) —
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
            {accCurrency && (
              <>
                <label className="field">
                  <span>الرصيد الافتتاحي بالعملة الأجنبية (الفعلي) *</span>
                  <input
                    type="number"
                    step="0.01"
                    value={accOpeningFc}
                    onChange={(e) => setAccOpeningFc(e.target.value)}
                    placeholder="0.00"
                  />
                </label>
                <label className="field">
                  <span>سعر صرف الرصيد الافتتاحي (الفعلي) *</span>
                  <input
                    type="number"
                    step="0.000001"
                    value={accOpeningRate}
                    onChange={(e) => setAccOpeningRate(e.target.value)}
                    placeholder="0.00"
                  />
                </label>
              </>
            )}
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={savingAcc}>
                {savingAcc ? "جارٍ الحفظ…" : "إضافة حساب"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/treasury">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={accError} />
        </Card>
      )}

      {isNewTx && canPostTx && (
        <Card title="بيانات الحركة">
          <div style={{ marginBottom: "0.75rem" }}>
            <Link className="btn btn-outline-secondary" to="/treasury/movements">← رجوع للقائمة</Link>
          </div>
          <form className="form-col" onSubmit={submitTx}>
            <div className="form-grid">
              <label className="field">
                <span>حساب الخزينة *</span>
                <select
                  value={txAccount}
                  onChange={(e) => setTxAccount(e.target.value)}
                  required
                >
                  <option value="">— اختر الحساب —</option>
                  {(accounts.data ?? []).map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.name} ({labelOf(TREASURY_KIND_AR, a.kind)})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>نوع الحركة *</span>
                <select
                  value={txKind}
                  onChange={(e) => setTxKind(e.target.value)}
                >
                  <option value="RECEIPT">قبض</option>
                  <option value="PAYMENT">صرف</option>
                </select>
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={txAmount}
                  onChange={(e) => setTxAmount(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={txDate} onChange={(v) => setTxDate(v)} required />
              </label>
              <label className="field">
                <span>الحساب المقابل (دفتر الأستاذ)</span>
                <select
                  value={txCounterpart}
                  onChange={(e) => setTxCounterpart(e.target.value)}
                >
                  <option value="">— بدون حساب مقابل —</option>
                  {/* خ-11: الحسابات الرقابية لدفاتر المستندات لا تُختار مقابلًا يدويًا */}
                  {(counterpartAccounts.data ?? []).filter((a) => !a.control_role).map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.code} — {a.name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>البيان</span>
                <input
                  value={txDesc}
                  onChange={(e) => setTxDesc(e.target.value)}
                />
              </label>
            </div>
            <ErrorBox message={txError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={savingTx}>
                {savingTx ? "جارٍ الحفظ…" : "تسجيل الحركة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/treasury/movements">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {isNewTransfer && canPostTx && (
        <Card title="بيانات التحويل">
          <div style={{ marginBottom: "0.75rem" }}>
            <Link className="btn btn-outline-secondary" to="/treasury/transfers">← رجوع للقائمة</Link>
          </div>
          <form className="form-col" onSubmit={submitTransfer}>
            <div className="form-grid">
              <label className="field">
                <span>من حساب *</span>
                <select
                  value={trFrom}
                  onChange={(e) => setTrFrom(e.target.value)}
                  required
                >
                  <option value="">— اختر الحساب —</option>
                  {((trDestinations.data ?? []).length
                    ? (trDestinations.data ?? [])
                    : (accounts.data ?? []).map((a) => ({ id: a.id, name: a.name, kind: a.kind, branch_name: "" }))
                  ).map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.branch_name
                        ? `${a.name} — ${a.branch_name}`
                        : `${a.name} (${labelOf(TREASURY_KIND_AR, a.kind)})`}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>إلى حساب *</span>
                <select
                  value={trTo}
                  onChange={(e) => setTrTo(e.target.value)}
                  required
                >
                  <option value="">— اختر الحساب —</option>
                  {(accounts.data ?? []).map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.name} ({labelOf(TREASURY_KIND_AR, a.kind)})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={trAmount}
                  onChange={(e) => setTrAmount(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>المبلغ الأجنبي (إن كان أحد الطرفين بعملة أجنبية) *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={trAmountFc}
                  onChange={(e) => setTrAmountFc(e.target.value)}
                />
              </label>
              <label className="field">
                <span>سعر الصرف (مع الأجنبي) *</span>
                <input
                  type="number"
                  step="0.000001"
                  min="0"
                  value={trRate}
                  onChange={(e) => setTrRate(e.target.value)}
                />
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={trDate} onChange={(v) => setTrDate(v)} required />
              </label>
              <label className="field">
                <span>البيان</span>
                <input
                  value={trDesc}
                  onChange={(e) => setTrDesc(e.target.value)}
                />
              </label>
            </div>
            <ErrorBox message={trError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={savingTr}>
                {savingTr ? "جارٍ التحويل…" : "تنفيذ التحويل"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/treasury/transfers">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}


      {isTransfers && (
        <Card>
          <div style={{ marginBottom: "0.75rem" }}>
            <CreateLink className="btn btn-primary" to="/treasury/transfers/new">+ تحويل جديد</CreateLink>
          </div>
          <ErrorBox message={trError} />
          {(transfers.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد تحويلات بعد." />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>التاريخ</th>
                    <th>من</th>
                    <th>إلى</th>
                    <th className="num">المبلغ</th>
                    <th>الحالة</th>
                    <th>إجراءات</th>
                  </tr>
                </thead>
                <tbody>
                  {(transfers.data ?? []).map((t) => (
                    <tr key={t.id}>
                      <td className="nowrap">{fmtDateDMY(t.transfer_date)}</td>
                      <td>{t.from_account_name ?? t.from_account}</td>
                      <td>{t.to_account_name ?? t.to_account}</td>
                      <td className="num">{fmtMoney(t.amount)}</td>
                      <td>{t.status_display ?? t.status}</td>
                      <td>
                        {canDelete && t.status === "DRAFT" && (
                          <Button variant="danger" type="button" onClick={() => deleteDraft(`/treasury/transfers/${t.id}/`, refreshTransfers)}>
                            حذف المسودة
                          </Button>
                        )}
                        {canReverse && t.status === "POSTED" && (
                          <Button variant="danger" type="button" onClick={() => reverseTransfer(t.id)}
                          >
                            عكس
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {isMovements && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/treasury/movements/new">+ حركة جديدة</CreateLink>
        </div>
        <ListFilters
          search={txSearch}
          onSearchChange={setTxSearch}
          searchPlaceholder="ابحث في البيان…"
          statusOptions={[
            { value: "RECEIPT", label: "قبض" },
            { value: "PAYMENT", label: "صرف" },
          ]}
          status={txStatus}
          onStatusChange={setTxStatus}
          showDates
          dateFrom={txDateFrom}
          dateTo={txDateTo}
          onDateFromChange={setTxDateFrom}
          onDateToChange={setTxDateTo}
          count={(transactions.data ?? []).length}
          onClear={() => {
            setTxSearch("");
            setTxStatus("");
            setTxDateFrom("");
            setTxDateTo("");
          }}
        />
        {transactions.loading ? (
          <Loading />
        ) : transactions.error ? (
          <ErrorBox message={transactions.error} />
        ) : (transactions.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد حركات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th>النوع</th>
                  <th className="num">المبلغ</th>
                  <th>البيان</th>
                </tr>
              </thead>
              <tbody>
                {(transactions.data ?? []).map((t) => (
                  <tr key={t.id}>
                    <td className="nowrap">{fmtDateDMY(t.transaction_date)}</td>
                    <td>
                      {t.kind === "RECEIPT"
                        ? "قبض"
                        : t.kind === "PAYMENT"
                          ? "صرف"
                          : t.kind}
                    </td>
                    <td className="num">{fmtMoney(t.amount)}</td>
                    <td>{t.description ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="الحركات السالبة المؤكدة — آخر أسبوع">
        {negativeWeekly.loading ? (
          <Loading />
        ) : negativeWeekly.error ? (
          <ErrorBox message={negativeWeekly.error} />
        ) : (negativeWeekly.data?.rows ?? []).length === 0 ? (
          <p className="muted">لا حركات سالبة مؤكدة في آخر أسبوع.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>وقت التأكيد</th>
                  <th>أكّدها</th>
                  <th>القيد</th>
                  <th>الحساب</th>
                  <th className="num">الرصيد قبل</th>
                  <th className="num">الرصيد بعد</th>
                </tr>
              </thead>
              <tbody>
                {(negativeWeekly.data?.rows ?? []).map((r, i) => (
                  <tr key={i}>
                    <td className="nowrap">{fmtDateTimeDMY(r.confirmed_at)}</td>
                    <td>{r.confirmed_by ?? "—"}</td>
                    <td>{r.journal_label}</td>
                    <td>{r.account_name}</td>
                    <td className="num">{fmtMoney(r.current_balance)}</td>
                    <td className="num">{fmtMoney(r.resulting_balance)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
        </>
      )}

      {isFx && (
        <>
          <Card title="حركات العملات الأجنبية">
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/treasury/fx/new">+ حركة بعملة أجنبية</CreateLink>
            </div>
            {fxDocs.loading ? (
              <Loading />
            ) : fxDocs.error ? (
              <ErrorBox message={fxDocs.error} />
            ) : (fxDocs.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد حركات بعملات أجنبية بعد." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>التاريخ</th>
                      <th>الحساب</th>
                      <th>النوع</th>
                      <th className="num">المبلغ الأجنبي</th>
                      <th className="num">سعر الصرف</th>
                      <th className="num">المبلغ الأساسي</th>
                      <th>الحالة</th>
                      <th>إجراء</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(fxDocs.data ?? []).map((d) => (
                      <tr key={d.id}>
                        <td className="nowrap">{fmtDateDMY(d.transaction_date)}</td>
                        <td>{d.treasury_account_name}</td>
                        <td>{d.kind_display}</td>
                        <td className="nowrap">{d.amount_fc} {d.currency_code}</td>
                        <td className="nowrap">{d.exchange_rate}</td>
                        <td className="nowrap num">{fmtMoney(d.base_amount)}</td>
                        <td>{d.status_display}</td>
                        <td className="nowrap">
                          {canDelete && d.status === "DRAFT" && (
                            <Button variant="danger" type="button" disabled={fxBusyId === d.id} onClick={() => deleteDraft(`/treasury/fx-transactions/${d.id}/`, refreshFx)}>
                              حذف المسودة
                            </Button>
                          )}
                          {canPostTx && d.status === "DRAFT" && (
                            <Button
                              variant="primary"
                              type="button"
                              disabled={fxBusyId === d.id}
                              onClick={() => postFxDoc(d.id)}
                            >
                              ترحيل
                            </Button>
                          )}
                          {canReverse && d.status === "POSTED" && (
                            <Button
                              variant="danger"
                              type="button"
                              disabled={fxBusyId === d.id}
                              onClick={() => reverseFxDoc(d.id)}
                            >
                              عكس
                            </Button>
                          )}
                          {d.status !== "DRAFT" && d.status !== "POSTED" && "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <ErrorBox message={fxError} />
          </Card>
          <Card title="فروق العملة غير المحققة">
            <p className="muted">
              تقييم أرصدة الخزينة بالعملات الأجنبية بسعر الإقفال حتى تاريخ. الفرق يُرحَّل إلى حساب
              منفصل (4720/5720) ولا يمسّ فروق العملة المحققة.
            </p>
            <div className="form-actions" style={{ justifyContent: "flex-start", alignItems: "end" }}>
              <label className="field">
                <span>تاريخ التقييم</span>
                <DateInput value={unrealizedDate} onChange={setUnrealizedDate} />
              </label>
              <Button variant="outline-secondary" type="button" onClick={loadUnrealized}>
                احتساب الفروق
              </Button>
              {canPostTx && unrealized && Number(unrealized.total_difference) !== 0 && (
                <Button variant="primary" type="button" onClick={postUnrealizedFx} disabled={postingUnrealized}>
                  {postingUnrealized ? "جارٍ الترحيل…" : "ترحيل الفرق"}
                </Button>
              )}
            </div>
            <ErrorBox message={unrealizedError} />
            {unrealized && (
              <>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الحساب</th>
                        <th>العملة</th>
                        <th className="num">الرصيد الأجنبي</th>
                        <th className="num">القيمة الدفترية</th>
                        <th className="num">سعر الإقفال</th>
                        <th className="num">القيمة المعدّلة</th>
                        <th className="num">الفرق</th>
                        <th>غير قابل للتقييم</th>
                      </tr>
                    </thead>
                    <tbody>
                      {unrealized.rows.length === 0 ? (
                        <TableEmpty colSpan={8} text="لا أرصدة بعملات أجنبية حتى هذا التاريخ." />
                      ) : (
                        unrealized.rows.map((r) => (
                          <tr key={r.treasury_account + r.currency}>
                            <td>{r.treasury_account}</td>
                            <td>{r.currency}</td>
                            <td className="nowrap">{r.fc_balance}</td>
                            <td className="nowrap num">{fmtMoney(r.book_value)}</td>
                            <td className="nowrap">{r.rate}</td>
                            <td className="nowrap num">{fmtMoney(r.revalued)}</td>
                            <td className="nowrap num">{fmtMoney(r.difference)}</td>
                            <td className="nowrap num">
                              {Number(r.unrevalued_base ?? 0) !== 0 ? fmtMoney(r.unrevalued_base) : "—"}
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                    <tfoot>
                      <tr>
                        <th colSpan={7}>الإجمالي</th>
                        <th className="nowrap">{fmtMoney(unrealized.total_difference)}</th>
                        <th className="nowrap">
                          {Number(unrealized.total_unrevalued_base ?? 0) !== 0
                            ? fmtMoney(unrealized.total_unrevalued_base)
                            : "—"}
                        </th>
                      </tr>
                    </tfoot>
                  </table>
                </div>
                {unrealized.rows
                  .filter((r) => Number(r.unrevalued_base ?? 0) !== 0)
                  .map((r) => (
                    <p key={r.treasury_account + r.currency} className="error-box" role="alert">
                      {r.treasury_account} ({r.currency}) — مبلغ {fmtMoney(r.unrevalued_base)} بالعملة الأساسية خارج
                      إعادة التقييم: رصيد افتتاحي أو حركة أساسية أو تحويل بلا مبلغ أجنبي محفوظ، ولا يدخل في الفرق أعلاه.
                    </p>
                  ))}
                {unrealized.journal_entry_id && (
                  <p className="muted">رُحّل الفرق بقيد رقم {unrealized.journal_entry_id}.</p>
                )}
              </>
            )}
          </Card>
        </>
      )}

      {isNewFx && (canPostTx || canViewTx) && (
        <Card title="بيانات الحركة بالعملة الأجنبية">
          <div style={{ marginBottom: "0.75rem" }}>
            <Link className="btn btn-outline-secondary" to="/treasury/fx">← رجوع للقائمة</Link>
          </div>
          <form className="form-col" onSubmit={submitFx}>
            <div className="form-grid">
              <label className="field">
                <span>حساب الخزينة</span>
                <select value={fxAccount} onChange={(e) => setFxAccount(e.target.value)} required>
                  <option value="">— اختر —</option>
                  {(accounts.data ?? []).map((a) => (
                    <option key={a.id} value={a.id}>{a.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>النوع</span>
                <select value={fxKind} onChange={(e) => setFxKind(e.target.value)}>
                  <option value="RECEIPT">قبض</option>
                  <option value="PAYMENT">صرف</option>
                </select>
              </label>
              <label className="field">
                <span>العملة</span>
                <select value={fxCurrency} onChange={(e) => setFxCurrency(e.target.value)} required>
                  <option value="">— اختر —</option>
                  {(currencies.data?.currencies ?? []).map((c) => (
                    <option key={c.id} value={c.id}>{c.code} — {c.name_ar}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المبلغ بالعملة الأجنبية</span>
                <input type="number" step="0.01" min="0.01" value={fxAmountFc} onChange={(e) => setFxAmountFc(e.target.value)} required />
              </label>
              <label className="field">
                <span>سعر الصرف</span>
                <input type="number" step="0.000001" min="0.000001" value={fxRate} onChange={(e) => setFxRate(e.target.value)} required />
              </label>
              <label className="field">
                <span>التاريخ</span>
                <DateInput value={fxDate} onChange={setFxDate} />
              </label>
              <label className="field">
                <span>الحساب المقابل</span>
                <select value={fxCounterpart} onChange={(e) => setFxCounterpart(e.target.value)} required>
                  <option value="">— اختر —</option>
                  {(counterpartAccounts.data ?? []).map((a) => (
                    <option key={a.id} value={a.id}>{a.code} — {a.name_ar}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>القيمة الدفترية للمقابل (اختياري)</span>
                <input type="number" step="0.01" min="0.01" value={fxCounterpartBook} onChange={(e) => setFxCounterpartBook(e.target.value)} />
                <small className="muted">قيمة الذمة بالدفاتر؛ فرقها عن المقبوض ربح/خسارة عملة محقق.</small>
              </label>
              <label className="field">
                <span>البيان</span>
                <input value={fxDesc} onChange={(e) => setFxDesc(e.target.value)} />
              </label>
            </div>
            <div className="form-actions">
              {canViewTx && <Button variant="outline-secondary" type="button" onClick={previewFx} disabled={previewingFx}>
                {previewingFx ? "جارٍ الحساب…" : "معاينة المبلغ الأساسي"}
              </Button>}
              {canPostTx && <Button variant="primary" type="submit" disabled={savingFx}>
                {savingFx ? "جارٍ الحفظ…" : "حفظ كمسودة"}
              </Button>}
              <Link className="btn btn-outline-secondary" to="/treasury/fx">رجوع للقائمة</Link>
            </div>
            {fxPreview && (
              <p className="muted">
                المبلغ الأساسي: <strong>{fmtMoney(fxPreview.base_amount)}</strong> — الرصيد قبل:{" "}
                {fmtMoney(fxPreview.balance_before)} — بعد: {fmtMoney(fxPreview.balance_after)}
                {fxPreview.negative_warning ? " (الرصيد سيصبح سالبًا — يحتاج تأكيدًا عند الترحيل)" : ""}
              </p>
            )}
            <ErrorBox message={fxError} />
            <p className="muted">الحفظ ينشئ مسودة فقط؛ لا حركة ولا قيد قبل الترحيل من القائمة.</p>
          </form>
        </Card>
      )}
    </div>
  );
}
