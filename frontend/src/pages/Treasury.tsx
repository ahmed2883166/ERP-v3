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
import { DataTable, Card, CreatePermissionNotice, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { fmtDateDMY, fmtDateTimeDMY, todayISO } from "../dates";
import { TREASURY_KIND_AR, labelOf } from "../labels";
import { DateInput } from "../components/DateInput";
import { TreasuryReconciliation } from "../components/TreasuryReconciliation";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { JournalEntryCard } from "../components/JournalEntryCard";
import { SearchSelect } from "../components/SearchSelect";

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
  /** القيد المرحّل للحركة — منه يُفتح كارت القيد بسطوره. */
  journal_entry?: number | null;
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
  // كارت القيد المفتوح من عمود «القيد» في جدول الحركات.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [savingAcc, setSavingAcc] = useState(false);
  const [savingTx, setSavingTx] = useState(false);

  const [accName, setAccName] = useState("");
  const [accKind, setAccKind] = useState("CASH");
  const [accCurrency, setAccCurrency] = useState("");
  // حساب الدليل مطلوب عند السيرفر: بلا اختياره يفشل الإنشاء 400.
  const [accAccount, setAccAccount] = useState("");
  const [accOpening, setAccOpening] = useState("");
  // تاريخ الرصيد الافتتاحي: فارغ = بداية أقدم سنة مالية (افتراضي الخادم).
  // بلا الحقل كان الرصيد يُقيَّد بتاريخ التشغيل فتختل مطابقة أول المدة.
  const [accOpeningDate, setAccOpeningDate] = useState("");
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
  // بند ٥٠: التحويل بين عملتين مختلفتين — المبلغ المستلم بعملة الحساب الوجهة
  // يُدخل صراحة فقط حين تكون العملتان أجنبيتين ومختلفتين (لا سعر واحد يربطهما).
  const [trToAmount, setTrToAmount] = useState("");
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
    /** عملة الحساب (فارغة = عملة الشركة) — بها يظهر سعر الصرف ويُحسب الفرق. */
    currency?: string | null;
  };
  const trDestinations = useLoad<TreasuryDestination[]>(
    () => apiGet<TreasuryDestination[]>(`/treasury/accounts/transfer-destinations/?company=${companyId}`),
    [companyId],
  );
  // عملة كل حساب (فارغة = عملة الشركة): بها تُعرف الحاجة لسعر الصرف، والفرق
  // بين سعر التحويل وسعر الدفتر. القائمة تشمل كل حسابات الشركة.
  const trCurrencyOf = (id: string): string => {
    if (!id) return "";
    const row = (trDestinations.data ?? []).find((a) => a.id === Number(id));
    return row?.currency ?? "";
  };
  const trCrossCurrency = Boolean(trFrom && trTo && trFrom !== trTo && trCurrencyOf(trFrom) !== trCurrencyOf(trTo));
  const trFromForeign = trCurrencyOf(trFrom) !== "";
  const trToForeign = trCurrencyOf(trTo) !== "";
  const trBothForeign = trCrossCurrency && trFromForeign && trToForeign;
  // المبلغ المستلم كما سيحسبه السيرفر (المستلم بعملة الشركة: المصدر × السعر،
  // والمستلم بعملة أجنبية: المصدر ÷ السعر).
  const trReceivedAmount = (): number | null => {
    if (!trCrossCurrency) return null;
    if (trBothForeign) return Number(trToAmount) > 0 ? Number(trToAmount) : null;
    const amount = Number(trAmount);
    const rate = Number(trRate);
    if (!(amount > 0) || !(rate > 0)) return null;
    return trToForeign ? amount / rate : amount * rate;
  };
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
    // بند ٥٠: سعر الصرف إلزامي وأكبر من صفر بين عملتين مختلفتين.
    if (trCrossCurrency && !(Number(trRate) > 0))
      return setTrError("سعر الصرف مطلوب وأكبر من صفر للتحويل بين عملتين مختلفتين.");
    if (trBothForeign && !(Number(trToAmount) > 0))
      return setTrError("أدخل المبلغ المستلم بعملة الحساب الوجهة.");
    setTrError(null);
    setSavingTr(true);
    try {
      await apiPost<TreasuryTransfer>("/treasury/transfers/", {
        company: companyId,
        from_account: trFrom ? Number(trFrom) : null,
        to_account: trTo ? Number(trTo) : null,
        // بين عملتين مختلفتين: مبلغ المصدر بعملته، والسعر، والمبلغ المستلم عند
        // اختلاف العملتين الأجنبيتين. بعملة واحدة: المبلغ الأساسي (والمبلغ
        // الأجنبي إن كان الطرفان بعملة أجنبية واحدة) كما كان بالحرف.
        amount: trCrossCurrency ? null : Number(trAmount),
        from_amount: Number(trAmount),
        // الحقلان يُرسلان دائمًا (بقيمة null عند عدم إدخالهما) لأن عقد شاشات الإنشاء
        // يقرأ المفاتيح من الحمولة نصًّا؛ الخادم يرفض أحدهما بلا الآخر برسالته.
        amount_fc: !trCrossCurrency && trAmountFc ? Number(trAmountFc) : null,
        exchange_rate: trRate ? Number(trRate) : null,
        to_amount: trBothForeign && trToAmount ? Number(trToAmount) : null,
        transfer_date: trDate,
        description: trDesc,
      });
      setTrAmount("");
      setTrAmountFc("");
      setTrToAmount("");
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

  // عكس حركة خزينة يدوية (بند ٩): الـendpoint موجود في الخادم من زمان
  // (treasury/views.py:462) لكن الشاشة ما كانش فيها زرار له — التحويلات
  // وحركات العملة فقط. القيد العكسي يعيد رصيد الحساب كما كان.
  const reverseTransaction = async (t: TreasuryTx) => {
    const kindAr = t.kind === "RECEIPT" ? "قبض" : t.kind === "PAYMENT" ? "صرف" : t.kind;
    if (
      !window.confirm(
        `عكس ${kindAr} بمبلغ ${fmtMoney(t.amount)}؟ سيُرحَّل قيد عكسي ويعود رصيد الخزينة كما كان.`,
      )
    )
      return;
    setTxError(null);
    try {
      await apiPost<TreasuryTx>(`/treasury/transactions/${t.id}/reverse/`, {});
      await refreshTx();
      await refreshAccounts();
      await refreshRecon();
    } catch (err) {
      setTxError(err instanceof Error ? err.message : "تعذّر عكس الحركة");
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
        opening_date: accOpeningDate || null,
        // ب-1: الافتتاحي الأجنبي بمبلغه الفعلي وسعره الفعلي — الخادم
        // يرفض الاشتقاق من سعر الجدول.
        opening_amount_fc: accOpeningFc ? Number(accOpeningFc) : null,
        opening_rate: accOpeningRate ? Number(accOpeningRate) : null,
      });
      setAccName("");
      setAccCurrency("");
      setAccAccount("");
      setAccOpening("");
      setAccOpeningDate("");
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
            ? // العنوان ما يطلبش «املأ البيانات» والشاشة أصلاً بلا فورم (مفيش صلاحية).
              isNewAccount && !canCreateAccount
              ? undefined
              : "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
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
          <DataTable
            tableClassName="table--mobile-cards"
            rows={accounts.data ?? []}
            rowKey={(a) => a.id}
            columns={[
              {
                // «النوع» و«حساب الدليل» نزلوا سطرًا ثانويًا تحت الاسم: عمودان
                // كانا يخرجان الجدول عن الحاوية عند 1024.
                key: "c0",
                header: "الاسم",
                emphasis: "name",
                render: (a) => a.name,
                secondary: (a) =>
                  `${labelOf(TREASURY_KIND_AR, a.kind)} · ${
                    a.account_code ? `${a.account_code} — ${a.account_name ?? ""}` : "—"
                  }`,
              },
              {
                key: "c3",
                header: "العملة",
                render: (a) => (
                  <>
  {(currencies.data?.currencies ?? []).find(
    (c) => c.id === a.currency,
  )?.code ??
    currencies.data?.base_currency?.code ??
    "—"}
                  </>
                ),
              },
              {
                key: "c4",
                header: "الرصيد الحالي",
                render: (a) => fmtMoney(a.current_balance),
              },
            ]}
          />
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
              <SearchSelect
                bare
                ariaLabel="حساب الدليل"
                value={accAccount}
                onChange={setAccAccount}
                emptyLabel="— اختر حساب النقدية أو البنك —"
                placeholder="كود الحساب أو اسمه"
                options={(glAccounts.data ?? [])
                  // الخادم يُصفّي بـ?treasury=1 (نقدية وبنوك)؛ الفلتر المحلي حارس إضافي.
                  .filter((a) => a.kind === "asset")
                  .filter(
                    (a) =>
                      !(accounts.data ?? []).some(
                        (t) => t.account != null && t.account === a.id,
                      ),
                  )
                  .map((a) => ({ value: String(a.id), label: a.name_ar, code: a.code }))}
              />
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
              <span>تاريخ الرصيد الافتتاحي</span>
              <input
                type="date"
                value={accOpeningDate}
                onChange={(e) => setAccOpeningDate(e.target.value)}
                title="تاريخ قيد الرصيد الافتتاحي في الدفاتر. اتركه فارغًا ليُقيَّد على بداية أقدم سنة مالية للشركة."
              />
              <small className="muted">فارغ = بداية أقدم سنة مالية للشركة.</small>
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
                <SearchSelect
                  bare
                  required
                  ariaLabel="حساب الخزينة"
                  value={txAccount}
                  onChange={setTxAccount}
                  emptyLabel="— اختر الحساب —"
                  placeholder="اسم الخزينة أو البنك"
                  options={(accounts.data ?? []).map((a) => ({
                    value: String(a.id),
                    label: a.name,
                    extra: labelOf(TREASURY_KIND_AR, a.kind),
                  }))}
                />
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
                <SearchSelect
                  bare
                  required
                  ariaLabel="من حساب"
                  value={trFrom}
                  onChange={setTrFrom}
                  emptyLabel="— اختر الحساب —"
                  placeholder="اسم الخزينة أو البنك"
                  options={((trDestinations.data ?? []).length
                    ? (trDestinations.data ?? [])
                    : (accounts.data ?? []).map((a) => ({ id: a.id, name: a.name, kind: a.kind, branch_name: "" }))
                  ).map((a) => ({
                    value: String(a.id),
                    label: a.branch_name ? `${a.name} — ${a.branch_name}` : a.name,
                    extra: labelOf(TREASURY_KIND_AR, a.kind),
                  }))}
                />
              </label>
              <label className="field">
                <span>إلى حساب *</span>
                <SearchSelect
                  bare
                  required
                  ariaLabel="إلى حساب"
                  value={trTo}
                  onChange={setTrTo}
                  emptyLabel="— اختر الحساب —"
                  placeholder="اسم الخزينة أو البنك"
                  options={(accounts.data ?? []).map((a) => ({
                    value: String(a.id),
                    label: a.name,
                    extra: labelOf(TREASURY_KIND_AR, a.kind),
                  }))}
                />
              </label>
              <label className="field">
                <span>المبلغ {trCrossCurrency ? "بعملة الحساب المصدر" : ""} *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={trAmount}
                  onChange={(e) => setTrAmount(e.target.value)}
                  required
                />
              </label>
              {!trCrossCurrency && (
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
              )}
              {(trCrossCurrency || trFromForeign || trToForeign) && (
                <label className="field">
                  <span>سعر الصرف {trCrossCurrency ? "(عملة الشركة لكل وحدة من الطرف الأجنبي) *" : "(مع الأجنبي) *"}</span>
                  <input
                    type="number"
                    step="0.000001"
                    min="0"
                    value={trRate}
                    onChange={(e) => setTrRate(e.target.value)}
                    required={trCrossCurrency}
                  />
                </label>
              )}
              {trBothForeign ? (
                <label className="field">
                  <span>المبلغ المستلم بعملة الحساب الوجهة *</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={trToAmount}
                    onChange={(e) => setTrToAmount(e.target.value)}
                    required
                  />
                </label>
              ) : (
                trCrossCurrency &&
                trReceivedAmount() !== null && (
                  <div className="field">
                    <span>المبلغ المستلم</span>
                    <strong>{fmtMoney(trReceivedAmount() as number)}</strong>
                  </div>
                )
              )}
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
          <DataTable
            tableClassName="table--mobile-cards"
            rows={transfers.data ?? []}
            rowKey={(t) => t.id}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (t) => fmtDateDMY(t.transfer_date),
              },
              {
                // «إلى» نزل سطرًا ثانويًا تحت «من»: عمودان كانا يخرجان جدول
                // التحويلات عن الحاوية عند 1024.
                key: "c1",
                header: "من",
                emphasis: "name",
                render: (t) => t.from_account_name ?? t.from_account,
                // بند ٥٠: سجل التحويل بين عملتين — المصدر × السعر = المستلم،
                // والفرق إن وُجد — في السطر الثانوي المخصص للحقول الزايدة.
                secondary: (t) =>
                  `إلى ${t.to_account_name ?? t.to_account}` +
                  (t.exchange_rate
                    ? // المعادلة معزولة LTR (U+2066/U+2069): بلا العزل يقرأها
                      // المتصفح من اليمين فيقلب ترتيب المبلغ والسعر.
                      ` · \u2066${fmtMoney(t.from_amount ?? t.amount)} × ${Number(t.exchange_rate)} = ${fmtMoney(
                        t.to_amount ?? t.amount,
                      )}\u2069${Number(t.fx_difference) ? ` · فرق ${fmtMoney(t.fx_difference)}` : ""}`
                    : ""),
              },
              {
                key: "c3",
                header: "المبلغ",
                numeric: true,
                render: (t) => fmtMoney(t.amount),
              },
              {
                key: "c4",
                header: "الحالة",
                render: (t) => t.status_display ?? t.status,
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "9rem",
                render: (t) => {
                  const canDeleteRow = canDelete && t.status === "DRAFT";
                  const canReverseRow = canReverse && t.status === "POSTED";
                  if (!canDeleteRow && !canReverseRow) return "—";
                  return (
                    <RowActions
                      primary={
                        <>
                          {/* العكس أولًا، والحذف آخرًا بلون تحذيري — مفيش إجراء في مكانين. */}
                          {canReverseRow && (
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => reverseTransfer(t.id)}>
                              عكس
                            </Button>
                          )}
                          {canDeleteRow && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              onClick={() => deleteDraft(`/treasury/transfers/${t.id}/`, refreshTransfers)}
                            >
                              حذف المسودة
                            </Button>
                          )}
                        </>
                      }
                    />
                  );
                },
              },
            ]}
          />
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
          <DataTable
            tableClassName="table--mobile-cards"
            rows={transactions.data ?? []}
            rowKey={(t) => t.id}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (t) => fmtDateDMY(t.transaction_date),
              },
              {
                key: "c1",
                header: "النوع",
                render: (t) => (
                  <>
  {t.kind === "RECEIPT"
    ? "قبض"
    : t.kind === "PAYMENT"
      ? "صرف"
      : t.kind}
                  </>
                ),
              },
              {
                key: "c2",
                header: "المبلغ",
                numeric: true,
                render: (t) => fmtMoney(t.amount),
              },
              {
                key: "c3",
                header: "البيان",
                render: (t) => t.description ?? "—",
              },
              {
                // عمود «القيد»: كل حركة نقدية/بنكية لها قيد، وكانت الشاشة
                // تعرض الحركة بلا أي طريق لقيدها (قاعدة أحمد ٢٧/١٢).
                key: "cj",
                header: "القيد",
                width: "7rem",
                render: (t) =>
                  t.journal_entry ? (
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setJournalFor(t.journal_entry ?? null)}
                      title="عرض القيد بسطوره"
                    >
                      عرض القيد
                    </Button>
                  ) : (
                    <span className="muted">—</span>
                  ),
              },
              {
                // حالة العكس: الحركة المعكوسة تُقرأ من قيدها العكسي برقمه،
                // والقابلة للعكس (يدوية مرحّلة غير معكوسة) يظهر لها الزرار
                // وحدها — حركة المستند تُعكس من مستندها لا من هنا.
                key: "crev",
                header: "العكس",
                width: "8.5rem",
                render: (t) =>
                  t.is_reversed ? (
                    <div>
                      <span
                        className="badge"
                        style={{
                          background: "var(--danger-soft)",
                          color: "var(--danger)",
                          border: "1px dashed var(--danger)",
                        }}
                      >
                        معكوس
                      </span>
                      {t.reversal_journal_number && (
                        <Link
                          className="btn btn-link btn-sm p-0"
                          style={{ fontSize: "0.72rem", textDecoration: "none" }}
                          to={`/accounting/journals?search=${encodeURIComponent(t.reversal_journal_number)}`}
                          title="القيد العكسي في شاشة القيود"
                        >
                          عكسي {t.reversal_journal_number}
                        </Link>
                      )}
                    </div>
                  ) : t.can_reverse && canReverse ? (
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => void reverseTransaction(t)}
                      title="ترحيل قيد عكسي يعيد رصيد الخزينة كما كان"
                    >
                      عكس
                    </Button>
                  ) : (
                    <span className="muted">—</span>
                  ),
              },
            ]}
          />
        )}
      </Card>
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الحركة النقدية" onClose={() => setJournalFor(null)} />
      )}
      <Card title="الحركات السالبة المؤكدة — آخر أسبوع">
        {negativeWeekly.loading ? (
          <Loading />
        ) : negativeWeekly.error ? (
          <ErrorBox message={negativeWeekly.error} />
        ) : (negativeWeekly.data?.rows ?? []).length === 0 ? (
          <p className="muted">لا حركات سالبة مؤكدة في آخر أسبوع.</p>
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={negativeWeekly.data?.rows ?? []}
            rowKey={(r, i) => `${r.confirmed_at}-${i}`}
            columns={[
              {
                key: "c0",
                header: "وقت التأكيد",
                render: (r) => fmtDateTimeDMY(r.confirmed_at),
              },
              {
                key: "c1",
                header: "أكّدها",
                render: (r) => r.confirmed_by ?? "—",
              },
              {
                key: "c2",
                header: "القيد",
                render: (r) => r.journal_label,
              },
              {
                key: "c3",
                header: "الحساب",
                render: (r) => r.account_name,
              },
              {
                key: "c4",
                header: "الرصيد قبل",
                numeric: true,
                render: (r) => fmtMoney(r.current_balance),
              },
              {
                key: "c5",
                header: "الرصيد بعد",
                numeric: true,
                render: (r) => fmtMoney(r.resulting_balance),
              },
            ]}
          />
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
          <DataTable
            tableClassName="table--mobile-cards"
            rows={fxDocs.data ?? []}
            rowKey={(d) => d.id}
            renderDetailRow={(d) => (
              <div className="report-detail-row">
                <span><span className="muted">النوع: </span>{d.kind_display}</span>
                <span><span className="muted">الحالة: </span>{d.status_display}</span>
                <span><span className="muted">سعر الصرف: </span>{d.exchange_rate}</span>
              </div>
            )}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (d) => fmtDateDMY(d.transaction_date),
              },
              {
                key: "c1",
                header: "الحساب",
                render: (d) => d.treasury_account_name,
              },
              {
                key: "c3",
                header: "المبلغ الأجنبي",
                render: (d) => `${d.amount_fc} ${d.currency_code}`,
              },

              {
                key: "c5",
                header: "المبلغ الأساسي",
                render: (d) => fmtMoney(d.base_amount),
              },
              {
                key: "c7",
                header: "إجراء",
                width: "9rem",
                render: (d) => {
                  const canDeleteRow = canDelete && d.status === "DRAFT";
                  const canPostRow = canPostTx && d.status === "DRAFT";
                  const canReverseRow = canReverse && d.status === "POSTED";
                  if (!canDeleteRow && !canPostRow && !canReverseRow) return "—";
                  return (
                    <RowActions
                      primary={
                        <>
                          {canPostRow && (
                            <Button
                              variant="primary"
                              size="sm"
                              type="button"
                              disabled={fxBusyId === d.id}
                              onClick={() => postFxDoc(d.id)}
                            >
                              ترحيل
                            </Button>
                          )}
                          {canReverseRow && (
                            <Button
                              variant="outline-secondary"
                              size="sm"
                              type="button"
                              disabled={fxBusyId === d.id}
                              onClick={() => reverseFxDoc(d.id)}
                            >
                              عكس
                            </Button>
                          )}
                          {canDeleteRow && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              disabled={fxBusyId === d.id}
                              onClick={() => deleteDraft(`/treasury/fx-transactions/${d.id}/`, refreshFx)}
                            >
                              حذف المسودة
                            </Button>
                          )}
                        </>
                      }
                    />
                  );
                },
              },
            ]}
          />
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
                <DataTable
                  tableClassName="table--mobile-cards"
                  rowKey={(r) => `${r.treasury_account}-${r.currency}`}
                  emptyMessage="لا أرصدة بعملات أجنبية حتى هذا التاريخ."
                  columns={[
                    { key: "account", header: "الحساب", width: "6rem", className: "nowrap", render: (r) => r.treasury_account },
                    { key: "currency", header: "العملة", width: "5rem", render: (r) => r.currency },
                    {
                      key: "fc_balance",
                      header: "الرصيد الأجنبي",
                      align: "end",
                      numeric: true,
                      width: "8rem",
                      render: (r) => r.fc_balance,
                    },
                    {
                      key: "book_value",
                      header: "القيمة الدفترية",
                      align: "end",
                      numeric: true,
                      width: "8.5rem",
                      render: (r) => fmtMoney(r.book_value),
                    },
                    {
                      key: "rate",
                      header: "سعر الإقفال",
                      align: "end",
                      width: "7rem",
                      className: "nowrap",
                      render: (r) => r.rate,
                    },
                    {
                      key: "revalued",
                      header: "القيمة المعدّلة",
                      align: "end",
                      numeric: true,
                      width: "8.5rem",
                      render: (r) => fmtMoney(r.revalued),
                    },
                    {
                      key: "difference",
                      header: "الفرق",
                      align: "end",
                      numeric: true,
                      width: "8.5rem",
                      render: (r) => fmtMoney(r.difference),
                    },
                    {
                      key: "unrevalued",
                      header: "غير قابل للتقييم",
                      align: "end",
                      numeric: true,
                      width: "7.5rem",
                      render: (r) =>
                        Number(r.unrevalued_base ?? 0) !== 0 ? fmtMoney(r.unrevalued_base) : "—",
                    },
                  ]}
                  rows={unrealized.rows}
                  // صف الإجمالي كان في الجدول اليدوي بـcolSpan=7 وخلية زيادة،
                  // فالإجماليان كانوا بيقعوا عمودًا لليمين. هنا كل إجمالي تحت
                  // عموده: الفرق تحت «الفرق»، وغير القابل للتقييم تحته.
                  footer={[
                    <strong key="total-label">الإجمالي</strong>,
                    null,
                    null,
                    null,
                    null,
                    null,
                    <strong key="total-diff">{fmtMoney(unrealized.total_difference)}</strong>,
                    <strong key="total-unrevalued">
                      {Number(unrealized.total_unrevalued_base ?? 0) !== 0
                        ? fmtMoney(unrealized.total_unrevalued_base)
                        : "—"}
                    </strong>,
                  ]}
                />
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
                <SearchSelect
                  bare
                  required
                  ariaLabel="حساب الخزينة"
                  value={fxAccount}
                  onChange={setFxAccount}
                  emptyLabel="— اختر —"
                  placeholder="اسم الخزينة أو البنك"
                  options={(accounts.data ?? []).map((a) => ({
                    value: String(a.id),
                    label: a.name,
                  }))}
                />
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
