// API client for ERP-v3 backend (DRF).
// المصادقة الافتراضية: جلسة بكوكي HttpOnly + ترويسة X-CSRFToken، فلا يقرأ
// أي سكربت على الصفحة أي بيان اعتماد دائم. ويبقى مسار الرمز في
// localStorage عاملًا حين يعمل الخادم بمفتاح التراجع WEB_SESSION_AUTH=false
// — والواجهة تتعامل مع الوضعين من رد الدخول (auth_mode) بلا إعادة بناء.
// الافتراضي مسار نسبي "/api" — نفس الأصل (same-origin) في كل الأوضاع:
// تطوير (Vite proxy) + شبكة محلية (Caddy) + سحابة (Caddy + HTTPS).
// إن كان الـ API على أصل آخر، اضبط VITE_API_URL (مثال: http://192.168.1.10:8000/api)
// — والكوكي يُرسل عبر CORS لأن الخادم يضبط CORS_ALLOW_CREDENTIALS مع أصل صريح.
import { humanizeError } from "./errors";

const BASE: string =
  (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";

const TOKEN_KEY = "erp_token";
const CSRF_COOKIE = "csrftoken";
const CSRF_HEADER = "X-CSRFToken";
// تعلن للخادم أن الطلب من صفحة ويب: فيردّ جلسة كوكي ولا يرسل رمزًا إطلاقًا.
const CLIENT_HEADER = "X-ERP-Client";

/** الرمز القديم — يُقرأ فقط حين يعمل الخادم بمفتاح التراجع. */
export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

function readCookie(name: string): string | null {
  if (!document.cookie) return null;
  for (const part of document.cookie.split(";")) {
    const eq = part.indexOf("=");
    if (eq < 0) continue;
    if (part.slice(0, eq).trim() === name) {
      return decodeURIComponent(part.slice(eq + 1).trim());
    }
  }
  return null;
}

/** قيمة كوكي CSRF الحالية (الدوران يحدث عند الدخول والخروج). */
export function getCsrfToken(): string | null {
  return readCookie(CSRF_COOKIE);
}

/** يجلب كوكي CSRF قبل أول طلب غير آمن (الدخول) — الكوكي نفسه ليس سرًا. */
export async function ensureCsrfCookie(): Promise<void> {
  await fetch(`${base()}/auth/csrf/`, { credentials: "include" });
}

// الفرع النشط للجلسة: يُرسل كترويسة X-Branch مع كل طلب، فيصفّي
// الخادم القوائم (فواتير/مخزون/خزينة/مرتبات) به. القيمة "all" تعني
// كل الفروع (للمدير). بلا قيمة: الخادم يستخدم فرع المستخدم.
const BRANCH_KEY = "erp_branch";

export function getActiveBranch(): string | null {
  return localStorage.getItem(BRANCH_KEY);
}

// الصلاحيات تُحسب على الفرع النشط، فمن يخزّنها يحتاج إعادة تحميلها
// عند تبديل الفرع بدل انتظار إعادة تحميل الصفحة.
const branchListeners = new Set<() => void>();

export function subscribeActiveBranch(listener: () => void): () => void {
  branchListeners.add(listener);
  return () => {
    branchListeners.delete(listener);
  };
}

export function setActiveBranch(value: string | null): void {
  if (value) localStorage.setItem(BRANCH_KEY, value);
  else localStorage.removeItem(BRANCH_KEY);
  for (const listener of branchListeners) listener();
}

/** ترويسات الطلب: جلسة الكوكي تلقائية، وCSRF لازم لكل طلب غير آمن. */
function authHeaders(
  extra?: Record<string, string>,
  withToken = true,
  branchOverride?: string | null,
): Record<string, string> {
  const h: Record<string, string> = { [CLIENT_HEADER]: "web", ...extra };
  // الرمز يُرسل فقط إن كان مخزَّنًا فعلًا (وضع التراجع أو متصفح لم يُرحَّل بعد).
  const t = withToken ? getToken() : null;
  if (t) h["Authorization"] = `Token ${t}`;
  const c = getCsrfToken();
  if (c) h[CSRF_HEADER] = c;
  // فرع الطلب: شاشة تختار فرعًا (تقرير المخزون، المخزون) تُرسله في الترويسة،
  // وإلا غلبها الفرع النشط المحفوظ فلم يتغيّر المعروض أبدًا.
  const b = branchOverride === undefined ? getActiveBranch() : branchOverride;
  if (b) h["X-Branch"] = b;
  return h;
}

function headers(
  extra?: Record<string, string>,
  withToken = true,
  branchOverride?: string | null,
): Record<string, string> {
  return {
    "Content-Type": "application/json",
    ...authHeaders(extra, withToken, branchOverride),
  };
}

function base(): string {
  return BASE.replace(/\/$/, "");
}

/**
 * خطأ 409 بكود منظم لا يعالجه الغلاف العام (تأكيد يخص شاشة بعينها،
 * مثل تحصيل شيك وارد قبل استحقاقه). رسالته نص الخادم كما كانت، فلا
 * يتغير سلوك أي شاشة لا تقرأ `code`.
 */
export class ApiConfirmationError extends Error {
  code: string;
  constructor(message: string, code: string) {
    super(message);
    this.name = "ApiConfirmationError";
    this.code = code;
  }
}

export const EARLY_CHEQUE_COLLECTION_CODE =
  "early_cheque_collection_confirmation_required";

type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;
// طلبات متزامنة كثيرة تفشل بـ401 بعد انتهاء الجلسة: الإشعار مرة واحدة
// وإلا تكرر الخروج وإعادة التوجيه مع كل طلب. يُصفَّر عند أول رد ناجح.
let unauthorizedNotified = false;

/** معالج مركزي لانتهاء الجلسة (401): الشل يسجّل هنا فيرجع المستخدم لصفحة
 *  الدخول ويحفظ مكانه، بدل رسالة «انتهت الجلسة» في كل شاشة بلا انتقال. */
export function setUnauthorizedHandler(fn: UnauthorizedHandler | null): void {
  unauthorizedHandler = fn;
  unauthorizedNotified = false;
}

/** خطأ تحقق من الخادم ومعه خريطة الحقول كما وصلت (`errors.name` …)، حتى
 *  تتحقق الشاشة من مسار الحقل نفسه لا من نص رسالة حر. */
export class ApiFieldError extends Error {
  fields: Record<string, unknown>;
  constructor(message: string, fields: Record<string, unknown>) {
    super(message);
    this.name = "ApiFieldError";
    this.fields = fields;
  }
}

/** أسماء الحقول التقنية في ردود التحقق كما يراها المستخدم عربيًا. */
export const FIELD_LABELS: Record<string, string> = {
  unit_price: "سعر الوحدة",
  unit_cost: "تكلفة الوحدة",
  quantity: "الكمية",
  price: "السعر",
  tax_rate: "نسبة الضريبة",
  discount_amount: "الخصم",
  discount_total: "إجمالي الخصم",
  company: "الشركة",
  branch: "الفرع",
  customer: "العميل",
  supplier: "المورّد",
  product: "المنتج",
  treasury_account: "حساب الخزينة",
  payment_date: "تاريخ الدفعة",
  invoice_date: "تاريخ الفاتورة",
  order_date: "تاريخ الأمر",
  quotation_date: "تاريخ العرض",
  return_date: "تاريخ المرتجع",
  due_date: "تاريخ الاستحقاق",
  amount: "المبلغ",
  notes: "الملاحظات",
  status: "الحالة",
  currency: "العملة",
  warehouse: "المخزن",
  batch: "التشغيلة",
  serial_numbers: "أرقام السيريال",
  payment_method: "طريقة الدفع",
  date_from: "من تاريخ",
  date_to: "إلى تاريخ",
  name: "الاسم",
  code: "الكود",
  username: "اسم المستخدم",
  password: "كلمة المرور",
  email: "البريد الإلكتروني",
  role: "الدور",
  expense_account: "حساب المصروف",
  revenue_account: "حساب الإيراد",
  account: "الحساب",
  journal: "القيد",
  fiscal_year: "السنة المالية",
};

function fieldLabel(key: string): string {
  return FIELD_LABELS[key] ?? key;
}

/** تفاصيل DRF القياسية تصل إنجليزية خامًا في البانر («Not found.»).
 *  تُعرَّب المعروفة وحدها، وأي نص عربي من الخادم يبقى كما هو (بند ٧/٢). */
const DRF_DETAIL_AR: Record<string, string> = {
  "Not found.": "العنصر غير موجود.",
  "Authentication credentials were not provided.": "سجّل الدخول أولًا.",
  "Invalid username/password.": "اسم المستخدم أو كلمة المرور غير صحيحة.",
  "Invalid token.": "الاعتماد غير صالح — سجّل الدخول من جديد.",
  "You do not have permission to perform this action.": "ليس لديك صلاحية لتنفيذ هذا الإجراء.",
  "Request was throttled.": "طلبات كثيرة في وقت قصير — انتظر قليلًا ثم أعد المحاولة.",
  "This field is required.": "هذا الحقل مطلوب.",
  "Given token not valid for any token type": "الاعتماد غير صالح — سجّل الدخول من جديد.",
};

export function localizeDetail(detail: string): string {
  const text = detail.trim().replace(/^detail:\s*/i, "");
  const known = DRF_DETAIL_AR[text];
  if (known) return known;
  const method = /^Method "([A-Z]+)" not allowed\.$/.exec(text);
  if (method) return `هذا الإجراء (${method[1]}) غير مسموح على هذا العنوان.`;
  if (/^Unsupported media type/i.test(text)) return "نوع البيانات المرسل غير مدعوم.";
  if (/^Invalid page/i.test(text)) return "رقم الصفحة المطلوب غير صالح.";
  if (/^JSON parse error/i.test(text)) return "تعذّر قراءة بيانات الطلب.";
  // بقية الأشكال التقنية المعروفة من التعريب المركزي (دفعة ٤)؛ أي نص
  // آخر — عربي من الخادم أو غير معروف — يمر كما هو.
  const human = humanizeError(text);
  return human !== text ? human : text;
}

async function handle<T>(res: Response): Promise<T> {
  if (res.status === 204) return undefined as T;
  // جلسة منتهية: إشعار واحد مركزي بدل رسالة خطأ في كل شاشة على حدة، ومرة
  // واحدة فقط حتى لو فشلت عشرة طلبات متزامنة بنفس 401.
  if (res.status === 401) {
    if (!unauthorizedNotified) {
      unauthorizedNotified = true;
      unauthorizedHandler?.();
    }
  } else if (res.ok) {
    unauthorizedNotified = false;
  }
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const d = data as { detail?: string; code?: string; read_only?: boolean } | null;
    let msg = `خطأ ${res.status}`;
    if (d && typeof d.detail === "string") msg = localizeDetail(d.detail);
    if (res.status === 409 && d && typeof d.code === "string") {
      throw new ApiConfirmationError(msg, d.code);
    }
    else if (d && typeof d === "object") {
      const parts: string[] = [];
      for (const [k, v] of Object.entries(d)) {
        // حقول الآلة لا تُعرض: «code: xxx» كان يظهر خامًا، وردّ حجب الترخيص
        // يضيف reason/read_only فتظهر «reason: تعذّر تنفيذ العملية» مرتين تحت
        // الرسالة العربية الصحيحة. الشرطان مقصودان: code نصّ كود آلي يُتخطى،
        // ومصفوفة تعني خطأ تحقق («هذا الحقل مطلوب.») فتُعرض؛ وreason حقله
        // إلزامي في سيريالايزرات فعلية فلا يُتخطى إلا في ردّ الترخيص.
        if (k === "code" && typeof v === "string") continue;
        if (d.read_only === true && (k === "reason" || k === "read_only")) continue;
        const text = Array.isArray(v)
          ? v.map((item) => localizeDetail(flattenErrorValue(item))).join("، ")
          : localizeDetail(flattenErrorValue(v));
        // أخطاء النموذج العامة (non_field_errors) تُعرض كنص مباشر —
        // اسم الحقل لا يعني شيئًا للمستخدم.
        parts.push(
          k === "non_field_errors" || k === "detail"
            ? localizeDetail(text)
            : `${fieldLabel(k)}: ${localizeDetail(text)}`,
        );
      }
      if (parts.length) msg = parts.join(" | ");
      throw new ApiFieldError(msg, d as Record<string, unknown>);
    }
    throw new Error(msg);
  }
  return data as T;
}

/** قيمة خطأ متداخلة (مصفوفة داخل كائن) كنص — كانت تظهر [object Object]. */
function flattenErrorValue(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(flattenErrorValue).join(", ");
  if (typeof value === "object") {
    const nested = Object.values(value as Record<string, unknown>)
      .map(flattenErrorValue)
      .filter(Boolean);
    if (nested.length) return nested.join(", ");
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

interface Paginated<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

function isPaginated(data: unknown): data is Paginated<unknown> {
  if (!data || typeof data !== "object" || Array.isArray(data)) return false;
  const d = data as Record<string, unknown>;
  return (
    Array.isArray(d.results) &&
    typeof d.count === "number" &&
    "next" in d &&
    "previous" in d &&
    Object.keys(d).length === 4
  );
}

/**
 * كاش قراءات مشتركة بين الشاشات.
 *
 * كل شاشة كانت تطلب نفس البيانات المرجعية من جديد: الشريط العلوي يطلب
 * الشركات والفروع، وصفحة الفواتير تطلب الفروع والمنتجات والمخزون
 * والعملات وشروط الدفع وقوائم الأسعار والتشغيلات، وكل تنقّل يعيدها
 * من الصفر — فيصل المسار الواحد ٢–٣ مرات للطلب نفسه، وتظهر الهياكل
 * (skeleton) في كل مرة.
 *
 * الحل هنا مركزي: نفس المسار (بنفس الفرع النشط) يُقرأ من الكاش لمدة
 * قصيرة، والطلب المتكرر أثناء التنفيذ يُشارك الوعد نفسه (in-flight)
 * بدل إرسال طلب ثانٍ. أي عملية كتابة (POST/PUT/PATCH/DELETE) تُفرّغ
 * الكاش كله، فلا تظهر بيانات قديمة بعد الحفظ.
 */
export const DEFAULT_GET_CACHE_TTL_MS = 20_000;
let getCacheTtlMs = DEFAULT_GET_CACHE_TTL_MS;

/** يضبط مدة صلاحية كاش القراءات (الثواني الفعلية تخص الاختبارات). */
export function setGetCacheTtl(ms: number): void {
  getCacheTtlMs = ms;
}

interface GetCacheEntry {
  at: number;
  data: unknown;
}

const getCache = new Map<string, GetCacheEntry>();
const getInflight = new Map<string, Promise<unknown>>();

/** مفتاح الكاش: المسار + الفرع النشط + وضع الاعتماد (لا يختلطان). */
function getCacheKey(path: string, withToken: boolean): string {
  return `${getActiveBranch() ?? "-"}|${withToken ? "t" : "a"}|${path}`;
}

/**
 * يفرّغ كاش القراءات. بلا وسيط: كله (بعد أي كتابة). بوسيط: كل مفتاح
 * يحتوي هذا النص (مثلًا "core/branches" بعد تعديل فرع).
 */
export function clearApiCache(prefix?: string): void {
  if (!prefix) {
    getCache.clear();
    getInflight.clear();
    return;
  }
  for (const key of Array.from(getCache.keys())) {
    if (key.includes(prefix)) getCache.delete(key);
  }
}

/**
 * قيمة موجودة في الكاش الآن بلا إرسال طلب — لعرض ما نعرفه فورًا بدل
 * وميض تحميل. undefined = لا شيء صالح في الكاش.
 */
export function peekApiCache<T>(path: string): T | undefined {
  const hit = getCache.get(getCacheKey(path, true));
  if (!hit) return undefined;
  if (Date.now() - hit.at >= getCacheTtlMs) return undefined;
  return hit.data as T;
}

export async function apiGet<T>(
  path: string,
  opts?: { auth?: boolean; cache?: boolean; branch?: string | null },
): Promise<T> {
  const withToken = opts?.auth !== false;
  // حساب سعر لحظي (شرائح الكمية، قوائم الأسعار) لا يُخزَّن: نتيجة المسار
  // نفسه تتغير بتغيّر القائمة، وسطران بنفس المنتج بكميتين مختلفتين
  // يمرّان بنفس المفتاح فيأخذ الثاني سعر الأول.
  const cacheable = opts?.cache !== false;
  // الفرع جزء من مفتاح الكاش: نفس التقرير لفرعين لا يتبادل النتيجة.
  const key =
    getCacheKey(path, withToken) +
    (opts?.branch === undefined ? "" : `|branch:${opts.branch ?? ""}`);
  const cached = cacheable ? getCache.get(key) : undefined;
  // مدّة 0 تعني «بلا كاش» (تستخدمها الاختبارات).
  if (cached && Date.now() - cached.at < getCacheTtlMs) return cached.data as T;
  // طلب جارٍ لنفس المسار: يُعاد وعده بدل إرسال طلب ثانٍ.
  const inflight = cacheable ? getInflight.get(key) : undefined;
  if (inflight) return inflight as Promise<T>;

  const job = (async (): Promise<T> => {
    const res = await fetch(`${base()}${path}`, {
      headers: headers(undefined, withToken, opts?.branch),
      credentials: "include",
    });
    const data = await handle<unknown>(res);
    if (!isPaginated(data)) {
      if (cacheable) getCache.set(key, { at: Date.now(), data });
      return data as T;
    }
    // غلاف تصفح الخادم (100/صفحة): نفكّه لقائمة كما تتوقع الشاشات،
    // ونتابع next حتى لا تضيع صفوف بعد أول صفحة.
    const rows = [...data.results];
    let next = data.next;
    for (let guard = 0; next && guard < 1000; guard += 1) {
      const pageRes = await fetch(next, {
        headers: headers(undefined, withToken, opts?.branch),
        credentials: "include",
      });
      const page = await handle<unknown>(pageRes);
      if (!isPaginated(page)) break;
      rows.push(...page.results);
      next = page.next;
    }
    if (cacheable) getCache.set(key, { at: Date.now(), data: rows });
    return rows as T;
  })();
  if (cacheable) getInflight.set(key, job);
  try {
    return await job;
  } finally {
    if (cacheable) getInflight.delete(key);
  }
}

/**
 * تحذير رصيد خزينة سالب: الخادم يرد 409 بكود منظم قبل ترحيل أي شيء.
 * نعرض التأكيد على المستخدم، وإن وافق نعيد الطلب نفسه مرة واحدة مع
 * ترويسة التأكيد الصريح؛ وإن ألغى يبقى كل شيء غير مرحّل ويظهر
 * التحذير كرسالة خطأ. يعمل لكل الشاشات لأن كل الطلبات المعدِّلة
 * تمر من هنا.
 */
export const NEGATIVE_TREASURY_CODE =
  "negative_treasury_confirmation_required";
export const BUDGET_OVERRUN_CODE = "budget_overrun_confirmation_required";
export const NEGATIVE_PROFIT_CODE = "negative_profit_confirmation_required";

// كود الخصم الجزئي في تسوية صاحب العربية: المستحق المتاح لا يكفي كل
// الخصومات، فيُعرض النقص في نافذة تأكيد ويُعاد الطلب بالترويسة نفسها.
export const PARTIAL_DEDUCTION_CODE = "partial_deduction_confirmation_required";

const CONFIRM_HEADERS: Record<string, string> = {
  [NEGATIVE_TREASURY_CODE]: "X-Confirm-Negative-Treasury",
  [BUDGET_OVERRUN_CODE]: "X-Confirm-Budget-Overrun",
  [NEGATIVE_PROFIT_CODE]: "X-Confirm-Negative-Profit",
  [PARTIAL_DEDUCTION_CODE]: "X-Confirm-Partial-Deductions",
};

async function withNegativeTreasuryConfirm<T>(
  doFetch: (extra: Record<string, string>) => Promise<Response>,
): Promise<T> {
  // قد يجتمع تحذيران (خزينة سالبة + تجاوز موازنة): تأكيد لكلٍّ على
  // حدة وإعادة الطلب بالترويستين معًا.
  const confirmed: Record<string, string> = {};
  for (let attempt = 0; attempt < 3; attempt++) {
    const res = await doFetch(confirmed);
    if (res.status !== 409) return handle<T>(res);
    const data = (await res
      .clone()
      .json()
      .catch(() => null)) as { code?: string; detail?: string } | null;
    const header = data?.code ? CONFIRM_HEADERS[data.code] : undefined;
    if (!header || confirmed[header]) return handle<T>(res);
    const message =
      data?.detail ??
      "تحذير: هذا الترحيل يحتاج تأكيدًا صريحًا. هل أنت متأكد؟";
    if (!window.confirm(message)) throw new Error(message);
    confirmed[header] = "true";
  }
  return handle<T>(await doFetch(confirmed));
}

// طلب كتابة متماثل جارٍ بالفعل: الضغطة الثانية (أو الضغط المزدوج) تُعاد
// على وعد الطلب الأول بدل إنشاء مستند ثانٍ. الضغط المزدوج كان يُنشئ
// فاتورتين أو قيدين لأن كل شاشة تعتمد على حالة إرسال محلية وحدها.
const inflightWrites = new Map<string, { job: Promise<unknown>; at: number }>();

/**
 * نافذة الدمج: الضغط المزدوج يقع في مللي ثوانٍ، أما إرسالان مقصودان
 * (مستندان متطابقان فعلًا) بينهما ثوانٍ. النافذة القصيرة تمسك الأول
 * وتترك الثاني يمر — لأن إلغاء مستند مالي حقيقي بصمت أسوأ من ضغطة مكررة.
 */
export const WRITE_DEDUPE_WINDOW_MS = 300;

function onceWrite<T>(key: string, run: () => Promise<T>): Promise<T> {
  const now = Date.now();
  const existing = inflightWrites.get(key);
  if (existing && now - existing.at <= WRITE_DEDUPE_WINDOW_MS) {
    return existing.job as Promise<T>;
  }
  const job = run();
  inflightWrites.set(key, { job, at: now });
  const clear = () => {
    const current = inflightWrites.get(key);
    if (current?.job === job) inflightWrites.delete(key);
  };
  job.then(clear, clear);
  return job;
}

export async function apiPost<T>(path: string, body: unknown): Promise<T> {
  // كتابة = بيانات القراءات صارت قديمة: نُفرّغ الكاش قبل الطلب.
  clearApiCache();
  return onceWrite(`POST ${path} ${JSON.stringify(body ?? null)}`, () =>
    withNegativeTreasuryConfirm<T>((extra) =>
      fetch(`${base()}${path}`, {
        method: "POST",
        headers: headers(extra),
        credentials: "include",
        body: JSON.stringify(body),
      }),
    ),
  );
}

export async function apiPostNoBody<T>(path: string): Promise<T> {
  clearApiCache();
  return onceWrite(`POST ${path}`, () =>
    withNegativeTreasuryConfirm<T>((extra) =>
      fetch(`${base()}${path}`, {
        method: "POST",
        headers: headers(extra),
        credentials: "include",
      }),
    ),
  );
}

export async function apiPut<T>(path: string, body: unknown): Promise<T> {
  clearApiCache();
  return withNegativeTreasuryConfirm<T>((extra) =>
    fetch(`${base()}${path}`, {
      method: "PUT",
      headers: headers(extra),
      credentials: "include",
      body: JSON.stringify(body),
    }),
  );
}

export async function apiPatch<T>(path: string, body: unknown): Promise<T> {
  clearApiCache();
  return withNegativeTreasuryConfirm<T>((extra) =>
    fetch(`${base()}${path}`, {
      method: "PATCH",
      headers: headers(extra),
      credentials: "include",
      body: JSON.stringify(body),
    }),
  );
}

export async function apiDelete<T>(path: string, body?: unknown): Promise<T> {
  clearApiCache();
  return withNegativeTreasuryConfirm<T>((extra) =>
    fetch(`${base()}${path}`, {
      method: "DELETE",
      headers: headers(extra),
      credentials: "include",
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    }),
  );
}

/** رفع ملف (FormData) — بلا Content-Type ليتولى المتصفح الحد الفاصل. */
export async function apiUploadForm<T>(path: string, form: FormData): Promise<T> {
  clearApiCache();
  return withNegativeTreasuryConfirm<T>((extra) => {
    return fetch(`${base()}${path}`, {
      method: "POST",
      headers: authHeaders(extra),
      credentials: "include",
      body: form,
    });
  });
}

export interface ApiPage<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

/**
 * صفحة واحدة من قائمة مرقّمة خادميًا كما هي — بلا فكّ الغلاف ولا تتبّع
 * next. apiGet يفك الترقيم ويجلب كل الصفحات، وهو ما لا تريده شاشة
 * سجل طويل (سجل تشغيل النسخ): صفحة واحدة بعددها الكلي تكفي (بند ٤٠).
 */
export async function apiGetPage<T>(path: string): Promise<ApiPage<T>> {
  const res = await fetch(`${base()}${path}`, {
    headers: headers(),
    credentials: "include",
  });
  return handle<ApiPage<T>>(res);
}

export type TransferProgress = { loaded: number; total: number | null };

/**
 * رفع FormData مع تقدم فعلي (بند ٣٨): fetch لا يبلّغ تقدم الرفع، ورفع
 * نسخة ٢ غيغابايت كان يقف صامتًا حتى ينتهي أو يفشل. XMLHttpRequest
 * يبلّغ loaded/total أثناء الإرسال.
 */
export async function apiUploadFormProgress<T>(
  path: string,
  form: FormData,
  onProgress?: (progress: TransferProgress) => void,
): Promise<T> {
  clearApiCache();
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${base()}${path}`);
    xhr.withCredentials = true;
    for (const [name, value] of Object.entries(authHeaders())) {
      xhr.setRequestHeader(name, value);
    }
    xhr.upload.onprogress = (event) => {
      onProgress?.({ loaded: event.loaded, total: event.lengthComputable ? event.total : null });
    };
    xhr.onerror = () => reject(new Error("تعذّر الاتصال بالخادم أثناء الرفع."));
    xhr.onload = () => {
      let data: unknown = null;
      try {
        data = JSON.parse(xhr.responseText) as unknown;
      } catch {
        data = null;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data as T);
        return;
      }
      const detail = (data as { detail?: string } | null)?.detail;
      reject(new Error(detail ? localizeDetail(detail) : `خطأ ${xhr.status}`));
    };
    xhr.send(form);
  });
}

/** عنوان كامل لمسار API — لفتح صفحة طباعة في تبويب جديد أو داخل iframe. */
export function apiUrl(path: string): string {
  return `${base()}${path}`;
}

/** يفتح صفحة HTML من الخادم (طباعة/معاينة) في تبويب جديد بترويسات المصادقة.

فتحها كرابط مباشر (a href / window.open) لا يحمل ترويسة Authorization
فيرد الخادم 401، ولو كانت الجلسة قائمة في التبويب الحالي.
*/
export async function apiBlobUrl(path: string): Promise<string> {
  const res = await fetch(`${base()}${path}`, {
    headers: authHeaders(),
    credentials: "include",
  });
  if (!res.ok) {
    let msg = `خطأ ${res.status}`;
    try {
      const d = (await res.json()) as { detail?: string };
      if (d && typeof d.detail === "string") msg = localizeDetail(d.detail);
    } catch {
      /* تجاهل — الرسالة الافتراضية كافية */
    }
    throw new Error(msg);
  }
  const html = await res.text();
  return URL.createObjectURL(new Blob([html], { type: "text/html; charset=utf-8" }));
}

/** رابط كائن لصورة من الـAPI بترويسات المصادقة (صورة الصنف).
 *  <img src> مباشرة لا يحمل التوكن فيرد الخادم 401 في وضع التوكن. */
export async function apiImageObjectUrl(path: string): Promise<string> {
  const res = await fetch(`${base()}${path}`, {
    headers: authHeaders(),
    credentials: "include",
  });
  if (!res.ok) throw new Error(`خطأ ${res.status}`);
  return URL.createObjectURL(await res.blob());
}

/** يفتح صفحة HTML بترويسات المصادقة في تبويب جديد (طباعة/معاينة). */
export async function apiOpenHtml(path: string): Promise<void> {
  const url = await apiBlobUrl(path);
  window.open(url, "_blank", "noopener");
}

/** تنزيل ملف — يحفظه المتصفح بالاسم المعطى. */
/**
 * حفظ رد تنزيل بتدفق مع تقدم (بند ٣٨): res.blob() كان يحمل الملف كله
 * (نسخة قد تتجاوز غيغابايت) في ذاكرة التبويب بلا أي مؤشر. هنا تُقرأ
 * القطع تباعًا: إن دعم المتصفح showSaveFilePicker تُكتب على القرص
 * مباشرة، وإلا تُجمّع قطعًا مع إبلاغ التقدم في الحالتين.
 */
async function saveDownloadResponse(
  res: Response,
  filename: string,
  onProgress?: (progress: TransferProgress) => void,
): Promise<number> {
  const totalHeader = Number(res.headers.get("Content-Length") ?? "0") || null;
  if (!res.body) {
    const blob = await res.blob();
    triggerBlobDownload(blob, filename);
    onProgress?.({ loaded: blob.size, total: blob.size });
    return blob.size;
  }
  type SavePicker = (options: {
    suggestedName: string;
  }) => Promise<{
    createWritable: () => Promise<{
      write: (chunk: Uint8Array) => Promise<void>;
      close: () => Promise<void>;
      abort: () => Promise<void>;
    }>;
  }>;
  const picker = (window as unknown as { showSaveFilePicker?: SavePicker }).showSaveFilePicker;
  const reader = res.body.getReader();
  let loaded = 0;
  if (picker) {
    let writable: Awaited<ReturnType<Awaited<ReturnType<SavePicker>>["createWritable"]>> | null = null;
    try {
      const handle = await picker({ suggestedName: filename });
      writable = await handle.createWritable();
    } catch (err) {
      // إلغاء المستخدم لاختيار الملف ليس خطأ تنزيل: يُمرَّر كما هو.
      if (err instanceof DOMException && err.name === "AbortError") throw err;
      // المنتقي يحتاج تفعيل مستخدم حديثًا: تنزيل بعد await (إنشاء نسخة
      // ثم تنزيلها) قد يُرفض — نرجع لتجميع القطع بدل موت التنزيل.
      writable = null;
    }
    if (writable) {
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          if (value) {
            await writable.write(value);
            loaded += value.byteLength;
            onProgress?.({ loaded, total: totalHeader });
          }
        }
        await writable.close();
        return loaded;
      } catch (err) {
        await writable.abort().catch(() => undefined);
        throw err;
      }
    }
  }
  const chunks: Uint8Array[] = [];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (value) {
      chunks.push(value);
      loaded += value.byteLength;
      onProgress?.({ loaded, total: totalHeader });
    }
  }
  triggerBlobDownload(
    new Blob(chunks as BlobPart[], { type: res.headers.get("Content-Type") ?? "application/octet-stream" }),
    filename,
  );
  return loaded;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

async function assertDownloadOk(res: Response): Promise<void> {
  if (res.ok) return;
  let msg = `خطأ ${res.status}`;
  try {
    const d = (await res.json()) as { detail?: string };
    if (d && typeof d.detail === "string") msg = localizeDetail(d.detail);
  } catch {
    /* تجاهل — الرسالة الافتراضية كافية */
  }
  throw new Error(msg);
}

/** تنزيل رابط مطلق يرجعه الخادم (مثل receipt_download_url) بترويسات الجلسة.
 *  الرابط المطلق لا يصلح مع apiDownload لأنها تسبقه بـ base(). */
export async function apiDownloadFrom(
  url: string,
  filename: string,
  opts?: { onProgress?: (progress: TransferProgress) => void },
): Promise<void> {
  const res = await fetch(url, {
    headers: authHeaders(),
    credentials: "include",
  });
  await assertDownloadOk(res);
  await saveDownloadResponse(res, filename, opts?.onProgress);
}

export async function apiDownload(
  path: string,
  filename: string,
  opts?: { branch?: string | null; onProgress?: (progress: TransferProgress) => void },
): Promise<void> {
  const res = await fetch(`${base()}${path}`, {
    headers: authHeaders(undefined, true, opts?.branch),
    credentials: "include",
  });
  await assertDownloadOk(res);
  await saveDownloadResponse(res, filename, opts?.onProgress);
}

/** رفع نموذج (multipart) ثم حفظ رد الملف نفسه — لملف أخطاء الاستيراد
 *  الذي يُبنى من الملف المرفوع، فلا يمكن طلبه بـGET. */
export async function apiUploadFormDownload(
  path: string,
  form: FormData,
  filename: string,
): Promise<void> {
  const res = await fetch(`${base()}${path}`, {
    method: "POST",
    headers: authHeaders(),
    credentials: "include",
    body: form,
  });
  await assertDownloadOk(res);
  await saveDownloadResponse(res, filename);
}

/** تنزيل ملف باسم يحدده الخادم (من ترويسة X-Backup-Filename) —
 *  يُستخدم للنسخة الاحتياطية التي يُنشئ الخادم اسمها. */
export async function apiDownloadServerNamed(
  path: string,
  opts?: { onProgress?: (progress: TransferProgress) => void },
): Promise<{ filename: string; size: number }> {
  const res = await fetch(`${base()}${path}`, {
    headers: authHeaders(),
    credentials: "include",
  });
  await assertDownloadOk(res);
  const filename =
    res.headers.get("X-Backup-Filename") ?? "erp-v3-backup.dump";
  const declared = Number(res.headers.get("X-Backup-Size") ?? "0") || 0;
  const size = await saveDownloadResponse(res, filename, opts?.onProgress);
  return { filename, size: declared || size };
}

/** رد مسارات الاعتماد: الوضع يحدد هل الواجهة تخزّن رمزًا أم تعتمد على الكوكي. */
export interface AuthResponse {
  user: User;
  /** موجود فقط في وضع الرمز (WEB_SESSION_AUTH=false أو عميل غير متصفح). */
  token?: string;
  auth_mode?: "session" | "token";
}

/** يبدّل رمزًا قائمًا (من متصفح لم يُرحَّل بعد) بجلسة كوكي HttpOnly. */
export async function apiExchangeSession(): Promise<AuthResponse> {
  return apiPost<AuthResponse>("/auth/session/", {});
}

// ---------- Types ----------
export interface User {
  id: number;
  username: string;
  first_name?: string;
  email?: string;
  email_verified?: boolean;
  pending_email?: string;
  role?: string;
  is_superuser?: boolean;
  /** حساب مالك الشركة (الحساب الذي أُنشئت به) — تفعيل الوحدات مقصور عليه. */
  is_owner?: boolean;
  theme?: "light" | "dark" | "emerald" | "emerald-dark" | "ocean";
  branch?: number | null;
  company?: number | { id: number; name?: string } | null;
  must_change_password?: boolean;
  mfa_enrolled?: boolean;
  mfa_enrollment_required?: boolean;
}

export interface Company {
  id: number;
  name: string;
  tax_number?: string;
  phone?: string;
  email?: string;
  address?: string;
  currency_code?: string;
  country?: string;
  /** شهر بداية السنة المالية (١..١٢) — يُستخدم عند إنشاء الشركة فقط. */
  fiscal_year_start_month?: number;
  prevent_self_approval?: boolean;
  sales_invoice_approval_required?: boolean;
  // بند ٨٧: إلزام مركز التكلفة على مستندات المصروف (إعداد شركة، مطفّي افتراضيًا).
  require_cost_center_on_expense?: boolean;
  // بند ٣٢: ترحيل الشيكات الصادرة المؤجلة عند الإصدار (مطفّي افتراضيًا).
  post_dated_cheques_enabled?: boolean;
  /** شعار الشركة (رابط الملف) — يُطبع في ترويسة كل مستند وتقرير. */
  logo?: string;
  /** طريقة تقييم المخزون الافتراضية للأصناف بلا طريقة خاصة (FIFO/AVG/STD). */
  default_cost_method?: string;
}

export interface Activity {
  code: string;
  name_ar: string;
  name_en: string;
}

/** رد إنشاء شركة كاملة (إعداد كامل) من شاشة «إضافة شركة جديدة». */
export interface CompanySetupResult {
  company: Company;
  branch: { id: number; name: string; is_main: boolean } | null;
  manager: { id: number; username: string; created: boolean };
  fiscal_year: { id: number; name: string; periods: number } | null;
  accounts: number;
  modules: string[];
  warnings: string[];
}

/** مستخدم بلا شركة يصلح ربطه مديرًا لشركة جديدة. */
export interface EligibleManager {
  id: number;
  username: string;
  first_name?: string;
  last_name?: string;
  email?: string;
}

export interface ModuleInfo {
  code: string;
  name_ar: string;
  name_en: string;
  activity?: string;
  is_core: boolean;
  is_active: boolean;
  description_ar?: string;
  version?: string;
}

export interface MenuItem {
  key: string;
  label_ar: string;
  /** وصف سطر واحد تحت الاسم — اختياري، لتفريق الشاشات المتشابهة الأسماء. */
  description_ar?: string;
  path: string;
  module?: string;
  /** موديولات بديلة تُقبل لفتح الشاشة (بديل لا استبدال) — مستندات مشتركة. */
  modules_any?: string[];
}

export interface Branch {
  id: number;
  name: string;
  company?: number;
  address?: string;
  phone?: string;
  is_main?: boolean;
}

export interface FiscalYear {
  id: number;
  name: string;
  start_date: string;
  end_date: string;
  is_closed: boolean;
  closing_entry?: number | null;
  closing_entry_number?: string | null;
}

export interface AccountingPeriod {
  id: number;
  fiscal_year: number;
  name: string;
  start_date: string;
  end_date: string;
  is_closed: boolean;
}

export interface ClosingBlockerItem {
  label: string;
  date: string;
  detail: string;
}

export interface ClosingBlocker {
  kind: string;
  title: string;
  // مسار شاشة المانع وحلّه المكتوب — كانا يصلان من API ولا تعرضهما الشاشة.
  path?: string;
  hint?: string;
  count: number;
  items: ClosingBlockerItem[];
}

export interface ClosingRow {
  code: string;
  name: string;
  kind: string;
  balance: string;
}

export interface ClosingPreview {
  fiscal_year: number;
  fiscal_year_name?: string;
  can_close: boolean;
  blockers: ClosingBlocker[];
  /** تنبيهات غير مانعة (شيكات مفتوحة/مرتدة/مودعة) — تُعرض ولا تمنع الإقفال. */
  notices?: (ClosingBlocker & { hint?: string; path?: string })[];
  rows: ClosingRow[];
  net_profit: string;
  total_debit?: string;
  total_credit?: string;
  has_activity?: boolean;
  closing_entry: number | null;
}

export interface Currency {
  id: number;
  code: string;
  name?: string;
  name_ar?: string;
  name_en?: string;
  symbol?: string;
}

export interface Account {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  name_en?: string;
  kind?: string;
  parent?: number | null;
  is_active?: boolean;
  statement_class?: string | null;
  statement_class_estimated?: boolean;
  control_role?: string;
}

export interface JournalLine {
  account?: number;
  /** كود الحساب واسمه — يُعرضان معًا في تفاصيل القيد. */
  account_code?: string;
  account_name?: string;
  debit: number | string;
  credit: number | string;
  debit_fc?: number | string;
  credit_fc?: number | string;
  description?: string;
  cost_center?: number | null;
  cost_center_code?: string | null;
  cost_center_name?: string | null;
  /** طرف السطر (عميل/مورّد): وصف السطر لا حسابه — لا يغيّر مبلغًا. */
  customer?: number | null;
  supplier?: number | null;
  partner_kind?: "customer" | "supplier" | "";
  partner_id?: number | null;
  partner_name?: string | null;
}

export interface Journal {
  id: number;
  number?: string;
  entry_date: string;
  status?: string;
  description?: string;
  source_type?: string;
  source_id?: string;
  /** عمود «المصدر»: تسمية عربية + نوع المستند الأصلي ورقمه (رابط لفتحه). */
  source_label?: string;
  source_document_type?: string;
  source_number?: string;
  /** طرف القيد (عميل/مورّد) من مستنده الأصلي — null إن لم يكن له طرف. */
  partner_name?: string | null;
  /** عملة القيد (فارغة = عملة الشركة) + سعر الصرف. */
  currency?: number | null;
  currency_code?: string | null;
  exchange_rate?: string | number;
  /** إجمالي الطرفين كما يحسبه الخادم (الشاشة تتحقق منه من السطور). */
  total_debit?: number | string;
  total_credit?: number | string;
  /** القيد الذي هذا عكسه، إن كان قيد عكس. */
  reversal_of?: number | null;
  created_by?: number | null;
  created_at?: string;
  lines: JournalLine[];
}

export interface CostCenter {
  id: number;
  company?: number;
  code: string;
  name: string;
  is_active: boolean;
  created_at?: string;
}

export interface TrialBalanceRow {
  account: string;
  code?: string;
  kind?: string;
  /** رصيد أول المدة موقَّعًا: موجب مدين وسالب دائن. */
  opening_balance?: number | string;
  opening_debit?: number | string;
  opening_credit?: number | string;
  /** حركة الفترة (الاسمان القديم والجديد بالقيمة نفسها). */
  debit: number | string;
  credit: number | string;
  movement_debit?: number | string;
  movement_credit?: number | string;
  /** رصيد آخر المدة موقَّعًا: موجب مدين وسالب دائن. */
  balance: number | string;
  closing_balance?: number | string;
  closing_debit?: number | string;
  closing_credit?: number | string;
}

export interface TrialBalanceSectionTotals {
  debit: number | string;
  credit: number | string;
}

export interface TrialBalance {
  rows: TrialBalanceRow[];
  totals: TrialBalanceSectionTotals & {
    opening_debit?: number | string;
    opening_credit?: number | string;
    movement_debit?: number | string;
    movement_credit?: number | string;
    closing_debit?: number | string;
    closing_credit?: number | string;
    opening?: TrialBalanceSectionTotals;
    movement?: TrialBalanceSectionTotals;
    closing?: TrialBalanceSectionTotals;
  };
}

export interface TreasuryAccount {
  id: number;
  name: string;
  kind: string;
  current_balance: number;
  is_active?: boolean;
  /** حساب الدليل المرتبط (لتصفية الحسابات المتاحة عند الإنشاء). */
  account?: number;
  /** كود واسم حساب الدليل — البنك وحسابه شيء واحد، فيظهران معًا. */
  account_code?: string;
  account_name?: string;
  /** فرع الخزينة (فارغ = خزينة عامة للشركة) — لتصفية قوائم التحصيل. */
  branch?: number | null;
  branch_name?: string | null;
  /** عملة الحساب (فارغة = عملة الشركة) — للعرض ولإعادة التقييم. */
  currency?: number | null;
}

/**
 * صف مطابقة الخزينة مع الدليل (GET /treasury/accounts/reconciliation/):
 * رصيد تشغيلي مجمّع لكل حساب دليل + رصيد الدليل + الفرق بينهما.
 * الفرق يأتي محسوبًا من الخادم (treasury_reconciliation) ولا تحسبه الواجهة.
 */
export interface TreasuryReconRow {
  treasury_account: number;
  treasury_accounts: number[];
  name: string;
  branch_id: number | null;
  gl_account_code: string;
  opening_balance: string;
  current_balance: string;
  gl_balance: string;
  difference: string;
  reconciled: boolean;
}

export interface ReconciliationBookItem {
  entry_id: number;
  number: string;
  entry_date: string;
  description: string;
  debit: string;
  credit: string;
  amount: string;
  matched: boolean;
  carried: boolean;
  carried_from?: string | null;
}

/** فاتورة سُدِّدت بالمستند المطابَق ببند الكشف (إيصال أو دفعة). */
export interface StatementLineInvoice {
  source: "receipt" | "payment";
  document_id: number;
  document_number: string;
  amount: string;
  invoice_id: number;
  invoice_number: string;
  invoice_status: string;
  invoice_side: "sales" | "purchase";
}

export interface ReconciliationStatementLine {
  id: number;
  line_date: string;
  description: string;
  amount: string;
  matched_entry?: number | null;
  matched_entry_number?: string | null;
  /** فواتير البند — فاضية لقيد يدوي بلا مستند سداد. */
  invoices?: StatementLineInvoice[];
}

export interface ReconciliationBlockerItem {
  label: string;
  date: string;
  detail: string;
}

export interface ReconciliationBlocker {
  kind: string;
  title: string;
  path: string;
  count: number;
  items: ReconciliationBlockerItem[];
}

export interface ReconciliationSummary {
  /** عملة الحساب إن كان أجنبيًا — كل أرقام المطابقة حينها بعملة الحساب. */
  currency_code?: string | null;
  book_balance: string;
  statement_balance: string;
  statement_lines_total: string;
  deposits_in_transit: string;
  outstanding_cheques: string;
  adjusted_balance: string;
  difference: string;
  book_items: ReconciliationBookItem[];
  statement_lines: ReconciliationStatementLine[];
  unmatched_statement_lines: ReconciliationStatementLine[];
  blockers: ReconciliationBlocker[];
  exceptions?: {
    kind: string;
    document: string;
    date: string;
    amount: string;
    detail: string;
    /** معرّف الشيك إن كان الاستثناء شيكًا — يفتح الشيك من رقمه. */
    cheque?: number | null;
  }[];
  can_complete: boolean;
}

export interface CarriedOutstanding {
  id: number;
  journal_entry: number;
  entry_number: string;
  amount: string;
  kind: string;
  kind_display: string;
}

export interface BankReconciliation {
  id: number;
  company?: number;
  treasury_account: number;
  treasury_account_name?: string;
  year: number;
  month: number;
  period: string;
  statement_balance: string;
  status: string;
  status_display?: string;
  book_balance?: string | null;
  adjusted_balance?: string | null;
  difference?: string | null;
  completed_at?: string | null;
  created_at?: string;
  summary?: ReconciliationSummary;
  carried_items?: CarriedOutstanding[];
}

/**
 * سطر سداد على فاتورة: بماذا سُدِّدت (شيك / سند قبض أو دفعة مورّد /
 * دفعة على الفاتورة / دفعة مقدمة) — رقم المستند وتاريخ سداده الفعلي.
 */
export interface InvoiceSettlement {
  source: "cheque" | "receipt" | "payment" | "advance";
  source_id: number;
  number: string;
  date: string;
  amount: string;
  method?: string;
}

export interface Cheque {
  id: number;
  kind: string;
  kind_display?: string;
  cheque_number: string;
  bank_name: string;
  amount: string;
  /** بند ٣٣/٨: عملة الشيك وسعر تسجيله وقيمته بعملته، وسعر يوم التحصيل. */
  currency?: number | null;
  exchange_rate?: string | null;
  amount_fc?: string | null;
  clearance_rate?: string | null;
  issue_date: string;
  due_date: string;
  customer?: number | null;
  supplier?: number | null;
  partner_name?: string;
  related_invoice_id?: number | null;
  related_invoice_number?: string;
  /** بند ٤١: شحنة الاستيراد التي سدّدها الشيك (تُختم عند تطبيق الدفعة). */
  related_shipment_id?: number | null;
  related_shipment_number?: string;
  /** خطة التوزيع على فواتير محددة — لا أثر محاسبي حتى التحصيل. */
  allocations?: ChequeAllocation[];
  /** التحصيل لم يقع على الفاتورة المربوطة — تحذير للعرض فقط. */
  invoice_link_mismatch?: boolean | null;
  /** علم ترحيل الشيكات المؤجلة في الشركة (مطفأ افتراضيًا). */
  post_dated_posting_enabled?: boolean;
  /** تحذير محاسبي صريح: شيك مؤجل بلا قيد أوراق قبض/مستحقة لأن العلم موقوف. */
  accounting_warning_ar?: string;
  /** قيود اليومية التي أنشأها الشيك نفسه (إصدار/تحصيل/إيداع للتحصيل). */
  journal_entries?: {
    id: number;
    number: string;
    entry_date: string;
    source_type?: string | null;
    status?: string;
  }[];
  status: string;
  status_display?: string;
  is_overdue?: boolean;
  treasury_account?: number | null;
  treasury_account_name?: string | null;
  journal_entry?: number | null;
  journal_entry_number?: string | null;
  /** مرجع مستند العكس — تستخدمه شاشة الشيكات (Cheques.tsx:1422/1425/1589).
   *  باتش «الفاتورة المعكوسة» (٢٨/١٢) شاله من هنا وهو مستخدم، فالبيلد وقع:
   *  TS2339 Property 'reversal_entry_number' does not exist on type 'Cheque'. */
  reversal_entry_number?: string | null;
  notes?: string;
  /** تواريخ الإقفال/الارتداد الفعلية (يوم التحصيل أو الارتداد) — سجل تاريخي. */
  cleared_date?: string | null;
  bounced_date?: string | null;
  first_deposit_date?: string | null;
  cleared_at?: string | null;
  deposit_date?: string | null;
  bounced_at?: string | null;
  bounce_reason?: string;
  cancel_reason?: string;
  /** مجموع رسوم الارتداد المسجَّلة على الشيك (من حركات الخزينة). */
  bounce_fees_total?: string;
  /** قيد مؤجل رُحّل عند التسجيل (مفتاح الشركة مفعّل). */
  post_dated_posted?: boolean;
  /** بند ٤٩: التحصيل الجزئي مدعوم — الجزء المحصَّل يُرحَّل والباقي يبقى. */
  partial_collection_supported?: boolean;
  /** مجموع ما حُصّل/صُرف من الورقة، والمتبقي عليها. */
  collected_amount?: string;
  remaining_amount?: string;
  /** إيقاف الصرف: تعليمة المصرف وتاريخها، وتاريخ تقديم الشيك بعدها. */
  stop_date?: string | null;
  stop_reason?: string;
  stop_presented_date?: string | null;
  /** سلسلة الاستبدال: الشيك الذي حلّ محل هذا، أو البديل الذي حلّ محله. */
  replaces_number?: string | null;
  replaced_by?: { id: number; cheque_number: string; status: string; amount: string }[];
  action_date?: string | null;
  created_at?: string;
}

export interface ChequeAllocation {
  id: number;
  invoice_id: number;
  invoice_number: string;
  amount: string;
  /** حالة سداد الفاتورة وقت العرض: paid · partial · unpaid · paid_with_return. */
  invoice_payment_status?: string | null;
}

export interface DueCheques {
  due_today: Cheque[];
  overdue: Cheque[];
  due_soon: Cheque[];
  /** مودع للتحصيل وفات تاريخ استحقاقه — يحتاج سؤالًا للبنك. */
  under_collection_overdue?: Cheque[];
  /** مودع للتحصيل ولم يُصفَّ بعد — خرج من الدرج ولم يدخل النقد. */
  under_collection?: Cheque[];
  /** عدد كل مجموعة على الخادم: القوائم مقسّمة على صفحات فطولها ليس العدد. */
  counts?: Record<string, number>;
  has_next?: Record<string, boolean>;
  page?: number;
  page_size?: number;
}

export interface TreasuryTransfer {
  id: number;
  from_account: number;
  from_account_name?: string;
  to_account: number;
  to_account_name?: string;
  /** القيمة بالعملة الأساسية للطرف المصدر (قيمة الدفتر عند المصدر الأجنبي). */
  amount: number;
  /** بند ٥٠: مبلغ كل طرف بعملته، وقيمة المستلم بالعملة الأساسية، وفرق العملة المحقق. */
  from_amount?: number | null;
  to_amount?: number | null;
  to_base_amount?: number | null;
  exchange_rate?: number | null;
  fx_difference?: number | null;
  from_currency_code?: string | null;
  to_currency_code?: string | null;
  transfer_date: string;
  description?: string;
  status: string;
  status_display?: string;
}

export interface TreasuryTx {
  id: number;
  treasury_account: number;
  treasury_account_name?: string;
  kind: string;
  amount: number;
  transaction_date: string;
  description?: string;
  counterpart_account?: number | null;
  /** القيد المرحّل للحركة — يفتح كارت القيد بسطوره من جدول الحركات. */
  journal_entry?: number | null;
  /** رقم قيد العكس — يُقرأ من annotation في القائمة، null لحركة سليمة. */
  reversal_journal_number?: string | null;
  /** الحركة معكوسة بقيد عكسي (أو قيدها ما بقاش مرحّلًا). */
  is_reversed?: boolean;
  /** حركة يدوية مرحّلة غير معكوسة — زرار «عكس» يظهر لها وحدها. */
  can_reverse?: boolean;
}

export interface PaymentTerm {
  id: number;
  company?: number;
  name: string;
  days: number;
  is_default: boolean;
}

export interface Partner {
  id: number;
  name: string;
  phone?: string;
  email?: string;
  tax_number?: string;
  /** الرقم القومي/الجواز — عمود «ID» في شيت إقرار القيمة المضافة. */
  national_id?: string;
  address?: string;
  opening_balance?: number;
  credit_limit?: number;
  discount_percent?: number | string;
  discount_fixed?: number | string;
  payment_term?: number | null;
  /** مهلة السداد بالأيام على الشريك — تسبق شرط السداد وإعداد الشركة. */
  payment_terms_days?: number | null;
  /** قائمة الأسعار الافتراضية للشريك (بيع للعميل / شراء للمورد). */
  price_list?: number | null;
  outstanding?: number | string;
  credit_status?: "ok" | "near" | "over";
}

export interface PrintTemplate {
  key: string;
  name_ar: string;
  description_ar: string;
}

export interface PrintTemplateSetting {
  id: number;
  company?: number;
  doc_type: string;
  template: string;
}

export interface AlertItem {
  kind: string;
  severity: "danger" | "warning" | "info";
  title: string;
  detail: string;
  amount?: number | string | null;
  link: string;
}

export interface AlertsResponse {
  as_of: string;
  total: number;
  counts: { danger: number; warning: number; info: number };
  alerts: AlertItem[];
}

/** بطاقة تنبيه في لوحة التحكم: عدد + لينك الشاشة المفلترة. */
export interface DashboardAlertCard {
  key: string;
  title: string;
  count: number;
  severity: "danger" | "warning" | "info";
  link: string;
  permission: string[];
  detail: string;
}

export interface DashboardAlertCards {
  as_of: string;
  total: number;
  counts: { danger: number; warning: number };
  cards: DashboardAlertCard[];
}

export interface TaxFilingSetting {
  id: number;
  company?: number;
  frequency: "monthly" | "quarterly" | "annual";
  due_day: number;
  enabled: boolean;
}

export interface TaxDuePeriod {
  period_key: string;
  label_ar: string;
  due_date: string;
  filed: boolean;
  status: "due_soon" | "overdue" | "ok";
}

export interface ApAgingSupplierRow extends ArAgingBuckets {
  supplier_name: string;
  total: number;
  advances?: number;
  net_total?: number;
  overdue?: number;
  /** صف ظهر لأن المستخدم طلب الأرصدة الصفرية — رصيده صفر فعلًا لا ناقص بيانات. */
  zero_balance?: boolean;
}

/** افتتاحي بلا فرع خارج تقرير الفرع — إفصاح لا يدخل الإجماليات. */
export interface BranchlessOpeningExcluded {
  count: number;
  total: string;
  note_ar: string;
}

export interface ApAging {
  buckets: ArAgingBuckets;
  total: number;
  advances?: number;
  ledger_advance_balance_1190?: number;
  net_total?: number;
  overdue: number;
  suppliers: ApAgingSupplierRow[];
  branchless_opening_excluded?: BranchlessOpeningExcluded | null;
}

export interface Role {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  description?: string;
  is_default: boolean;
  permissions: string[];
}

export interface PermissionItem {
  id: number;
  code: string;
  name_ar: string;
  module: number;
  module_code: string;
  module_name: string;
  action: string;
}

export interface Category {
  id: number;
  name: string;
  parent?: number | null;
  description?: string;
  /** حسابات الفئة في دليل الحسابات — الصنف يرثها ويستطيع مخالفتها. */
  inventory_account?: number | null;
  cogs_account?: number | null;
  revenue_account?: number | null;
  /** أسماء الحسابات غير المضبوطة على الفئة (تنبيه في الشاشة). */
  missing_accounts?: string[];
}

export interface UnitOfMeasure {
  id: number;
  company?: number;
  name: string;
  is_active?: boolean;
}

export interface ProductUnit {
  id: number;
  product: number;
  unit: number;
  unit_name?: string;
  factor: string | number;
  purchase_price?: string | number | null;
  sale_price?: string | number | null;
  barcode?: string | null;
  is_active?: boolean;
}

export interface Product {
  id: number;
  name: string;
  sku?: string;
  unit?: string;
  /** الوحدة الأساسية للصنف (id) — كل الأرصدة والطبقات بها. */
  base_unit?: number | null;
  base_unit_name?: string;
  is_service?: boolean;
  /** نوع سلع الجدول (0 لا يوجد / 1 أول / 2 ثاني) لشيت إقرار الضريبة. */
  schedule_goods_type?: number;
  barcode?: string;
  sale_price: number;
  cost_price?: number;
  purchase_price?: number;
  tax_rate?: number;
  category?: number | null;
  category_name?: string;
  reorder_level?: number;
  cost_method?: string;
  standard_cost?: number;
  /** تتبع المخزون: NONE | BATCH | SERIAL */
  tracking_mode?: string;
  /** للصنف صورة مرفوعة — تُقرأ من /retail/products/{id}/image/ */
  has_image?: boolean;
  tax_code?: number | null;
}

export interface StockRow {
  product_name: string;
  quantity: number;
  product?: number;
  branch?: number;
  branch_name?: string;
  average_cost?: number;
}

export interface InvoiceLine {
  id?: number;
  product?: number;
  product_name?: string;
  /** الوحدة التي أُدخل بها البند (id) — تُعاد عند تحميل المسودة للتعديل. */
  unit?: number | null;
  unit_name?: string;
  quantity: number;
  /** سعر الوحدة كما يرجعه الخادم (unit_price). price للطلب فقط (write-only). */
  unit_price?: number;
  price: number;
  total?: number;
  tax_rate?: number;
  discount_amount?: number;
  line_total?: number;
  batch?: number | null;
  serial_numbers?: string[];
}

export interface Invoice {
  id: number;
  number?: string;
  branch?: number | null;
  invoice_date: string;
  due_date?: string | null;
  status?: string;
  payment_method?: string;
  total: number;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  /** عملة الفاتورة (فارغة = عملة الشركة) + سعر الصرف + الإجماليات بالعملة الأصلية. */
  currency?: number | null;
  exchange_rate?: string | number;
  subtotal_fc?: string | number;
  discount_total_fc?: string | number;
  tax_total_fc?: string | number;
  total_fc?: string | number;
  /** خصم المنبع الذي يخصمه العميل منا (نسبة على الصافي قبل الضريبة). */
  wht_rate?: string | number;
  wht_amount?: string | number;
  wht_amount_fc?: string | number;
  customer_name?: string;
  customer?: number | null;
  lines: InvoiceLine[];
  adjustments_detail?: { id: number; item: number; name: string; kind: string; amount: number | string; account_name?: string; tax_rate: number | string; return_policy?: string; return_policy_display?: string }[];
  rejection_reason?: string | null;
  approved_by?: number | null;
  approved_by_name?: string | null;
  approved_at?: string | null;
  created_by?: number | null;
  created_by_name?: string | null;
  /** حالة السداد للعرض فقط (مسدد/جزئي/غير مسدد/مرتجعة/معكوسة). */
  payment_status?: string | null;
  /** حالة الفاتورة الإلكترونية الاختيارية — فارغة إن لا ربط. */
  einvoice_status?: string | null;
  /** مرجع مستند العكس للفاتورة المعكوسة (رقمه وتاريخه) — من القائمة مباشرة. */
  reversal_entry_number?: string | null;
  reversal_entry_date?: string | null;
  paid_amount?: string | number;
  /** مخصوم بمقاصة مطالبة (سداد غير نقدي) — منفصل عن المدفوع نقدًا. */
  discount_amount?: string | number;
  remaining_amount?: string | number;
  /** المرتجع المرحّل على الفاتورة (يخفّض المستحق). */
  returned_amount?: string | number;
  /** ما دُفع فوق المستحق بعد المرتجع = رصيد دائن للعميل. */
  excess_amount?: string | number;
  notes?: string;
  /** شروط مكتوبة للعميل + مرجع أمر شرائه + البائع المسؤول. */
  terms?: string;
  po_reference?: string;
  salesman?: number | null;
  salesman_name?: string | null;
  commission_rate?: string | number;
  commission_amount?: string | number;
  /** حقول المستند كما يخزّنها الخادم — تُستخدم عند تحميل المسودة للتعديل. */
  treasury_account?: number | null;
  price_list?: number | null;
  warehouse?: number | null;
  cost_center?: number | null;
}

export interface AuditLogChange {
  /** مفتاح الحقل في الموديل — للتمييز في القائمة. */
  field: string;
  /** اسم الحقل بالعربي كما يظهر للقارئ. */
  label?: string;
  old: string;
  new: string;
}

export interface AuditLogEntry {
  id: number;
  user?: number | null;
  user_name?: string;
  branch?: number | null;
  branch_name?: string | null;
  action: string;
  action_label?: string;
  resource_type: string;
  resource_label?: string;
  /** موديول الحدث (retail، purchasing…) واسمه العربي — للتصفية والعرض. */
  module?: string;
  module_label?: string;
  object_id?: number | null;
  label?: string;
  /** جملة عربية واحدة تقول الحدث كاملًا (يبنيها الخادم). */
  sentence?: string;
  /** الحقول التي تغيّرت بعناوين عربية وقيم مفهومة — قديم ← جديد. */
  changes?: AuditLogChange[];
  /** انتقال الحالة إن وُجد، بأسماء عربية. */
  status?: { from: string; to: string } | null;
  /** بقية التفاصيل بعناوين عربية — لا مفاتيح إنجليزية. */
  details_rows?: { label: string; value: string }[];
  details?: { changes?: AuditLogChange[]; [key: string]: unknown };
  created_at: string;
}

/** خيارات تصفية سجل التدقيق كما لها أحداث فعلًا في الشركة. */
export interface AuditLogFilters {
  modules: { value: string; label: string; resource_types: string[] }[];
  resources: { value: string; label: string; module: string }[];
  actions: { value: string; label: string; used: boolean }[];
}

/** حدث في سجل المستند (chatter): كل ما يعرضه السطر يصل جاهزًا من الـAPI. */
export interface DocumentChatterChange {
  field: string;
  label: string;
  old: string;
  new: string;
}

export interface DocumentChatterEntry {
  id: number;
  action: string;
  action_label?: string;
  verb_label?: string;
  user_name: string;
  user_initial: string;
  created_at: string;
  label?: string;
  status?: { from: string; to: string } | null;
  changes: DocumentChatterChange[];
  /** تفاصيل الحدث الخام: سبب العكس، رقم قيد العكس، الإجمالي، … */
  details?: Record<string, unknown> | null;
}

/** ملاحظة داخلية على مستند — ليست حدث تدقيق. */
export interface DocumentNoteEntry {
  id: number;
  body: string;
  user?: number | null;
  user_name: string;
  user_initial: string;
  created_at: string;
}

// ---------- Backup & Reset ----------

/**
 * حزمة نسخة محفوظة: ما شملته فعلًا (قاعدة/مرفقات/مفاتيح/ترخيص) وما غاب.
 * تأتي من السطر الثاني في ملف بصمة النسخة — بلا فك تشفير.
 */
export interface BackupPackageSummary {
  format: string;
  version?: number;
  created_at?: string | null;
  /** هوية النسخة قبل تأكيد الاستعادة: قاعدتها وشركتها وإصدار برنامجها. */
  database?: string;
  company_id?: number | null;
  app_version?: string;
  complete: boolean;
  parts: Record<string, { included: boolean; files: number; bytes: number }>;
  missing: string[];
  backup_key_included?: boolean;
  notes?: string[];
  legacy?: boolean;
}

/**
 * جاهزية النسخة القادمة كما يحسبها الخادم من حالة السيرفر: هل المرفقات
 * موجودة، هل مفتاح الحقول مضبوط، هل الترخيص موجود. `warning` يجمع كل
 * ناقص في نص عربي صريح تعرضه الشاشة كما هو.
 */
export interface BackupPackageReadiness {
  format: string;
  includes: { database: boolean; media: boolean; keys: boolean; license: boolean };
  media: { files: number; bytes: number };
  complete: boolean;
  missing: string[];
  warning: string | null;
  backup_key_included: boolean;
  backup_key_note: string;
  media_root?: string;
  license_file?: string;
}

export interface AutoBackupInfo {
  filename: string;
  size: number;
  created_at: string;
  download_url: string;
  package?: BackupPackageSummary | null;
}

export interface SecondaryBackupInfo {
  secondary_dir: string;
  warning: string | null;
  last_status: string;
  last_error: string;
  last_at: string | null;
}

export interface BackupSchedulerStatus {
  configured: boolean;
  active_schedules: number;
  setup_ok: boolean;
  /** الأساسية نجحت والوجهة الثانية فشلت (PARTIAL) — ليست إعدادًا سليمًا. */
  secondary_failed?: boolean;
  /** آخر تجربة استعادة دورية في قاعدة مؤقتة (بند ٥٦)، أو null إن لم تُجرَ. */
  last_restore_trial_at?: string | null;
  last_restore_trial_ok?: boolean | null;
  last_restore_trial_file?: string;
  /** تجربة الاستعادة مستحقة: ما اتعملتش، أو فشلت، أو قدمت عن ٣٠ يوم. */
  restore_trial_due?: boolean;
  restore_trial_age_days?: number | null;
  restore_trial_message?: string;
  /** مجلد النسخ الفعلي (قد يختلف عن المضبوط لو كان جوه مجلد البرنامج). */
  backup_dir?: string;
  backup_dir_configured?: string;
  backup_dir_moved?: boolean;
  backup_dir_message?: string;
  overdue: boolean;
  failed_schedules: number;
  last_run_at: string | null;
  last_status: string;
  last_error: string;
  last_success_at: string | null;
  next_due_at: string | null;
  command: string;
  setup_hint: string;
}

export interface BackupStatus {
  database?: string;
  host?: string;
  size_bytes?: number | null;
  pg_tools?: { pg_dump: boolean; pg_restore: boolean };
  /**
   * هل يملك الطالب صلاحية إدارية على مستوى الشركة كلها؟ (تنزيل نسخة كاملة /
   * استعادة / تصفير / جداول النسخ). false لدور مقيّد بفرع، والواجهة تخفي به
   * الأزرار التي يرفضها الخادم.
   */
  system_admin: boolean;
  auto_backups: AutoBackupInfo[];
  /**
   * الحالة الصحية للنسخ (وجهة ثانية + المجدول). هي المصدر الحالي للشاشة؛
   * الحقلان القديمان تحت يُقبلان كرجوع لخادم قديم أو رد جزئي.
   */
  backup_health?: {
    secondary?: SecondaryBackupInfo | null;
    scheduler?: BackupSchedulerStatus | null;
  } | null;
  secondary?: SecondaryBackupInfo | null;
  scheduler?: BackupSchedulerStatus | null;
  /** ما ستحتويه النسخة القادمة وما سيبقى خارجها (لمدير النسخ على مستوى الشركة). */
  package?: BackupPackageReadiness | null;
  /** مؤشر تقدم عملية نسخ/استعادة جارية على الخادم (طور + زمن منقضٍ). */
  progress?: {
    running: boolean;
    phase: string;
    label: string;
    elapsed_seconds: number;
    filename?: string;
    kind?: string;
    detail?: string;
  } | null;
}

export interface BackupSchedule {
  id: number;
  frequency: string;
  frequency_display: string;
  weekday: number | null;
  weekday_display: string;
  time_of_day: string;
  keep_n: number;
  is_active: boolean;
  last_run_at: string | null;
  last_success_at: string | null;
  last_status: string;
  last_error: string;
  consecutive_failures: number;
  next_retry_at: string | null;
  next_due_at: string | null;
  overdue: boolean;
  created_at: string;
}

export interface BackupRun {
  id: number;
  filename: string;
  size_bytes: number | null;
  status: string;
  status_display: string;
  error: string;
  attempts?: number;
  secondary_status?: string;
  secondary_error?: string;
  /** محتوى الحزمة التي أنتجها هذا التشغيل وما غاب منها. */
  package?: BackupPackageSummary | null;
  started_at: string;
  finished_at: string | null;
  duration_seconds?: number | null;
}

export interface ResetCompanyBackupInfo {
  filename: string;
  size?: number;
  created_at?: string;
  download_url: string;
  one_time_password?: string;
  password_notice?: string;
}

export interface ResetRequestData {
  token: string;
  company_name: string;
  company_id: number;
  backup: AutoBackupInfo;
  /** نسخة شركة المدير (تصدير مشفّر) — للمدير غير المالك، وكلمة سرها تُعرض مرة واحدة. */
  company_backup?: ResetCompanyBackupInfo | null;
  counts: { by_model: Record<string, number>; total_rows: number };
  active_sessions: number;
  expires_at: string;
  expires_in_minutes: number;
}

export interface ResetSummary {
  detail: string;
  deleted: Record<string, number>;
  total_deleted: number;
  remaining: Record<string, number>;
  users_kept: number;
  backup: AutoBackupInfo;
  company_name: string;
}

// ---------- Commercial (Phase 2) ----------

export interface SalesInvoiceLine {
  id?: number;
  product: number;
  product_name?: string;
  /** الوحدة التي أُدخل بها البند — تُعرض في وضع العرض وتُعاد عند التعديل. */
  unit?: number | null;
  unit_name?: string;
  description?: string;
  quantity: number;
  remaining_return_quantity?: string;
  unit_price: number;
  tax_rate: number;
  discount_amount?: number;
  line_total?: number;
  unit_cost?: number;
  cogs_amount?: number;
  delivered_quantity?: number;
  delivered_cogs?: number;
  batch?: number | null;
  serial_numbers?: string[];
}

export interface SalesPayment {
  id?: number;
  treasury_account: number;
  treasury_account_name?: string;
  method: string;
  amount: number;
}

export interface SalesInvoice {
  id: number;
  number?: string;
  invoice_date: string;
  status?: string;
  payment_method?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total: number;
  /** عملة الفاتورة (فارغة = عملة الشركة) + سعر الصرف + الإجماليات بالعملة الأصلية. */
  currency?: number | null;
  exchange_rate?: string | number;
  subtotal_fc?: string | number;
  discount_total_fc?: string | number;
  tax_total_fc?: string | number;
  total_fc?: string | number;
  /** خصم المنبع الذي يخصمه العميل منا (نسبة على الصافي قبل الضريبة). */
  wht_rate?: string | number;
  wht_amount?: string | number;
  wht_amount_fc?: string | number;
  customer?: number | null;
  customer_name?: string;
  /** شيك مستلَم لم يُصفَّ بعد: الحالة «مدفوعة» والنقد لم يدخل — يُعرض وسمًا. */
  pending_cheque_amount?: string | number;
  pending_cheques?: { number: string; due_date: string; amount: string }[];
  /** فرع الفاتورة — شاشة المرتجع تختاره تلقائيًا. */
  branch?: number | null;
  branch_name?: string;
  sales_order?: number | null;
  treasury_account?: number | null;
  /** مخزن الصرف (اختياري) — بلا تحديد يُصرف من المخزن الافتراضي للفرع. */
  warehouse?: number | null;
  price_list?: number | null;
  lines: SalesInvoiceLine[];
  payments?: SalesPayment[];
  company_name?: string;
  company_tax_number?: string;
  company_phone?: string;
  company_address?: string;
  /** حالة السداد للعرض فقط (مسدد/جزئي/غير مسدد/مرتجعة/معكوسة). */
  payment_status?: string | null;
  paid_amount?: string | number;
  remaining_amount?: string | number;
  /** المرتجع المرحّل على الفاتورة (يخفّض المستحق). */
  returned_amount?: string | number;
  /** تاريخ الاستحقاق — يظهر في صفحة التفاصيل. */
  due_date?: string | null;
  /** قيد الترحيل — في صفحة التفاصيل فقط. */
  journal_number?: string | null;
  /** مرجع مستند العكس للفاتورة المعكوسة (من القائمة مباشرة). */
  reversal_entry_number?: string | null;
  reversal_entry_date?: string | null;
  journal_entry?: number | null;
  reversal_journal_entry?: number | null;
  /** بماذا سُدِّدت الفاتورة (صفحة التفاصيل فقط). */
  allocations?: InvoiceSettlement[];
  notes?: string;
  terms?: string;
  po_reference?: string;
  salesman?: number | null;
  salesman_name?: string | null;
  commission_rate?: string | number;
  commission_amount?: string | number;
}

export interface PurchaseOrderLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  /** وحدة الإدخال (id) — بلا وحدة = الوحدة الأساسية. */
  unit?: number | null;
  unit_name?: string;
  /** الوحدة الأساسية للصنف (للعرض والاستلام بالوحدة الأساسية). */
  base_unit?: number | null;
  base_unit_name?: string;
  unit_factor?: string | number | null;
  received_quantity?: number;
  /** المفوتر تراكميًا من بنود فواتير شراء مرحّلة على هذا البند. */
  invoiced_quantity?: string;
  /** المتبقي للفوترة = الكمية − المفوتر (لا − المستلم). */
  uninvoiced_quantity?: string;
  unit_cost?: number;
  tax_rate: number;
  line_total?: number;
}

export interface PurchaseOrder {
  id: number;
  number?: string;
  order_date: string;
  status?: string;
  supplier?: number | null;
  supplier_name?: string;
  branch?: number | null;
  branch_name?: string;
  subtotal?: number;
  tax_total?: number;
  total?: number;
  price_list?: number | null;
  rfq?: number | null;
  lines: PurchaseOrderLine[];
}

export interface PurchaseInvoiceLine {
  id?: number;
  product: number;
  product_name?: string;
  /** الوحدة التي أُدخل بها البند — تُعاد عند التعديل. */
  unit?: number | null;
  unit_name?: string;
  purchase_order_line?: number | null;
  quantity: number;
  unit_cost: number;
  tax_rate: number;
  line_total?: number;
  batch_number?: string;
  expiry_date?: string | null;
  serial_numbers?: string[];
}

export interface PurchaseInvoice {
  id: number;
  number?: string;
  /** رقم فاتورة المورّد كما كتبه هو — عمود «رقم الفاتورة» في شيت مشتريات إقرار الضريبة. */
  supplier_invoice_number?: string;
  invoice_date: string;
  due_date?: string | null;
  payment_method?: "CREDIT" | "CASH";
  treasury_account?: number | null;
  status?: string;
  supplier?: number | null;
  supplier_name?: string;
  /** فرع الفاتورة — شاشة مرتجع الشراء تختاره تلقائيًا. */
  branch?: number | null;
  purchase_order?: number | null;
  /** فاتورة مبنية على إذن استلام — بنودها لقطات منه ولا تُعدَّل. */
  goods_receipt?: number | null;
  branch_name?: string;
  /** مخزن الاستلام (MH-007): فارغ = المخزن الافتراضي للفرع. */
  warehouse?: number | null;
  warehouse_name?: string;
  subtotal?: number;
  tax_total?: number;
  total?: number;
  /** عملة الفاتورة (فارغة = عملة الشركة) + سعر الصرف + الإجماليات بالعملة الأصلية. */
  currency?: number | null;
  exchange_rate?: string | number;
  subtotal_fc?: string | number;
  tax_total_fc?: string | number;
  total_fc?: string | number;
  /** خصم المنبع (نسبة على الصافي قبل الضريبة) — يخفّض المستحق للمورّد. */
  wht_rate?: string | number;
  wht_amount?: string | number;
  wht_amount_fc?: string | number;
  journal_number?: string | null;
  /** شيك صادر مربوط بالفاتورة ولم يُحصَّل بعد — للعرض فقط. */
  pending_cheque_amount?: string | number;
  pending_cheques?: { number: string; due_date: string | null; amount: string | number }[];
  /** مرجع مستند العكس للفاتورة المعكوسة (من القائمة مباشرة). */
  reversal_entry_number?: string | null;
  reversal_entry_date?: string | null;
  price_list?: number | null;
  notes?: string;
  lines: PurchaseInvoiceLine[];
  /** حالة السداد للعرض فقط (مسدد/جزئي/غير مسدد/مرتجعة/معكوسة). */
  payment_status?: string | null;
  paid_amount?: string | number;
  remaining_amount?: string | number;
  /** بماذا سُدِّدت الفاتورة (صفحة التفاصيل فقط). */
  allocations?: InvoiceSettlement[];
}

export interface PurchaseReturnLine {
  id?: number;
  product: number;
  product_name?: string;
  invoice_line?: number | null;
  quantity: number;
  unit_cost: number;
  tax_rate: number;
  line_total?: number;
  removed_cost?: number;
}

export interface PurchaseReturn {
  id: number;
  number?: string;
  return_date: string;
  status?: string;
  supplier?: number | null;
  supplier_name?: string;
  purchase_invoice?: number | null;
  branch_name?: string;
  subtotal?: number;
  tax_total?: number;
  total?: number;
  journal_number?: string | null;
  lines: PurchaseReturnLine[];
  /** قيد المرتجع — يفتح كارت القيد بسطوره. */
  journal_entry?: number | null;
}

export interface SupplierPayment {
  id: number;
  number?: string;
  payment_date: string;
  amount: number;
  supplier?: number | null;
  supplier_name?: string;
  treasury_account?: number | null;
  treasury_name?: string;
  branch_name?: string;
  notes?: string;
  status?: "DRAFT" | "POSTED" | "REVERSED";
  reversal_entry?: number | null;
  /** قيد حركة الخزينة التي أنشأتها الدفعة — للعرض والربط. */
  journal_number?: string | null;
  allocations?: Allocation[];
}

export interface QuotationLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount?: number;
  line_total?: number;
}

export interface Quotation {
  id: number;
  number?: string;
  quotation_date: string;
  valid_until?: string | null;
  status?: string;
  customer?: number | null;
  customer_name?: string;
  branch_name?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total?: number;
  price_list?: number | null;
  lines: QuotationLine[];
}

export interface SalesOrderLine extends QuotationLine {
  // الكمية المفوترة من البند — المتبقي = quantity − invoiced_quantity.
  invoiced_quantity?: number;
  delivered_quantity?: number;
  delivered_cost?: number;
  delivered_invoiced_quantity?: number;
}

export interface SalesOrder {
  id: number;
  number?: string;
  order_date: string;
  status?: string;
  customer?: number | null;
  customer_name?: string;
  quotation?: number | null;
  branch_name?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total?: number;
  price_list?: number | null;
  lines: SalesOrderLine[];
}

/** مخزن داخل فرع — لمنتقي مخزن الصرف في شاشات البيع. */
export interface WarehouseOption {
  id: number;
  code: string;
  name: string;
  branch?: number;
  is_default?: boolean;
  is_active?: boolean;
  is_transit?: boolean;
}

export interface SalesReturnLine {
  id?: number;
  product: number;
  product_name?: string;
  invoice_line?: number | null;
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount?: number;
  line_total?: number;
  unit_cost?: number;
  cogs_amount?: number;
  batch?: number | null;
  serial_numbers?: string[];
}

export interface SalesReturn {
  id: number;
  number?: string;
  return_date: string;
  status?: string;
  customer?: number | null;
  customer_name?: string;
  sales_invoice?: number | null;
  /** القائمة التي سعّرت المرتجع — موروثة من فاتورة البيع. */
  price_list?: number | null;
  price_list_name?: string | null;
  treasury_account?: number | null;
  branch_name?: string;
  subtotal?: number;
  discount_total?: number;
  adjustments_total?: number | string;
  adjustments_tax_total?: number | string;
  adjustments_detail?: { name: string; kind: string; return_policy: string; amount: string; tax: string }[];
  tax_total?: number;
  total?: number;
  /** قيد الترحيل — صفحة العرض تربط به قيد اليومية. */
  journal_entry?: number | null;
  journal_number?: string | null;
  /**
   * الزائد فوق رصيد العميل الذي سيُقيَّد دفعة مقدمة (2140) إن اختاره
   * المحاسب عند الترحيل — محسوب في الخادم. null/غائب = لا زائد.
   */
  excess_to_advance_amount?: string | number | null;
  notes?: string;
  lines: SalesReturnLine[];
}

export interface CustomerReceipt {
  id: number;
  number?: string;
  /** POSTED مرحّل، REVERSED معكوس — العكس من مساره يبقي المستند للسجل. */
  status?: "POSTED" | "REVERSED";
  receipt_date: string;
  amount: number;
  customer?: number | null;
  customer_name?: string;
  treasury_account?: number | null;
  treasury_account_name?: string;
  branch_name?: string;
  notes?: string;
  /** قيد حركة الخزينة التي أنشأها الإيصال — للعرض والربط. */
  journal_number?: string | null;
  reversal_entry?: number | null;
  created_at?: string;
  allocations?: Allocation[];
  /** تنبيه القبض الزائد عن المستحق (سُجّل الزائد دفعة مقدمة) — عند الإنشاء فقط. */
  warning_ar?: string;
  /** مقدمات العميل المتاحة غير المخصصة وقت الإنشاء (بند ١). */
  available_advances?: { id: number; number?: string; amount: string; date: string }[];
  /** تحذيرات الخادم — تُعرض بعد الحفظ وقبل أي قبض تالٍ. */
  warnings?: string[];
}

export interface CustomerAdvanceRecognition {
  id: number;
  amount: number;
  recognition_date: string;
  revenue_account_code: string;
  reversed: boolean;
  notes?: string;
  created_at?: string;
}

export interface CustomerAdvanceRecognition {
  id: number;
  amount: number;
  recognition_date: string;
  revenue_account_code: string;
  reversed: boolean;
  notes?: string;
  created_at?: string;
}

/** تخصيص دفعة مقدمة على فاتورة بيع: مدين 2140 / دائن 1100. */
export interface CustomerAdvanceAllocation {
  id: number;
  invoice: number;
  invoice_number?: string | null;
  amount: string | number;
  allocation_date: string;
  /** مصدر التخصيص: AUTO (استهلاك تلقائي عند ترحيل الفاتورة) أو MANUAL (يدوي). */
  origin?: "AUTO" | "MANUAL" | string;
  /** منشئ التخصيص واسمه المعروض (null للتخصيصات القديمة بلا فاعل). */
  created_by?: number | null;
  created_by_name?: string | null;
  /** قيد التخصيص (مدين 2140 / دائن 1100) — مستقل عن قيد الفاتورة. */
  journal_entry?: number | null;
  journal_number?: string | null;
  reversed: boolean;
  notes?: string | null;
  created_at?: string;
}

/** رد جزئي/كلي من دفعة مقدمة: مدين 2140 / دائن الخزينة. */
export interface CustomerAdvanceRefund {
  id: number;
  treasury_account?: number | null;
  treasury_account_name?: string | null;
  amount: string | number;
  refund_date: string;
  reversed: boolean;
  notes?: string | null;
  created_at?: string;
}

export interface CustomerAdvance {
  id: number;
  number?: string;
  branch?: number | null;
  branch_name?: string;
  customer?: number | null;
  customer_name?: string;
  treasury_account?: number | null;
  treasury_account_name?: string;
  /** حساب الدليل (الالتزام) — فارغ = الجذر 2140. */
  ledger_account?: number | null;
  /** مرتجع البيع المصدر — زائد مرتجع على فاتورة مسدّدة (للقراءة فقط). */
  source_sales_return?: number | null;
  source_sales_return_number?: string | null;
  ledger_account_code?: string;
  ledger_account_name?: string;
  advance_date: string;
  amount: number;
  /** نسبة ضريبة المخرجات على المقبوض (14 مثلًا) — صفر = بلا ضريبة. */
  tax_rate?: string | number;
  /** الضريبة المستحقة على الدفعة يوم القبض (محسوبة في الخادم). */
  tax_amount?: string | number;
  recognized_amount: number;
  /**
   * المتبقي الصافي غير المستهلك — رقم العرض. `remaining_amount` إجمالي
   * (أساس مسارات الضريبة) فيبقى فيه جزء الضريبة بعد إطفاء الجدول كاملًا.
   */
  net_unconsumed_amount?: string | number;
  /** المخصص على فواتير والمردود للعميل — يُستقطعان من المتبقي. */
  allocated_amount?: string | number;
  refunded_amount?: string | number;
  /** true = الدفعة كلها خارج التخصيص التلقائي حتى يُفتح القفل. */
  lock_auto_allocation?: boolean;
  remaining_amount: number;
  status:
    | "OPEN"
    | "PARTIALLY_RECOGNIZED"
    | "RECOGNIZED"
    | "PARTIALLY_ALLOCATED"
    | "ALLOCATED"
    | "PARTIALLY_REFUNDED"
    | "REFUNDED"
    | "REVERSED";
  notes?: string;
  recognitions?: CustomerAdvanceRecognition[];
  allocations?: CustomerAdvanceAllocation[];
  refunds?: CustomerAdvanceRefund[];
}

export interface SupplierAdvanceConsumption {
  id: number;
  invoice: number;
  invoice_number?: string;
  amount: number;
  consumption_date: string;
  reversed: boolean;
  created_at?: string;
}

export interface SupplierAdvance {
  id: number;
  number?: string;
  branch?: number | null;
  branch_name?: string;
  supplier?: number | null;
  supplier_name?: string;
  treasury_account?: number | null;
  /** حساب الدليل (الدفعة المقدمة) — فارغ = الجذر 1190. */
  ledger_account?: number | null;
  ledger_account_code?: string;
  ledger_account_name?: string;
  treasury_account_name?: string;
  advance_date: string;
  amount: number;
  consumed_amount: number;
  remaining_amount: number;
  status: "OPEN" | "PARTIALLY_CONSUMED" | "CONSUMED" | "REVERSED";
  notes?: string;
  consumptions?: SupplierAdvanceConsumption[];
}

export interface StockTransferLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  unit_cost?: number;
  batch?: number | null;
  serial_numbers?: string[];
}

export interface StockTransfer {
  id: number;
  number?: string;
  transfer_date: string;
  status?: string;
  from_branch?: number | null;
  from_branch_name?: string;
  to_branch?: number | null;
  to_branch_name?: string;
  lines: StockTransferLine[];
}

export interface StockAdjustmentLine {
  id?: number;
  product: number;
  product_name?: string;
  system_quantity?: number;
  counted_quantity: number;
  unit_cost?: number;
  difference?: number;
  difference_value?: number;
  batch?: number | null;
}

export interface StockAdjustment {
  id: number;
  number?: string;
  adjustment_date: string;
  status?: string;
  branch?: number | null;
  branch_name?: string;
  kind?: string;
  lines: StockAdjustmentLine[];
  /** قيد تسوية المخزون عند الترحيل. */
  journal_entry?: number | null;
}

export interface PosSession {
  id: number;
  branch?: number | null;
  branch_name?: string;
  treasury_account?: number | null;
  treasury_account_name?: string;
  status: string;
  opening_balance: number;
  expected_cash?: number | null;
  counted_cash?: number | null;
  cash_difference?: number | null;
}

export interface ZReport {
  date?: string;
  branch?: number | null;
  sales_count: number;
  sales_total: number;
  discount_total: number;
  tax_total: number;
  cash_total: number;
  bank_total: number;
  returns_count: number;
  returns_total: number;
  cash_returns: number;
  net_cash: number;
  net_total: number;
}

export interface IncomeStatement {
  revenue: number;
  activity_revenue?: number;
  other_revenue?: number;
  cogs: number;
  gross_profit: number;
  project_costs: number;
  standard_cost_variance: number;
  stock_difference: number;
  other_expenses: number;
  net_income: number;
  /** بنود القائمة بمجموعاتها — ورقة الطباعة تعرضها سطرًا لكل حساب. */
  sections?: BalanceSheetSection[];
  /** حسابات 4xxx/5xxx صُنّفت غلط فحُسبت بالكود كاحتياطي — تُعلَن للمستخدم. */
  classification_warnings?: {
    code: string;
    name: string;
    kind: string;
    treated_as: string;
    reason: string;
  }[];
}

/** سطر بند في الميزانية: الحساب واسمه ومدينه ودائنه ورصيده. */
export interface BalanceSheetLine {
  code: string;
  name: string;
  debit: string;
  credit: string;
  balance: string;
  /** مستوى الحساب في شجرة الحسابات: 0 رئيسي، 1 فرعي… */
  level?: number;
  /** رصيده صفر: يُخفى في الطباعة افتراضيًا. */
  is_zero?: boolean;
  /** أكواد مجمعات هذا الأصل (من فئات الأصول) — تُطبع تحته بالسالب. */
  contra_codes?: string[];
  /** هذا الحساب مجمع لأصل آخر: يُطبع تحت أصله لا مستقبلًا. */
  contra_of?: string | null;
}

/** مجموعة بنود (أصول متداولة، خصوم طويلة الأجل، حقوق الملكية…). */
export interface BalanceSheetSection {
  key: string;
  label: string;
  total: string;
  /** الإجمالي قبل المجمعات (الحسابات الموجبة). */
  cost_total?: string;
  /** المجمعات (سالبة، مثل مجمع الإهلاك). */
  contra_total?: string;
  /** صافي المجموعة = قبل المجمعات + المجمعات. */
  net_total?: string;
  lines: BalanceSheetLine[];
}

/** لقطة بتاريخ: الميزانية والميزان والأعمار والمخزون والنقدية معًا. */
export interface AsOfSnapshot {
  as_of: string;
  branch: number | null;
  balance_sheet: {
    assets: string;
    liabilities: string;
    equity: string;
    net_income: string;
    total_equity: string;
    difference: string;
    balanced: boolean;
  };
  trial_balance: { account_count: number; debit_total: string; credit_total: string; balanced: boolean };
  receivables: { total: string; advances: string; net_total: string; overdue: string; buckets: Record<string, string> };
  payables: { total: string; advances: string; net_total: string; overdue: string; buckets: Record<string, string> };
  inventory: { row_count: number; value: string };
  cash: string;
  read_only: boolean;
  generated_at: string;
}

export interface BalanceSheet {
  assets: number;
  liabilities: number;
  equity: number;
  net_income: number;
  total_equity: number;
  balanced: boolean;
  difference: number;
  /** بنود الميزانية بمجموعاتها — ورقة الطباعة تعرضها سطرًا لكل حساب. */
  sections?: BalanceSheetSection[];
  /** إفصاح جاري الفروع (1900): رصيد النطاق، الملغى في التجميع، ونصه. */
  inter_branch_clearing?: number | string;
  inter_branch_elimination?: number | string;
  inter_branch_note_ar?: string | null;
}

export interface ArAgingBuckets {
  current: number;
  "1_30": number;
  "31_60": number;
  "61_90": number;
  over_90: number;
}

export interface ArAgingCustomerRow extends ArAgingBuckets {
  customer_name: string;
  total: number;
  advances?: number;
  // مقدمات 2140 القائمة (غير المستهلكة) — عمود مستقل لا يخصم من الذمة.
  advance_2140?: number;
  net_total?: number;
  overdue?: number;
}

export interface ArAging {
  buckets: ArAgingBuckets;
  total: number;
  advances?: number;
  advance_2140_total?: number;
  ledger_advance_balance_2140?: number;
  net_total?: number;
  overdue?: number;
  customers: ArAgingCustomerRow[];
  branchless_opening_excluded?: BranchlessOpeningExcluded | null;
}

export interface SalesByProductRow {
  product_name: string;
  sku?: string;
  quantity: number;
  revenue: number;
  cogs: number;
  gross_profit: number;
}

export interface SalesByCustomerRow {
  customer_name: string;
  invoices_count: number;
  sales: number;
  returns: number;
  net_sales: number;
}

export interface SalesByPeriodRow {
  period: string;
  count: number;
  total: number;
}

export interface StockReportRow {
  product_id?: number;
  product_name: string;
  sku?: string;
  branch_id?: number;
  branch_name?: string;
  warehouse_id?: number | null;
  warehouse_name?: string | null;
  warehouse_code?: string | null;
  quantity: number;
  branch_quantity?: number;
  unit_cost: number;
  value: number;
  reorder_level?: number;
  low_stock?: boolean;
  last_movement_date?: string | null;
  days_since_last_movement?: number | null;
  slow_moving?: boolean;
}

// ---------- Human Resources (core module) ----------

export interface Department {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  branch?: number | null;
  parent?: number | null;
  is_active?: boolean;
}

export interface JobGrade {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  min_salary?: number | null;
  max_salary?: number | null;
  description?: string;
  is_active?: boolean;
}

export interface JobPosition {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  department?: number | null;
  grade?: number | null;
  job_level?: string;
  description?: string;
  approved_headcount?: number;
  is_active?: boolean;
}

export interface Employee {
  id: number;
  company?: number;
  user?: number | null;
  code: string;
  full_name_ar: string;
  full_name_en?: string;
  birth_date?: string | null;
  national_id?: string;
  is_insured?: boolean;
  insurance_wage?: number;
  is_saudi_national?: boolean;
  /** نظام GOSI الجديد (تسجيل 3 يوليو 2024 أو بعده) — شريحة معاش متصاعدة. */
  is_gosi_new_law?: boolean;
  employment_status?: string;
  pension_date?: string | null;
  email?: string;
  phone?: string;
  device_code?: string;
  address?: string;
  branch: number;
  branch_name?: string;
  department?: number | null;
  department_name?: string;
  position?: number | null;
  position_name?: string;
  /** بند ٥١: الطبيب موظف بعلامة — تخصصه وقيمة كشفه الافتراضية. */
  is_doctor?: boolean;
  medical_specialty?: string;
  consultation_fee?: number | string;
  manager?: number | null;
  contract_type?: string;
  hire_date: string;
  contract_end_date?: string | null;
  termination_date?: string | null;
  status?: string;
  basic_salary: number;
  currency: number;
  payment_method?: string;
  bank_name?: string;
  bank_account?: string;
  notes?: string;
  created_at?: string;
  updated_at?: string;
}

export interface LeaveBalance {
  employee: number;
  year: number;
  balances: Record<string, { entitlement: string; used: string; remaining: string }>;
}

export interface EndOfService {
  employee: number;
  hire_date: string;
  end_date: string;
  years_of_service: string;
  months_due: string;
  basic_salary: string;
  amount: string;
}

export interface EmployeeBonus {
  id: number;
  company?: number;
  employee: number;
  bonus_date: string;
  amount: number | string;
  reason?: string;
}

export interface EmployeeDisciplinary {
  id: number;
  company?: number;
  employee: number;
  action_date: string;
  action: string;
  description?: string;
  deduction_amount?: number | string | null;
}

export interface LeavePolicy {
  id: number;
  company?: number;
  annual_days: number | string;
  sick_days: number | string;
  emergency_days: number | string;
  // M-053: تصاعد الاستحقاق السنوي مع الخدمة/السن (٢١ ← ٣٠).
  long_service_years?: number | string;
  long_service_annual_days?: number | string;
  long_service_age?: number | string;
  // HR-13: ترحيل الإجازة السنوية — فراغ السقف = بلا سقف (يُرسَل null،
  // وليس صفرًا الذي يعني «لا ترحيل»).
  carryover_max_days?: number | string | null;
  carryover_start_year?: number | string | null;
  // HR-14: هل سقف الترحيل يمسّ بدل نهاية الخدمة؟ مقفول افتراضيًا —
  // تفعيله يقلّل مستحقات الموظف عند نهاية الخدمة.
  cap_applies_to_settlement?: boolean | null;
  // إجازات-7: شرائح أجر الإجازة المرضية (أيام/نسبة لكل شريحة) —
  // كانت في الـAPI بلا حقول في الشاشة فلا تُعدَّل منها.
  sick_paid_days_first?: number | string;
  sick_first_rate?: number | string;
  sick_paid_days_second?: number | string;
  sick_second_rate?: number | string;
  enforce_sick_cap?: boolean | null;
  // تحذيرات تغيير السياسة (رفع/خفض) من رد الحفظ — تُعرض ولا تُبتلع.
  warnings?: string[];
}

export interface EmployeeContract {
  id: number;
  employee: number;
  contract_type: string;
  start_date: string;
  end_date?: string | null;
  salary: number;
  notes?: string;
  created_at?: string;
}

export interface SalaryHistoryEntry {
  id: number;
  employee: number;
  effective_date: string;
  previous_salary: number;
  new_salary: number;
  change_type: string;
  reason?: string;
  changed_by?: number | null;
  created_at?: string;
}

export interface PayrollComponent {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  kind: string;
  method: string;
  base?: string;
  formula?: string;
  default_value?: number;
  affects_taxable_base?: boolean;
  tax_exemption_reference?: string;
  affects_insurance_base?: boolean;
  used_in_bonus_runs?: boolean;
  is_variable?: boolean;
  account_type?: string;
  pay_during_unpaid_leave?: boolean;
  is_recurring?: boolean;
  payout_mode?: "payroll" | "separate";
  is_active?: boolean;
  expense_account?: number | null;
  payable_account?: number | null;
}

/** شريحة ضريبة داخل مجموعة: حتى حد سنوي ونسبتها. */
export interface TaxBracket {
  up_to: string | null;
  rate: string;
}

/** مجموعة شرائح تنطبق حتى حد دخل سنوي (فارغ = بلا حد). */
export interface TaxBracketGroup {
  income_max: string | null;
  brackets: TaxBracket[];
}

export interface TaxVersion {
  id: number;
  scope: "company" | "global";
  name_ar: string;
  law_reference: string;
  valid_from: string;
  valid_to: string | null;
  annual_personal_exemption: string;
  bracket_groups: TaxBracketGroup[];
  locked: boolean;
  linked_cycles: number;
}

export interface TaxSettings {
  company: number;
  country: string;
  country_name_ar: string;
  current_id: number | null;
  versions: TaxVersion[];
  components: { id: number; code: string; name_ar: string; method: string; is_active: boolean }[];
}

export interface TaxSettingsPreview {
  employee: number;
  employee_name: string;
  on: string;
  version_id: number;
  scope: string;
  basic_salary: string;
  insurance_share: string;
  monthly_taxable: string;
  annual_taxable: string;
  annual_personal_exemption: string;
  monthly_tax: string;
}

/** فترة تأمينات مؤرخة: حدود الأجر التأميني والنسب كما يقرأها المحرك. */
export interface InsuranceNumbers {
  min_base: string;
  max_base: string;
  employee_rate: string;
  employer_rate: string;
}

export interface InsuranceComponentLink {
  id: number;
  code: string;
  name_ar: string;
  method: string;
  is_active: boolean;
}

export interface InsurancePeriod {
  id: number;
  name: string;
  country: string;
  effective_from: string;
  effective_to: string | null;
  retirement_age: number;
  is_active: boolean;
  insurance: InsuranceNumbers;
  insurance_expat: InsuranceNumbers;
  linked_cycles: number;
  locked: boolean;
  components: InsuranceComponentLink[];
}

export interface InsuranceSettings {
  company: number;
  country: string;
  country_name_ar: string;
  current_id: number | null;
  periods: InsurancePeriod[];
}

export interface InsurancePreview {
  employee: number;
  employee_name: string;
  on: string;
  period_id: number;
  insurance_wage: string;
  base: string;
  min_base: string;
  max_base: string;
  employee_rate: string;
  employer_rate: string;
  employee_share: string;
  employer_share: string;
  // بند ١١: فرق البدلات المستمرة خارج أجر الاشتراك — يُعرض في الشاشة.
  wage_warning?: {
    allowances: string;
    expected_wage: string;
    wage_gap: string;
    monthly_gap: string;
    is_review_month?: boolean;
  } | null;
}

export interface EmployeeComponentBulkRow {
  employee: number;
  code: string;
  name: string;
  department: string;
  basic_salary: string;
  amount: string;
  skipped: boolean;
  reason: string;
}

export interface EmployeeComponentBulkResult {
  component: number;
  component_name: string;
  scope: string;
  committed: boolean;
  created: number;
  rows: EmployeeComponentBulkRow[];
  total: string;
}

export interface EmployeeComponent {
  id: number;
  employee: number;
  component: number;
  component_name?: string;
  /** كود البند ونوعه وطريقته — بها يفصل تاب «بنود المرتبات» الاستحقاق عن الاستقطاع. */
  component_code?: string;
  component_kind?: string;
  component_method?: string;
  /** بند يُحسب بالقواعد (ضريبة/تأمينات): للعلم فقط، لا مبلغ ولا شيل. */
  is_statutory?: boolean;
  value?: number | null;
  effective_from: string;
  effective_to?: string | null;
  is_active?: boolean;
  deactivated_at?: string | null;
  created_at?: string;
}

export interface AttendanceRecord {
  id: number;
  employee: number;
  employee_name?: string;
  work_date: string;
  status: string;
  worked_hours?: number;
  overtime_hours?: number;
  friday_worked?: boolean;
  late_minutes?: number;
  notes?: string;
}

export interface LeaveRequest {
  id: number;
  employee: number;
  employee_name?: string;
  kind: string;
  start_date: string;
  end_date: string;
  days: number;
  reason?: string;
  status?: string;
  approved_by?: number | null;
  approved_at?: string | null;
  created_at?: string;
}

export interface LoanInstallment {
  id: number;
  loan: number;
  due_date: string;
  amount: number;
  paid_amount?: number;
  paid_date?: string | null;
  status?: string;
  payroll_cycle?: number | null;
}

export interface EmployeeLoan {
  id: number;
  employee: number;
  employee_name?: string;
  company?: number;
  reference: string;
  issue_date: string;
  principal: number;
  installment_count: number;
  installment_amount: number;
  receivable_account?: number | null;
  disbursement_transaction?: number | null;
  disbursed_at?: string | null;
  disbursed_by?: number | null;
  outstanding_balance?: number;
  status?: string;
  // تجميد الخصم من المرتب: السلفة تبقى نشطة ورصيدها قائمًا.
  is_frozen?: boolean;
  frozen_at?: string | null;
  frozen_reason?: string;
  unfrozen_at?: string | null;
  notes?: string;
  installments?: LoanInstallment[];
  repayments?: LoanRepayment[];
}

export interface LoanRepayment {
  id: number;
  loan: number;
  amount: string;
  payment_date: string;
  treasury_transaction?: number | null;
  reversal_transaction?: number | null;
  reversed_at?: string | null;
  notes?: string;
  created_at?: string;
}

export interface TaxTable {
  id: number;
  code: string;
  country: string;
  name_ar: string;
  law_reference?: string;
}

export interface TaxTableVersion {
  id: number;
  tax_table: number;
  table_code?: string;
  valid_from: string;
  valid_to?: string | null;
  annual_personal_exemption: number;
  bracket_groups: unknown;
  created_at?: string;
}

export interface PayrollRuleSet {
  id: number;
  company?: number;
  country: string;
  name: string;
  effective_from: string;
  effective_to?: string | null;
  configuration: Record<string, unknown>;
  retirement_age: number;
  is_active?: boolean;
  created_at?: string;
  insurance_pack_warning?: string;
}

export interface PayrollResultLine {
  id: number;
  component?: number | null;
  code_snapshot: string;
  name_snapshot: string;
  kind_snapshot: string;
  amount: number;
  display_only?: boolean;
  /** مصدر السطر جزاء (خصم) — يُلغى من الدورة ويبقى في سجل الجزاء. */
  disciplinary?: number | null;
  calculation_snapshot?: Record<string, unknown>;
}

export interface PayrollResult {
  id: number;
  cycle: number;
  employee: number;
  employee_code?: string;
  employee_name?: string;
  basic_salary_snapshot: number;
  earnings_total: number;
  employee_deductions_total: number;
  employer_share_total: number;
  net_pay: number;
  company_cost: number;
  calculation_snapshot?: Record<string, unknown>;
  pack_note?: string;
  lines?: PayrollResultLine[];
}

export interface PayrollPreviewLine {
  code: string;
  name: string;
  kind: string;
  amount: string;
}

export interface PayrollPreviewRow {
  employee: number;
  code: string;
  name: string;
  basic_salary: string;
  earnings: string;
  deductions: string;
  net_pay: string;
  company_cost: string;
  lines: PayrollPreviewLine[];
}

export interface PayrollPreview {
  cycle: number;
  period_start: string;
  period_end: string;
  status: string;
  employees: PayrollPreviewRow[];
  totals: {
    basic_salary: string;
    earnings: string;
    deductions: string;
    net_pay: string;
    company_cost: string;
  };
}

export interface PayrollCycle {
  id: number;
  company?: number;
  period_start: string;
  period_end: string;
  payment_date: string;
  status: string;
  status_display?: string;
  rule_set?: number | null;
  journal_entry?: number | null;
  created_by?: number | null;
  calculated_at?: string | null;
  reviewed_at?: string | null;
  approved_at?: string | null;
  posted_at?: string | null;
  paid_at?: string | null;
  created_at?: string;
  updated_at?: string;
  results?: PayrollResult[];
  postings?: {
    id: number;
    branch?: number | null;
    branch_name?: string;
    journal_entry?: number | null;
  }[];
}

export interface PayslipLine {
  code: string;
  name: string;
  method: string;
  amount: string;
}

export interface Payslip {
  employee: {
    id: number;
    code: string;
    name: string;
    name_en: string;
    job: string;
    department: string;
    branch: string;
    branch_address: string;
    hire_date: string;
    payment_method: string;
    payment_method_code: string;
    bank_name: string;
    bank_account: string;
    bank_account_masked: string;
  };
  earnings: PayslipLine[];
  deductions: PayslipLine[];
  employer_share: PayslipLine[];
  totals: {
    basic: string;
    earnings: string;
    deductions: string;
    net: string;
    employer_share: string;
    company_cost: string;
  };
  /** مبلغ الصافي كرقم نصي بلا فواصل — يُعرض عبر fmtMoney. */
  net_value: string;
  loan_deducted: string;
  loan_remaining: string;
  /** رصيد السلف المتبقي كرقم نصي بلا فواصل — يُعرض عبر fmtMoney. */
  loan_remaining_value: string;
  has_loan: boolean;
}

export interface PayslipsPayload {
  company: {
    name: string;
    name_en: string;
    tax_number: string;
    phone: string;
    address: string;
    country: string;
    currency: string;
    currency_symbol: string;
  };
  cycle: {
    id: number;
    label: string;
    period_start: string;
    period_end: string;
    payment_date: string;
    status: string;
    status_display: string;
  };
  printed_at: string;
  payslips: Payslip[];
}

export interface BankTransferRow {
  cycle_number: number;
  cycle_period: string;
  employee_code: string;
  employee_name: string;
  employee_name_en: string;
  branch: string;
  bank_name: string;
  reference: string;
  reference_type: string;
  amount: string;
  amount_value: string;
  currency: string;
}

export interface BankTransferPreview {
  cycle: { id: number; label: string; status: string; status_display: string };
  rows: BankTransferRow[];
  problems: { employee_code: string; employee_name: string; reason: string }[];
  count: number;
  total: string;
  currency: string;
}


export interface InsuranceAuthority {
  id: number;
  company?: number;
  name: string;
  code?: string;
  is_default: boolean;
  is_active: boolean;
}

export interface InsuranceSettlementPayment {
  id: number;
  settlement: number;
  amount: number;
  payment_date: string;
  treasury_account: number;
  treasury_transaction?: number | null;
  liability_settlement?: number | null;
  reversal_transaction?: number | null;
  cancelled_at?: string | null;
  cancel_reason?: string;
  note?: string;
  created_at?: string;
}

export interface InsuranceSettlement {
  id: number;
  company?: number;
  authority: number;
  authority_name: string;
  period_key: string;
  period_start: string;
  period_end: string;
  total_employee: number | string;
  total_employer: number | string;
  total_amount: number | string;
  amount_paid: number | string;
  remaining_amount: number | string;
  status: string;
  status_display?: string;
  treasury_account?: number | null;
  treasury_transaction?: number | null;
  journal_entry?: number | null;
  notes?: string;
  settled_at?: string | null;
  cancelled_at?: string | null;
  cancel_reason?: string;
  created_at?: string;
  payments?: InsuranceSettlementPayment[];
}

export interface InsuranceSettlementPreview {
  period_key: string;
  authority: number | null;
  authority_name: string;
  period_start: string;
  period_end: string;
  total_amount: string;
  total_employee: string;
  total_employer: string;
  has_document: boolean;
  document_status: string;
  document_remaining: string;
  cycles: number[];
}

export interface InsuranceDues {
  account_code: string;
  ledger_due: string;
  documented_due: string;
  undocumented_due: string;
  by_authority: { authority_id: number; authority_name: string; remaining: string }[];
}

export interface PayrollLiabilitySettlement {
  id: number;
  company?: number;
  cycle?: number | null;
  treasury_account: number;
  amount: number;
  settlement_date: string;
  description?: string;
  status?: string;
  treasury_transaction?: number | null;
  reversal_transaction?: number | null;
  created_by?: number | null;
  created_at?: string;
}

export interface LiabilityBalance {
  available_balance: string | number;
}

export interface EntityDue {
  account_code: string;
  label_ar: string;
  due: string;
}

export interface EntityDues {
  tax: EntityDue;
  insurance: EntityDue;
}

function qs(params: Record<string, string | number | undefined>): string {
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  return parts.length ? `?${parts.join("&")}` : "";
}

export const hrApi = {
  departments: {
    list: (company: number) =>
      apiGet<Department[]>(`/hr/departments/${qs({ company })}`),
    create: (body: unknown) => apiPost<Department>("/hr/departments/", body),
    update: (id: number, body: unknown) =>
      apiPut<Department>(`/hr/departments/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/departments/${id}/`),
  },
  jobGrades: {
    list: (company: number) =>
      apiGet<JobGrade[]>(`/hr/job-grades/${qs({ company })}`),
    create: (body: unknown) => apiPost<JobGrade>("/hr/job-grades/", body),
    update: (id: number, body: unknown) =>
      apiPut<JobGrade>(`/hr/job-grades/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/job-grades/${id}/`),
  },
  jobPositions: {
    list: (company: number) =>
      apiGet<JobPosition[]>(`/hr/job-positions/${qs({ company })}`),
    create: (body: unknown) => apiPost<JobPosition>("/hr/job-positions/", body),
    update: (id: number, body: unknown) =>
      apiPut<JobPosition>(`/hr/job-positions/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/job-positions/${id}/`),
  },
  employees: {
    list: (company: number, opts?: { search?: string; status?: string }) =>
      apiGet<Employee[]>(
        `/hr/employees/${qs({ company, search: opts?.search, status: opts?.status })}`,
      ),
    get: (id: number) => apiGet<Employee>(`/hr/employees/${id}/`),
    create: (body: unknown) => apiPost<Employee>("/hr/employees/", body),
    update: (id: number, body: unknown) =>
      apiPut<Employee>(`/hr/employees/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/employees/${id}/`),
    changeSalary: (id: number, body: {
      new_salary: number;
      effective_date: string;
      change_type: string;
      reason?: string;
    }) => apiPost<SalaryHistoryEntry>(`/hr/employees/${id}/change_salary/`, body),
    // إعادة تعيين: سجل موظف **جديد** بفترة خدمة جديدة، لا فتح للسجل القديم.
    rehire: (id: number, body: { hire_date: string; basic_salary?: number }) =>
      apiPost<Employee>(`/hr/employees/${id}/rehire/`, body),
  },
  contracts: {
    list: (employee: number) =>
      apiGet<EmployeeContract[]>(`/hr/employee-contracts/${qs({ employee })}`),
    create: (body: unknown) => apiPost<EmployeeContract>("/hr/employee-contracts/", body),
    update: (id: number, body: unknown) =>
      apiPut<EmployeeContract>(`/hr/employee-contracts/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/employee-contracts/${id}/`),
  },
  salaryHistory: {
    list: (employee: number) =>
      apiGet<SalaryHistoryEntry[]>(`/hr/salary-history/${qs({ employee })}`),
  },
  taxSettings: {
    get: (company: number) =>
      apiGet<TaxSettings>(`/hr/tax-settings/${qs({ company })}`),
    preview: (employee: number, on: string) =>
      apiGet<TaxSettingsPreview>(`/hr/tax-settings/${qs({ employee, on })}`),
    create: (body: unknown) => apiPost<TaxVersion>("/hr/tax-settings/", body),
    update: (id: number, body: unknown) =>
      apiPatch<TaxVersion>(`/hr/tax-settings/${id}/`, body),
  },
  insurance: {
    get: (company: number) =>
      apiGet<InsuranceSettings>(`/hr/insurance-settings/${qs({ company })}`),
    preview: (employee: number, on: string) =>
      apiGet<InsurancePreview>(
        `/hr/insurance-settings/${qs({ employee, on })}`,
      ),
    create: (body: unknown) =>
      apiPost<InsurancePeriod>("/hr/insurance-settings/", body),
    update: (id: number, body: unknown) =>
      apiPatch<InsurancePeriod>(`/hr/insurance-settings/${id}/`, body),
  },
  payrollComponents: {
    list: (company: number) =>
      apiGet<PayrollComponent[]>(`/hr/payroll-components/${qs({ company })}`),
    get: (id: number) =>
      apiGet<PayrollComponent>(`/hr/payroll-components/${id}/`),
    create: (body: unknown) => apiPost<PayrollComponent>("/hr/payroll-components/", body),
    update: (id: number, body: unknown) =>
      apiPut<PayrollComponent>(`/hr/payroll-components/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/payroll-components/${id}/`),
  },
  employeeComponents: {
    list: (employee: number) =>
      apiGet<EmployeeComponent[]>(`/hr/employee-components/${qs({ employee })}`),
    bulk: (body: unknown) =>
      apiPost<EmployeeComponentBulkResult>("/hr/employee-components/bulk/", body),
    create: (body: unknown) => apiPost<EmployeeComponent>("/hr/employee-components/", body),
    update: (id: number, body: unknown) =>
      apiPut<EmployeeComponent>(`/hr/employee-components/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/employee-components/${id}/`),
  },
  attendance: {
    list: (opts?: { employee?: number | string; date_from?: string; date_to?: string }) =>
      apiGet<AttendanceRecord[]>(
        `/hr/attendance/${qs({
          employee: opts?.employee,
          date_from: opts?.date_from,
          date_to: opts?.date_to,
        })}`,
      ),
    create: (body: unknown) => apiPost<AttendanceRecord>("/hr/attendance/", body),
    update: (id: number, body: unknown) =>
      apiPut<AttendanceRecord>(`/hr/attendance/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/attendance/${id}/`),
  },
  leaveRequests: {
    list: (opts?: { employee?: number | string; status?: string }) =>
      apiGet<LeaveRequest[]>(
        `/hr/leave-requests/${qs({ employee: opts?.employee, status: opts?.status })}`,
      ),
    create: (body: unknown) => apiPost<LeaveRequest>("/hr/leave-requests/", body),
    update: (id: number, body: unknown) =>
      apiPut<LeaveRequest>(`/hr/leave-requests/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/leave-requests/${id}/`),
    approve: (id: number) =>
      apiPostNoBody<LeaveRequest>(`/hr/leave-requests/${id}/approve/`),
    reject: (id: number) =>
      apiPostNoBody<LeaveRequest>(`/hr/leave-requests/${id}/reject/`),
  },
  loans: {
    list: (opts?: { employee?: number | string }) =>
      apiGet<EmployeeLoan[]>(`/hr/employee-loans/${qs({ employee: opts?.employee })}`),
    create: (body: unknown) => apiPost<EmployeeLoan>("/hr/employee-loans/", body),
    update: (id: number, body: unknown) =>
      apiPut<EmployeeLoan>(`/hr/employee-loans/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/employee-loans/${id}/`),
    disburse: (id: number, treasury_account: number) =>
      apiPost<{ treasury_transaction_id: number; installments_created: number; loan: EmployeeLoan }>(
        `/hr/employee-loans/${id}/disburse/`,
        { treasury_account },
      ),
    // إلغاء الصرف: عكس حركة الخزينة وقيدها وإلغاء الأقساط غير المخصومة.
    cancelDisbursement: (id: number) =>
      apiPost<{ loan: EmployeeLoan }>(`/hr/employee-loans/${id}/cancel-disbursement/`, {}),
    // تجميد الخصم من المرتب (الموظف يسددها خارج المرتب).
    freeze: (id: number, body: { reason?: string; frozen_at?: string }) =>
      apiPost<{ loan: EmployeeLoan }>(`/hr/employee-loans/${id}/freeze/`, body),
    // فك التجميد: الخصم يعود من الشهر التالي بأقساط معاد جدولتها.
    unfreeze: (id: number, body: { unfrozen_at?: string }) =>
      apiPost<{ loan: EmployeeLoan }>(`/hr/employee-loans/${id}/unfreeze/`, body),
    // سداد مباشر من الخزينة/البنك: يقفل من رصيد السلفة لا إيرادًا.
    repay: (id: number, body: { treasury_account: number; amount: number; payment_date?: string; notes?: string }) =>
      apiPost<{ repayment: LoanRepayment; treasury_transaction_id: number; loan: EmployeeLoan }>(
        `/hr/employee-loans/${id}/repay/`,
        body,
      ),
    // تعديل القسط الشهري — يسري من الشهر التالي.
    installmentPlan: (id: number, body: { amount: number; effective_from?: string; reason?: string }) =>
      apiPost<{ loan: EmployeeLoan }>(`/hr/employee-loans/${id}/installment-plan/`, body),
    // تعديل قسط دورة واحدة بسقف الرصيد الباقي.
    cycleOverride: (id: number, body: { installment: number; amount: number; reason?: string }) =>
      apiPost<{ loan: EmployeeLoan }>(`/hr/employee-loans/${id}/cycle-override/`, body),
    reverseRepayment: (id: number, repayment: number) =>
      apiPost<{ repayment: LoanRepayment; loan: EmployeeLoan }>(
        `/hr/employee-loans/${id}/reverse-repayment/`,
        { repayment },
      ),
  },
  taxTables: {
    list: () => apiGet<TaxTable[]>("/hr/tax-tables/"),
  },
  taxTableVersions: {
    list: () => apiGet<TaxTableVersion[]>("/hr/tax-table-versions/"),
    create: (body: unknown) => apiPost<TaxTableVersion>("/hr/tax-table-versions/", body),
    update: (id: number, body: unknown) =>
      apiPut<TaxTableVersion>(`/hr/tax-table-versions/${id}/`, body),
  },
  ruleSets: {
    list: (company: number, country?: string) =>
      apiGet<PayrollRuleSet[]>(`/hr/payroll-rule-sets/${qs({ company, country })}`),
    get: (id: number) => apiGet<PayrollRuleSet>(`/hr/payroll-rule-sets/${id}/`),
    create: (body: unknown) => apiPost<PayrollRuleSet>("/hr/payroll-rule-sets/", body),
    update: (id: number, body: unknown) =>
      apiPut<PayrollRuleSet>(`/hr/payroll-rule-sets/${id}/`, body),
    remove: (id: number) => apiDelete(`/hr/payroll-rule-sets/${id}/`),
  },
  cycles: {
    list: (company: number) =>
      apiGet<PayrollCycle[]>(`/hr/payroll-cycles/${qs({ company })}`),
    get: (id: number) => apiGet<PayrollCycle>(`/hr/payroll-cycles/${id}/`),
    create: (body: unknown) => apiPost<PayrollCycle>("/hr/payroll-cycles/", body),
    remove: (id: number) => apiDelete(`/hr/payroll-cycles/${id}/`),
    calculate: (id: number, confirmCarriedForwardInsurance = false) =>
      confirmCarriedForwardInsurance
        ? apiPost<PayrollCycle>(`/hr/payroll-cycles/${id}/calculate/`, {
            confirm_carried_forward_insurance: true,
          })
        : apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/calculate/`),
    preview: (id: number) =>
      apiPostNoBody<PayrollPreview>(`/hr/payroll-cycles/${id}/preview/`),
    sendToReview: (id: number) =>
      apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/send_to_review/`),
    approve: (id: number) =>
      apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/approve/`),
    post: (id: number) =>
      apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/post/`),
    // صرف جزئي: المبلغ والتاريخ اختياريان — الفاضي = صرف المتبقي بتاريخ الدورة.
    pay: (id: number, treasury_account: number, amount?: number | null, payment_date?: string | null) =>
      apiPost<PayrollCycle>(`/hr/payroll-cycles/${id}/pay/`, {
        treasury_account,
        amount: amount ?? null,
        payment_date: payment_date || null,
      }),
    paymentStatus: (id: number) =>
      apiGet<{
        cycle: number;
        status: string;
        due: string;
        paid: string;
        remaining: string;
        payments: {
          id: number;
          amount: string;
          payment_date: string;
          treasury_account: number;
          reversed: boolean;
        }[];
      }>(`/hr/payroll-cycles/${id}/payment-status/`),
    reversePayment: (id: number) =>
      apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/reverse_payment/`),
    reversePosting: (id: number) =>
      apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/reverse_posting/`),
    // إرجاع لمسودة: مسموح بلا صرف (حتى لو مرحّلة)، ومرفوض بعد الصرف.
    revertToDraft: (id: number) =>
      apiPostNoBody<PayrollCycle>(`/hr/payroll-cycles/${id}/revert-to-draft/`),
    payslips: (id: number, employee?: number) =>
      apiGet<PayslipsPayload>(
        `/hr/payroll-cycles/${id}/payslips/${employee ? `?employee=${employee}` : ""}`,
      ),
    payslipPrintUrl: (id: number, employee?: number) =>
      apiUrl(`/hr/payroll-cycles/${id}/payslips/print/${employee ? `?employee=${employee}` : ""}`),
    bankPreview: (id: number) =>
      apiGet<BankTransferPreview>(`/hr/payroll-cycles/${id}/bank-file/?file=json`),
    bankFile: (id: number, file: "xlsx" | "csv") =>
      apiDownload(`/hr/payroll-cycles/${id}/bank-file/?file=${file}`, `bank-transfer-${id}.${file}`),
  },
  settlements: {
    list: (company: number) =>
      apiGet<PayrollLiabilitySettlement[]>(
        `/hr/payroll-liability-settlements/${qs({ company })}`,
      ),
    availableBalance: () =>
      apiGet<LiabilityBalance>("/hr/payroll-liability-settlements/available-balance/"),
    // مستحق الجهة لكل حساب على حدة (2110/2210) — سقف سداد الجهة.
    entityDues: () =>
      apiGet<EntityDues>("/hr/payroll-liability-settlements/dues/"),
    create: (body: unknown) =>
      apiPost<PayrollLiabilitySettlement>("/hr/payroll-liability-settlements/", body),
    remove: (id: number) => apiDelete(`/hr/payroll-liability-settlements/${id}/`),
    reverse: (id: number) =>
      apiPostNoBody<PayrollLiabilitySettlement>(
        `/hr/payroll-liability-settlements/${id}/reverse/`,
      ),
  },
  insuranceSettlements: {
    list: (company: number) =>
      apiGet<InsuranceSettlement[]>(`/hr/insurance-settlements/${qs({ company })}`),
    authorities: (company: number) =>
      apiGet<InsuranceAuthority[]>(`/hr/insurance-authorities/${qs({ company })}`),
    preview: (periodKey: string, authority?: number) =>
      apiGet<InsuranceSettlementPreview>(
        `/hr/insurance-settlements/preview/${qs({ period_key: periodKey, authority })}`,
      ),
    dues: () => apiGet<InsuranceDues>("/hr/insurance-settlements/dues/"),
    create: (body: unknown) => apiPost<InsuranceSettlement>("/hr/insurance-settlements/", body),
    pay: (id: number, body: unknown) =>
      apiPost<InsuranceSettlement>(`/hr/insurance-settlements/${id}/pay/`, body),
    cancel: (id: number, reason: string) =>
      apiPost<InsuranceSettlement>(`/hr/insurance-settlements/${id}/cancel/`, { reason }),
  },
};

export function companyIdOf(user: User | null | undefined): number | null {
  if (!user || user.company == null) return null;
  if (typeof user.company === "number") return user.company;
  return user.company.id ?? null;
}

export function fmtMoney(n: number | string | null | undefined): string {
  const v = typeof n === "string" ? parseFloat(n) : n;
  if (v == null || Number.isNaN(v)) return "0.00";
  // الأرقام السالبة بين قوسين — عُرف القوائم المالية والمراجعة
  // (2,080.00) بدل ‎-2,080.00 أو شرطة في الآخر.
  const body = Math.abs(v).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return v < 0 ? `(${body})` : body;
}

export function fmtDate(d: string | null | undefined): string {
  return d ?? "—";
}

// ---------- Contracting (Phase 4) ----------

export interface ContractingProject {
  id: number;
  company?: number;
  branch?: number | null;
  branch_name?: string | null;
  name: string;
  client?: number | null;
  client_name?: string;
  location?: string;
  start_date?: string | null;
  end_date?: string | null;
  budget: number;
  status?: string;
}

export interface ContractingContract {
  id: number;
  company?: number;
  project: number;
  project_name?: string;
  number: string;
  display_number?: string;
  title: string;
  amount: number;
  retention_rate: number;
  start_date?: string | null;
  end_date?: string | null;
  status?: string;
}

export interface BoqItem {
  id: number;
  company?: number;
  project: number;
  code: string;
  description: string;
  unit: string;
  quantity: number;
  unit_price: number;
  total?: number;
}

export interface Subcontractor {
  id: number;
  company?: number;
  supplier?: number | null;
  supplier_name?: string;
  name: string;
  phone?: string;
  specialty?: string;
  tax_number?: string;
  is_active?: boolean;
}

export interface SubcontractorContractLine {
  id?: number;
  contract?: number;
  boq_item?: number | null;
  boq_code?: string;
  description: string;
  unit: string;
  quantity: number;
  unit_price: number;
  total?: number;
}

export interface SubcontractorCertificate {
  id: number;
  company?: number;
  contract: number;
  contract_number?: string;
  number: string;
  certificate_date: string;
  amount: number | string;
  retention_amount?: number | string;
  notes?: string;
  status: "DRAFT" | "APPROVED";
  journal_entry?: number | null;
  lines?: SubcontractorCertificateLine[];
}

export interface SubcontractorCertificateLine {
  id: number;
  contract_line?: number | null;
  contract_line_description?: string;
  description?: string;
  quantity: number | string;
  unit_price: number | string;
  amount?: number | string;
}

export interface SubcontractorContract {
  id: number;
  company?: number;
  subcontractor: number;
  subcontractor_name?: string;
  project: number;
  project_name?: string;
  number: string;
  display_number?: string;
  title: string;
  amount: number;
  retention_rate: number;
  start_date?: string | null;
  end_date?: string | null;
  status?: string;
  lines?: SubcontractorContractLine[];
  outstanding?: number | string;
}

export interface SubcontractorRetentionRelease {
  id: number;
  company?: number;
  branch?: number;
  contract: number;
  contract_number?: string;
  subcontractor_name?: string;
  treasury_account: number;
  treasury_transaction?: number | null;
  number?: string;
  release_date: string;
  amount: string | number;
  retention_held?: string | number;
  notes?: string;
  created_at?: string;
  /** قيد إفراج المحتجز. */
  journal_entry?: number | null;
  journal_number?: string | null;
}

export interface SubcontractorPayment {
  id: number;
  company?: number;
  branch: number;
  contract: number;
  contract_number?: string;
  subcontractor_name?: string;
  treasury_account: number;
  number?: string;
  payment_date: string;
  amount: number;
  retention_held: number;
  certified_amount?: number;
  notes?: string;
  status?: string;
  /** قيد الدفعة (بمصدره فى اليومية) — يُفتح من كارت القيد. */
  journal_entry?: number | null;
  journal_number?: string | null;
}

export interface BillingLine {
  id?: number;
  billing?: number;
  boq_item: number;
  boq_code?: string;
  boq_description?: string;
  executed_quantity: number;
  unit_price: number;
  amount?: number;
}

export interface ProgressBilling {
  id: number;
  company?: number;
  project: number;
  project_name?: string;
  contract?: number | null;
  contract_number?: string;
  number: string;
  display_number?: string;
  /** نوع المستخلص: PARTIAL جزئي / FINAL ختامي (إنهاء العقد يشترط ختاميًا معتمدًا). */
  kind?: "PARTIAL" | "FINAL";
  billing_date: string;
  retention_rate: number;
  tax_rate?: number;
  amount: number;
  /** غرامة التأخير المخصومة عند الاعتماد (M-019). */
  late_penalty_amount?: number | string;
  retention_amount: number;
  net_amount: number;
  adjustments_total?: number;
  tax_total?: number;
  applied_adjustments?: ContractingAdjustment[];
  status?: string;
  /** قيد استحقاق المستخلص عند الاعتماد. */
  journal_entry?: number | null;
  lines?: BillingLine[];
  collected?: number | string;
  outstanding?: number | string;
  retention_remaining?: number | string;
}

export interface ContractingAdjustmentItem {
  id: number; customer: number; customer_name?: string; name: string;
  kind: string; calc_type: string; value: number; account: number;
  account_name?: string; tax_rate: number; apply_by_default: boolean;
  is_active: boolean; sort_order: number;
}
export interface ContractingAdjustment {
  id: number; billing: number; item: number; name: string; kind: string;
  amount: number; account: number; account_name?: string; tax_rate: number;
}
export interface BillingCollection {
  id: number;
  company?: number;
  branch: number;
  billing: number;
  billing_number?: string;
  treasury_account: number;
  number?: string;
  display_number?: string;
  collection_date: string;
  amount: number;
  notes?: string;
  status?: string;
}

export interface RetentionRelease {
  id: number;
  company?: number;
  billing: number;
  billing_number?: string;
  release_date: string;
  amount: number;
  status?: string;
}

export interface MaterialIssue {
  id: number;
  company?: number;
  branch: number;
  project: number;
  project_name?: string;
  product: number;
  product_name?: string;
  /** مخزن الصرف (اختياري) — بلا تحديد يُصرف من المخزن الافتراضي للفرع. */
  warehouse?: number | null;
  quantity: number;
  unit_cost?: number;
  total_cost?: number;
  /** المرتجع التراكمي والمتبقي من الصرفية — من الخادم لا محسوبين في الواجهة. */
  returned_quantity?: number;
  remaining_quantity?: number;
  issue_date: string;
  number?: string;
  notes?: string;
  status?: string;
  journal_entry?: number | null;
  journal_number?: string | null;
}

export interface MaterialLoss {
  id: number;
  company?: number;
  branch: number;
  project?: number | null;
  project_name?: string | null;
  product: number;
  product_name?: string;
  quantity: number | string;
  reason: string;
  reason_display?: string;
  loss_date: string;
  unit_cost?: number | string;
  total_cost?: number | string;
  number?: string;
  notes?: string;
  status?: string;
  journal_entry?: number | null;
  journal_number?: string | null;
}

export interface ProjectResourceCost {
  id: number;
  company?: number;
  branch: number;
  project: number;
  project_name?: string;
  kind: string;
  kind_display?: string;
  description: string;
  hours: number | string;
  rate: number | string;
  amount?: number | string;
  cost_date: string;
  cost_center?: number | null;
  treasury_account: number;
  treasury_transaction?: number | null;
  reversal_transaction?: number | null;
  number?: string;
  notes?: string;
  status?: string;
}

export interface MaterialIssueReturn {
  id: number;
  company?: number;
  branch: number;
  material_issue: number;
  material_issue_number?: string;
  project_name?: string;
  product: number;
  product_name?: string;
  quantity: number;
  warehouse: number;
  warehouse_name?: string;
  total_cost?: number;
  return_date: string;
  journal_entry?: number | null;
  journal_number?: string | null;
  number?: string;
  notes?: string;
  status?: string;
}

export interface DirectExpense {
  id: number;
  company?: number;
  branch: number;
  project: number;
  project_name?: string;
  treasury_account: number;
  description: string;
  amount: number;
  expense_date: string;
  number?: string;
  notes?: string;
  status?: string;
}

export interface ProjectCostReport {
  project_id: number;
  project_name: string;
  budget: number;
  contract_value: number;
  revenue: number;
  // سطر الإضافات والخصومات مستقل عن الإيراد — يظهر فقط عند وجود بنود.
  adjustments_additions?: number;
  adjustments_deductions?: number;
  adjustments_net?: number;
  adjusted_revenue?: number;
  profit_after_adjustments?: number;
  adjusted_margin_pct?: number;
  billed_pct: number;
  retention_held: number;
  retention_released: number;
  retention_remaining: number;
  collectible: number;
  collected: number;
  outstanding: number;
  materials_cost: number;
  // CON-8: إتلاف/فاقد المواد على المشروع — سطر مستقل عشان زيادة التكلفة تبان بسببها.
  material_losses_cost?: number;
  direct_expenses: number;
  subcontractor_cost: number;
  total_cost: number;
  gross_profit: number;
  margin_pct: number;
  budget_variance: number;
}

export const contractingApi = {
  projects: {
    list: (company: number) =>
      apiGet<ContractingProject[]>(`/contracting/projects/${qs({ company })}`),
    get: (id: number) => apiGet<ContractingProject>(`/contracting/projects/${id}/`),
    create: (body: unknown) => apiPost<ContractingProject>("/contracting/projects/", body),
    update: (id: number, body: unknown) =>
      apiPut<ContractingProject>(`/contracting/projects/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/projects/${id}/`),
    costReport: (id: number) =>
      apiGet<ProjectCostReport>(`/contracting/projects/${id}/cost_report/`),
  },
  contracts: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<ContractingContract[]>(
        `/contracting/contracts/${qs({ company, project: opts?.project })}`,
      ),
    get: (id: number) => apiGet<ContractingContract>(`/contracting/contracts/${id}/`),
    create: (body: unknown) => apiPost<ContractingContract>("/contracting/contracts/", body),
    update: (id: number, body: unknown) =>
      apiPut<ContractingContract>(`/contracting/contracts/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/contracts/${id}/`),
  },
  boqItems: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<BoqItem[]>(
        `/contracting/boq-items/${qs({ company, project: opts?.project })}`,
      ),
    create: (body: unknown) => apiPost<BoqItem>("/contracting/boq-items/", body),
    update: (id: number, body: unknown) =>
      apiPut<BoqItem>(`/contracting/boq-items/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/boq-items/${id}/`),
  },
  subcontractors: {
    list: (company: number) =>
      apiGet<Subcontractor[]>(`/contracting/subcontractors/${qs({ company })}`),
    create: (body: unknown) => apiPost<Subcontractor>("/contracting/subcontractors/", body),
    update: (id: number, body: unknown) =>
      apiPut<Subcontractor>(`/contracting/subcontractors/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/subcontractors/${id}/`),
  },
  subContracts: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<SubcontractorContract[]>(
        `/contracting/subcontractor-contracts/${qs({ company, project: opts?.project })}`,
      ),
    get: (id: number) =>
      apiGet<SubcontractorContract>(`/contracting/subcontractor-contracts/${id}/`),
    create: (body: unknown) =>
      apiPost<SubcontractorContract>("/contracting/subcontractor-contracts/", body),
    update: (id: number, body: unknown) =>
      apiPut<SubcontractorContract>(`/contracting/subcontractor-contracts/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/subcontractor-contracts/${id}/`),
  },
  subContractLines: {
    list: (contract: number) =>
      apiGet<SubcontractorContractLine[]>(
        `/contracting/subcontractor-contract-lines/${qs({ contract })}`,
      ),
    create: (body: unknown) =>
      apiPost<SubcontractorContractLine>("/contracting/subcontractor-contract-lines/", body),
    update: (id: number, body: unknown) =>
      apiPut<SubcontractorContractLine>(`/contracting/subcontractor-contract-lines/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/subcontractor-contract-lines/${id}/`),
  },
  subPayments: {
    list: (company: number, opts?: { contract?: number }) =>
      apiGet<SubcontractorPayment[]>(
        `/contracting/subcontractor-payments/${qs({ company, contract: opts?.contract })}`,
      ),
    create: (body: unknown) =>
      apiPost<SubcontractorPayment>("/contracting/subcontractor-payments/", body),
    reverse: (id: number) =>
      apiPostNoBody<SubcontractorPayment>(`/contracting/subcontractor-payments/${id}/reverse/`),
  },
  subRetentionReleases: {
    list: (company: number, opts?: { contract?: number }) =>
      apiGet<SubcontractorRetentionRelease[]>(
        `/contracting/subcontractor-retention-releases/${qs({ company, contract: opts?.contract })}`,
      ),
    create: (body: unknown) =>
      apiPost<SubcontractorRetentionRelease>(
        "/contracting/subcontractor-retention-releases/",
        body,
      ),
  },
  certificates: {
    list: (company: number, opts?: { contract?: number }) =>
      apiGet<SubcontractorCertificate[]>(
        `/contracting/subcontractor-certificates/${qs({ company, contract: opts?.contract })}`,
      ),
    create: (body: unknown) =>
      apiPost<SubcontractorCertificate>("/contracting/subcontractor-certificates/", body),
    approve: (id: number) =>
      apiPostNoBody<SubcontractorCertificate>(
        `/contracting/subcontractor-certificates/${id}/approve/`,
      ),
  },
  billings: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<ProgressBilling[]>(
        `/contracting/billings/${qs({ company, project: opts?.project })}`,
      ),
    get: (id: number) => apiGet<ProgressBilling>(`/contracting/billings/${id}/`),
    create: (body: unknown) => apiPost<ProgressBilling>("/contracting/billings/", body),
    update: (id: number, body: unknown) =>
      apiPut<ProgressBilling>(`/contracting/billings/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/billings/${id}/`),
    submit: (id: number) =>
      apiPostNoBody<ProgressBilling>(`/contracting/billings/${id}/submit/`),
    approve: (id: number) =>
      apiPostNoBody<ProgressBilling>(`/contracting/billings/${id}/approve/`),
    reverse: (id: number) =>
      apiPostNoBody<ProgressBilling>(`/contracting/billings/${id}/reverse/`),
    collect: (id: number, body: {
      branch: number; treasury_account: number; collection_date: string;
      amount: number; notes?: string;
    }) => apiPost<BillingCollection>(`/contracting/billings/${id}/collect/`, body),
    release: (id: number, body: { amount: number; release_date?: string }) =>
      apiPost<RetentionRelease>(`/contracting/billings/${id}/release/`, body),
  },
  billingLines: {
    list: (billing: number) =>
      apiGet<BillingLine[]>(`/contracting/billing-lines/${qs({ billing })}`),
    create: (body: unknown) => apiPost<BillingLine>("/contracting/billing-lines/", body),
    update: (id: number, body: unknown) =>
      apiPut<BillingLine>(`/contracting/billing-lines/${id}/`, body),
    remove: (id: number) => apiDelete(`/contracting/billing-lines/${id}/`),
  },
  billingCollections: {
    list: (company: number, opts?: { billing?: number }) =>
      apiGet<BillingCollection[]>(
        `/contracting/billing-collections/${qs({ company, billing: opts?.billing })}`,
      ),
    create: (body: unknown) =>
      apiPost<BillingCollection>("/contracting/billing-collections/", body),
    reverse: (id: number) =>
      apiPostNoBody<BillingCollection>(`/contracting/billing-collections/${id}/reverse/`),
  },
  retentionReleases: {
    list: (company: number, opts?: { billing?: number }) =>
      apiGet<RetentionRelease[]>(
        `/contracting/retention-releases/${qs({ company, billing: opts?.billing })}`,
      ),
    reverse: (id: number) =>
      apiPostNoBody<RetentionRelease>(`/contracting/retention-releases/${id}/reverse/`),
  },
  materialIssues: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<MaterialIssue[]>(
        `/contracting/material-issues/${qs({ company, project: opts?.project })}`,
      ),
    create: (body: unknown) => apiPost<MaterialIssue>("/contracting/material-issues/", body),
    remove: (id: number) => apiDelete(`/contracting/material-issues/${id}/`),
    post: (id: number) =>
      apiPostNoBody<MaterialIssue>(`/contracting/material-issues/${id}/post/`),
    reverse: (id: number) =>
      apiPostNoBody<MaterialIssue>(`/contracting/material-issues/${id}/reverse/`),
    partialReturn: (id: number, body: unknown) =>
      apiPost<MaterialIssueReturn & { remaining_quantity: string; returned_quantity: string }>(
        `/contracting/material-issues/${id}/partial-return/`,
        body,
      ),
  },
  materialLosses: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<MaterialLoss[]>(`/contracting/material-losses/${qs({ company, project: opts?.project })}`),
    create: (body: unknown) => apiPost<MaterialLoss>("/contracting/material-losses/", body),
    remove: (id: number) => apiDelete(`/contracting/material-losses/${id}/`),
    post: (id: number) => apiPostNoBody<MaterialLoss>(`/contracting/material-losses/${id}/post/`),
    reverse: (id: number) => apiPostNoBody<MaterialLoss>(`/contracting/material-losses/${id}/reverse/`),
  },
  resourceCosts: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<ProjectResourceCost[]>(
        `/contracting/project-resource-costs/${qs({ company, project: opts?.project })}`,
      ),
    create: (body: unknown) => apiPost<ProjectResourceCost>("/contracting/project-resource-costs/", body),
    remove: (id: number) => apiDelete(`/contracting/project-resource-costs/${id}/`),
    post: (id: number) =>
      apiPostNoBody<ProjectResourceCost>(`/contracting/project-resource-costs/${id}/post/`),
    reverse: (id: number) =>
      apiPostNoBody<ProjectResourceCost>(`/contracting/project-resource-costs/${id}/reverse/`),
  },
  materialIssueReturns: {
    list: (company: number, opts?: { material_issue?: number }) =>
      apiGet<MaterialIssueReturn[]>(
        `/contracting/material-issue-returns/${qs({ company, material_issue: opts?.material_issue })}`,
      ),
    reverse: (id: number) =>
      apiPostNoBody<MaterialIssueReturn>(`/contracting/material-issue-returns/${id}/reverse/`),
  },
  directExpenses: {
    list: (company: number, opts?: { project?: number }) =>
      apiGet<DirectExpense[]>(
        `/contracting/direct-expenses/${qs({ company, project: opts?.project })}`,
      ),
    create: (body: unknown) => apiPost<DirectExpense>("/contracting/direct-expenses/", body),
    reverse: (id: number) =>
      apiPostNoBody<DirectExpense>(`/contracting/direct-expenses/${id}/reverse/`),
  },
};

// ---------- Fixed Assets (Phase 5) ----------

export interface AssetCategory {
  id: number;
  code: string;
  name_ar: string;
  /** شجرة التصنيفات: الفئة الأعلى (null للجذر). */
  parent?: number | null;
  /** مسار الشجرة كاملًا: «سيارات / سيارات ركوب». */
  path_label?: string;
  /** فيها فئات فرعية ⇒ تجميع فقط، ما تختارش كأصل. */
  has_children?: boolean;
  /** حسابات موروثة من فئة أعلى: {الحقل: {code, name_ar, from_name}}. */
  inherited_accounts?: Record<string, { account: number; code: string; name_ar: string; from_name: string }>;
  is_active?: boolean;
  /** حسابات الفئة الخمسة — الأصل يرثها وقت الإنشاء. */
  asset_account?: number | null;
  accumulated_depreciation_account?: number | null;
  depreciation_expense_account?: number | null;
  disposal_gain_account?: number | null;
  disposal_loss_account?: number | null;
  missing_accounts?: string[];
  /** نتيجة مزامنة حسابات الفئة على أصولها بعد الحفظ. */
  accounts_sync?: { updated: number; skipped: number; total: number } | null;
}

export interface AssetComponent {
  id: number;
  asset: number;
  code: string;
  name_ar: string;
  original_cost: number;
  salvage_value: number;
  useful_life_months: number;
  depreciation_start_date?: string | null;
  status: string;
  disposed_at?: string | null;
  accumulated_depreciation?: number;
  net_book_value?: number;
}

export interface Asset {
  id: number;
  branch: number;
  branch_name?: string;
  category: number;
  category_name?: string;
  code: string;
  name_ar: string;
  description?: string;
  location?: string;
  custodian?: string;
  serial_number?: string;
  acquisition_date: string;
  depreciation_start_date: string;
  base_cost: number;
  original_cost: number;
  salvage_value: number;
  useful_life_months: number;
  depreciation_method: string;
  declining_rate?: number | string;
  total_units?: number | string | null;
  insurance_company?: string;
  insurance_policy_no?: string;
  insurance_expiry?: string | null;
  acquisition_source: string;
  acquisition_journal?: number | null;
  status: string;
  disposed_at?: string | null;
  disposal_proceeds?: number | null;
  is_acquired: boolean;
  accumulated_depreciation: number;
  net_book_value: number;
  monthly_amount: number;
  /** حسابات الأصل الخمسة: موروثة من الفئة أو مخصصة على الأصل نفسه. */
  asset_account?: number | null;
  accumulated_depreciation_account?: number | null;
  depreciation_expense_account?: number | null;
  disposal_gain_account?: number | null;
  disposal_loss_account?: number | null;
  /** MANUAL = اختارها المستخدم على الأصل، CATEGORY = موروثة من الفئة. */
  accounts_source?: string;
  components?: AssetComponent[];
}

export interface AssetAdjustment {
  id: number;
  asset: number;
  component?: number | null;
  kind: string;
  kind_label?: string;
  event_date: string;
  amount: number | string;
  new_book_value?: number | string | null;
  journal_number?: string | null;
}

export interface AssetCountLine {
  id: number;
  count: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  found: boolean;
  notes?: string;
}

export interface AssetCount {
  id: number;
  company?: number;
  count_date: string;
  status: string;
  notes?: string;
  lines: AssetCountLine[];
  missing_count?: number;
}

export interface AssetDepreciation {
  id: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  component?: number | null;
  component_code?: string | null;
  period_date: string;
  amount: number;
  is_partial: boolean;
  journal_entry?: number | null;
  journal_number?: string;
}

export interface AssetDisposal {
  id: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  component?: number | null;
  component_code?: string | null;
  disposal_date: string;
  proceeds: number;
  accumulated_depreciation: number;
  net_book_value: number;
  gain: number;
  loss: number;
  journal_entry?: number | null;
  journal_number?: string;
  reversal_journal?: number | null;
  reversed_at?: string | null;
}

export interface AssetReplacement {
  id: number;
  asset: number;
  asset_code?: string;
  old_component: number;
  old_component_code?: string;
  new_component: number;
  new_component_code?: string;
  replacement_date: string;
  new_cost: number;
  valuation_amount?: number | null;
  is_warranty: boolean;
  purchase_source: string;
  supplier_invoice?: number | null;
  purchase_journal_number?: string | null;
  retirement_journal_number?: string | null;
  status?: string;
  reversed_at?: string | null;
}

export interface DepreciationRunResult {
  year: number;
  month: number;
  period_end: string;
  assets_posted: number;
  assets_skipped: number;
  total_amount: string;
  posted: { asset: string; name: string; amount: string; journal: string | null }[];
  skipped: { asset: string; name: string; reason: string }[];
  errors: { asset: string; error: string }[];
}

export interface AssetScheduleUnit {
  component: number | null;
  component_code: string | null;
  component_name: string;
  cost: string;
  salvage_value: string;
  useful_life_months: number;
  monthly_amount: string;
  accumulated: string;
  remaining_depreciable: string;
  net_book_value: string;
  projection: { period: string; amount: string }[];
}

export interface AssetSchedule {
  asset: string;
  asset_name: string;
  status: string;
  as_of: string;
  units: AssetScheduleUnit[];
  totals: Record<string, string>;
}

export interface RegisterReport {
  rows: {
    id: number;
    code: string;
    name: string;
    category: string;
    branch: string;
    acquisition_date: string;
    original_cost: string;
    accumulated: string;
    net_book_value: string;
    status: string;
    is_acquired: boolean;
  }[];
  totals: Record<string, string>;
}

export const assetsApi = {
  categories: {
    list: (company: number) =>
      apiGet<AssetCategory[]>(`/assets/categories/${qs({ company })}`),
  },
  assets: {
    list: (company: number) =>
      apiGet<Asset[]>(`/assets/assets/${qs({ company })}`),
    get: (id: number) => apiGet<Asset>(`/assets/assets/${id}/`),
    create: (body: unknown) => apiPost<Asset>("/assets/assets/", body),
    update: (id: number, body: unknown) => apiPatch<Asset>(`/assets/assets/${id}/`, body),
    remove: (id: number) => apiDelete(`/assets/assets/${id}/`),
    acquireCash: (id: number, body: { treasury_account: number }) =>
      apiPost<Asset>(`/assets/assets/${id}/acquire_cash/`, body),
    acquireInvoice: (
      id: number,
      body: {
        supplier: number;
        amount: number;
        // نسبة الضريبة المئوية: المبلغ أعلاه إجمالي الفاتورة شاملها.
        tax_rate?: number | null;
        invoice_date?: string;
        invoice_number?: string;
      },
    ) => apiPost<{ invoice: number; number: string }>(
      `/assets/assets/${id}/acquire_invoice/`,
      body,
    ),
    // إلغاء اقتناء نقدي: عكس حركة الخزينة وقيدها ووسم الأصل ملغى.
    cancelAcquisition: (id: number) =>
      apiPost<Asset>(`/assets/assets/${id}/cancel-acquisition/`, {}),
    dispose: (
      id: number,
      body: {
        disposal_date: string;
        proceeds: number;
        treasury_account?: number | null;
      },
    ) => apiPost<AssetDisposal>(`/assets/assets/${id}/dispose/`, body),
    disposeComponent: (
      id: number,
      body: {
        component: number;
        disposal_date: string;
        proceeds: number;
        treasury_account?: number | null;
      },
    ) =>
      apiPost<AssetDisposal>(
        `/assets/assets/${id}/dispose_component/`,
        body,
      ),
    replaceComponent: (id: number, body: unknown) =>
      apiPost<AssetReplacement>(
        `/assets/assets/${id}/replace_component/`,
        body,
      ),
    schedule: (id: number) =>
      apiGet<AssetSchedule>(`/assets/assets/${id}/schedule/`),
    recordProduction: (id: number, body: unknown) =>
      apiPost(`/assets/assets/${id}/record_production/`, body),
    impair: (id: number, body: unknown) =>
      apiPost<AssetAdjustment>(`/assets/assets/${id}/impair/`, body),
    revalue: (id: number, body: unknown) =>
      apiPost<AssetAdjustment>(`/assets/assets/${id}/revalue/`, body),
  },
  adjustments: {
    list: (company: number, opts?: { asset?: number }) =>
      apiGet<AssetAdjustment[]>(
        `/assets/adjustments/${qs({ company, asset: opts?.asset })}`,
      ),
  },
  counts: {
    list: (company: number) =>
      apiGet<AssetCount[]>(`/assets/counts/${qs({ company })}`),
    create: (body: unknown) => apiPost<AssetCount>("/assets/counts/", body),
    complete: (id: number) =>
      apiPost(`/assets/counts/${id}/complete/`, {}),
    markLine: (countId: number, lineId: number, body: unknown) =>
      apiPost<AssetCountLine>(
        `/assets/counts/${countId}/lines/${lineId}/mark/`,
        body,
      ),
  },
  components: {
    list: (asset: number) =>
      apiGet<AssetComponent[]>(`/assets/components/${qs({ asset })}`),
    create: (body: unknown) => apiPost<AssetComponent>("/assets/components/", body),
  },
  depreciations: {
    list: (company: number, opts?: { asset?: number; periodFrom?: string; periodTo?: string }) =>
      apiGet<AssetDepreciation[]>(
        `/assets/depreciations/${qs({
          company,
          asset: opts?.asset,
          period_from: opts?.periodFrom,
          period_to: opts?.periodTo,
        })}`,
      ),
  },
  disposals: {
    list: (company: number) =>
      apiGet<AssetDisposal[]>(`/assets/disposals/${qs({ company })}`),
    reverse: (id: number) =>
      apiPost<AssetDisposal>(`/assets/disposals/${id}/reverse/`, {}),
  },
  replacements: {
    list: (company: number) =>
      apiGet<AssetReplacement[]>(`/assets/replacements/${qs({ company })}`),
    reverse: (id: number) =>
      apiPost<AssetReplacement>(`/assets/replacements/${id}/reverse/`, {}),
  },
  runDepreciation: (body: { year: number; month: number }) =>
    apiPost<DepreciationRunResult>("/assets/depreciation-runs/", body),
  registerReport: (company: number) =>
    apiGet<RegisterReport>(`/assets/reports/register/${qs({ company })}`),
};

// ---------- Medical (Phase 6) ----------

export interface MedicalPatient {
  id: number;
  name: string;
  phone?: string;
  age?: number | null;
  gender: string;
  address?: string;
  date_of_birth?: string | null;
  national_id?: string;
  blood_type?: string;
  chronic_conditions?: string;
  allergies?: string;
  insurance_company?: string;
  insurance_policy_number?: string;
  insurance_coverage_pct?: number | string;
  emergency_contact_name?: string;
  emergency_contact_phone?: string;
}

export interface MedicalAppointment {
  id: number;
  patient: number;
  patient_name?: string;
  doctor: number;
  doctor_name?: string;
  department?: number | null;
  appointment_date: string;
  duration_minutes: number;
  status: string;
  notes?: string;
}

export interface MedicalVisit {
  id: number;
  branch: number;
  number?: string;
  patient: number;
  patient_name?: string;
  appointment?: number | null;
  doctor: number;
  doctor_name?: string;
  visit_date: string;
  diagnosis_code?: string;
  diagnosis?: string;
  temperature?: number | string | null;
  pulse?: number | null;
  blood_pressure?: string;
  weight_kg?: number | string | null;
  notes?: string;
  status: string;
  has_invoice?: boolean;
}

export interface PrescriptionLine {
  id: number;
  prescription?: number;
  product?: number | null;
  product_name?: string;
  medicine_name: string;
  dosage?: string;
  duration?: string;
  quantity: number | string;
  unit_cost?: number | string;
  total_cost?: number | string;
  dispensed?: boolean;
  external?: boolean;
  /** تشغيلات صُرفت بلا طبقات تكلفة — تُعرض كتحذير على البند. */
  batch_layers_missing?: {
    line: number;
    medicine_name: string;
    batch_id: number;
    batch_number: string;
    quantity: string;
  }[];
  has_missing_batch_layers?: boolean;
}

export interface Prescription {
  id: number;
  visit: number;
  visit_number?: string;
  status: string;
  notes?: string;
  lines?: PrescriptionLine[];
  /** قيد صرف الروشتة (prescription_dispense). */
  journal_entry?: number | null;
  journal_number?: string | null;
}

export interface LabOrder {
  id: number;
  visit: number;
  visit_number?: string;
  kind: string;
  test_name: string;
  price: number | string;
  status: string;
  result_text?: string;
  attachment_ref?: string;
}

export interface VisitInvoiceLine {
  id: number;
  kind: string;
  description: string;
  amount: number | string;
  lab_order?: number | null;
  prescription_line?: number | null;
}

export interface VisitInvoice {
  id: number;
  branch: number;
  visit: number;
  visit_number?: string;
  patient_name?: string;
  number?: string;
  invoice_date: string;
  examination_fee: number | string;
  insurance_coverage_pct?: number | string;
  adjustments_total?: number | string;
  tax_total?: number | string;
  adjustments_detail?: { id: number; item: number; name: string; kind: string; amount: number | string; account_name?: string; tax_rate: number | string }[];
  total_amount: number | string;
  patient_share: number | string;
  insurance_share: number | string;
  journal_entry?: number | null;
  status: string;
  notes?: string;
  /** L-029: المطالبة التأمينية المرتبطة — يرسلها الخادم (VisitInvoiceSerializer). */
  claim_id?: number | null;
  claim_status?: string | null;
  claim_number?: string | null;
  lines?: VisitInvoiceLine[];
}

export interface VisitPayment {
  id: number;
  branch: number;
  invoice: number;
  invoice_number?: string;
  treasury_account: number;
  kind: string;
  payment_date: string;
  amount: number | string;
  status: string;
  notes?: string;
}

export interface InsuranceClaim {
  id: number;
  invoice: number;
  invoice_number?: string;
  patient_name?: string;
  number?: string;
  insurance_company?: string;
  policy_number?: string;
  claimed_amount: number | string;
  approved_amount?: number | string | null;
  status: string;
  submitted_date?: string | null;
  decision_date?: string | null;
  decision_notes?: string;
  /** قيد المطالبة (إثبات الاستحقاق أو رفضه). */
  journal_entry?: number | null;
}

export const medicalApi = {
  patients: {
    list: (company: number) =>
      apiGet<MedicalPatient[]>(`/medical/patients/${qs({ company })}`),
    get: (id: number) => apiGet<MedicalPatient>(`/medical/patients/${id}/`),
    create: (body: unknown) => apiPost<MedicalPatient>("/medical/patients/", body),
    update: (id: number, body: unknown) =>
      apiPut<MedicalPatient>(`/medical/patients/${id}/`, body),
    remove: (id: number) => apiDelete(`/medical/patients/${id}/`),
  },
  appointments: {
    list: (company: number) =>
      apiGet<MedicalAppointment[]>(`/medical/appointments/${qs({ company })}`),
    get: (id: number) => apiGet<MedicalAppointment>(`/medical/appointments/${id}/`),
    create: (body: unknown) => apiPost<MedicalAppointment>("/medical/appointments/", body),
    update: (id: number, body: unknown) =>
      apiPut<MedicalAppointment>(`/medical/appointments/${id}/`, body),
    remove: (id: number) => apiDelete(`/medical/appointments/${id}/`),
    confirm: (id: number) =>
      apiPostNoBody<MedicalAppointment>(`/medical/appointments/${id}/confirm/`),
    cancel: (id: number) =>
      apiPostNoBody<MedicalAppointment>(`/medical/appointments/${id}/cancel/`),
    noShow: (id: number) =>
      apiPostNoBody<MedicalAppointment>(`/medical/appointments/${id}/no_show/`),
  },
  visits: {
    list: (company: number) =>
      apiGet<MedicalVisit[]>(`/medical/visits/${qs({ company })}`),
    get: (id: number) => apiGet<MedicalVisit>(`/medical/visits/${id}/`),
    create: (body: unknown) => apiPost<MedicalVisit>("/medical/visits/", body),
    update: (id: number, body: unknown) =>
      apiPut<MedicalVisit>(`/medical/visits/${id}/`, body),
    remove: (id: number) => apiDelete(`/medical/visits/${id}/`),
    cancel: (id: number) =>
      apiPostNoBody<MedicalVisit>(`/medical/visits/${id}/cancel/`),
    createInvoice: (id: number, body: unknown) =>
      apiPost<VisitInvoice>(`/medical/visits/${id}/create_invoice/`, body),
  },
  prescriptions: {
    list: (company: number, opts?: { flagged?: boolean }) =>
      apiGet<Prescription[]>(
        `/medical/prescriptions/${qs({ company, flagged: opts?.flagged ? 1 : undefined })}`,
      ),
    get: (id: number) => apiGet<Prescription>(`/medical/prescriptions/${id}/`),
    create: (body: unknown) => apiPost<Prescription>("/medical/prescriptions/", body),
    remove: (id: number) => apiDelete(`/medical/prescriptions/${id}/`),
    /** تحذير قبل الصرف: تشغيلات بلا طبقات تكلفة في هذه الروشتة. */
    dispensePrecheck: (id: number) =>
      apiGet<{ requires_confirmation: boolean; batches: PrescriptionLine["batch_layers_missing"] }>(
        `/medical/prescriptions/${id}/dispense_precheck/`,
      ),
    /** صرف: بلا تأكيد يرد الخادم 409 لو فيه تشغيلة بلا طبقات. */
    dispense: (id: number, opts?: { confirmMissingBatchLayers?: boolean }) =>
      opts?.confirmMissingBatchLayers
        ? apiPost<Prescription>(`/medical/prescriptions/${id}/dispense/`, {
            confirm_missing_batch_layers: true,
          })
        : apiPostNoBody<Prescription>(`/medical/prescriptions/${id}/dispense/`),
    /** عدّاد: روشتات فيها صرف بتشغيلة معلّمة. */
    flaggedCount: (company: number) =>
      apiGet<{ count: number }>(`/medical/prescriptions/flagged_count/${qs({ company })}`),
  },
  prescriptionLines: {
    create: (body: unknown) =>
      apiPost<PrescriptionLine>("/medical/prescription-lines/", body),
    remove: (id: number) => apiDelete(`/medical/prescription-lines/${id}/`),
  },
  labOrders: {
    list: (company: number) =>
      apiGet<LabOrder[]>(`/medical/lab-orders/${qs({ company })}`),
    create: (body: unknown) => apiPost<LabOrder>("/medical/lab-orders/", body),
    remove: (id: number) => apiDelete(`/medical/lab-orders/${id}/`),
    recordResult: (id: number, body: unknown) =>
      apiPost<LabOrder>(`/medical/lab-orders/${id}/record_result/`, body),
    cancel: (id: number) =>
      apiPostNoBody<LabOrder>(`/medical/lab-orders/${id}/cancel/`),
  },
  invoices: {
    list: (company: number) =>
      apiGet<VisitInvoice[]>(`/medical/visit-invoices/${qs({ company })}`),
    get: (id: number) => apiGet<VisitInvoice>(`/medical/visit-invoices/${id}/`),
    remove: (id: number) => apiDelete(`/medical/visit-invoices/${id}/`),
    post: (id: number) =>
      apiPostNoBody<VisitInvoice>(`/medical/visit-invoices/${id}/post/`),
    reverse: (id: number) =>
      apiPostNoBody<VisitInvoice>(`/medical/visit-invoices/${id}/reverse/`),
    collect: (id: number, body: unknown) =>
      apiPost<VisitPayment>(`/medical/visit-invoices/${id}/collect/`, body),
    submitClaim: (id: number) =>
      apiPostNoBody<InsuranceClaim>(`/medical/visit-invoices/${id}/submit_claim/`),
  },
  payments: {
    list: (company: number) =>
      apiGet<VisitPayment[]>(`/medical/visit-payments/${qs({ company })}`),
    reverse: (id: number) =>
      apiPostNoBody<VisitPayment>(`/medical/visit-payments/${id}/reverse/`),
  },
  claims: {
    list: (company: number) =>
      apiGet<InsuranceClaim[]>(`/medical/insurance-claims/${qs({ company })}`),
    get: (id: number) => apiGet<InsuranceClaim>(`/medical/insurance-claims/${id}/`),
    decide: (id: number, body: unknown) =>
      apiPost<InsuranceClaim>(`/medical/insurance-claims/${id}/decide/`, body),
  },
  // بند ٥١ — الباقات والسلف ومخصص المطالبات والأطباء.
  packages: {
    list: (company: number, opts?: { activeOnly?: boolean }) =>
      apiGet<MedicalPackage[]>(
        `/medical/packages/${qs({ company, is_active: opts?.activeOnly ? 1 : undefined })}`,
      ),
    create: (body: unknown) => apiPost<MedicalPackage>("/medical/packages/", body),
    update: (id: number, body: unknown) =>
      apiPut<MedicalPackage>(`/medical/packages/${id}/`, body),
    remove: (id: number) => apiDelete(`/medical/packages/${id}/`),
  },
  patientPackages: {
    list: (company: number, opts?: { patient?: number; status?: string }) =>
      apiGet<PatientPackage[]>(
        `/medical/patient-packages/${qs({ company, patient: opts?.patient, status: opts?.status })}`,
      ),
    sell: (body: unknown) => apiPost<PatientPackage>("/medical/patient-packages/", body),
    reverse: (id: number, reason: string) =>
      apiPost<PatientPackage>(`/medical/patient-packages/${id}/reverse/`, { reason }),
    /** تسوية كل الباقات المنتهية بمتبقٍّ حسب سياسة الشركة (idempotent). */
    settleExpired: (body: { as_of?: string } = {}) =>
      apiPost<{ settled: number; ids: number[] }>("/medical/patient-packages/settle-expired-packages/", body),
  },
  patientAdvances: {
    list: (company: number, opts?: { patient?: number; status?: string }) =>
      apiGet<PatientAdvance[]>(
        `/medical/patient-advances/${qs({ company, patient: opts?.patient, status: opts?.status })}`,
      ),
    create: (body: unknown) => apiPost<PatientAdvance>("/medical/patient-advances/", body),
    allocate: (id: number, body: unknown) =>
      apiPost<PatientAdvanceAllocation>(`/medical/patient-advances/${id}/allocate/`, body),
    refund: (id: number, body: unknown) =>
      apiPost<{ id: number; amount: string }>(`/medical/patient-advances/${id}/refund/`, body),
    reverse: (id: number, reason: string) =>
      apiPost<PatientAdvance>(`/medical/patient-advances/${id}/reverse/`, { reason }),
    reverseAllocation: (id: number, allocationId: number) =>
      apiPost<PatientAdvanceAllocation>(
        `/medical/patient-advances/${id}/allocations/${allocationId}/reverse/`,
        {},
      ),
  },
  claimsProvisions: {
    list: (company: number) =>
      apiGet<ClaimsProvision[]>(`/medical/claims-provisions/${qs({ company })}`),
    create: (body: unknown) => apiPost<ClaimsProvision>("/medical/claims-provisions/", body),
  },
  doctors: {
    list: (company: number) => apiGet<MedicalDoctor[]>(`/medical/doctors/${qs({ company })}`),
  },
};

export interface MedicalPackage {
  id: number;
  name: string;
  description?: string;
  visits_included: number;
  price: number | string;
  validity_days?: number | null;
  revenue_account?: number | null;
  revenue_account_code?: string | null;
  is_active: boolean;
}

export interface PatientPackageConsumption {
  id: number;
  sequence: number;
  visit?: number | null;
  invoice?: number | null;
  consumption_date: string;
  amount: number | string;
  reversed: boolean;
}

export interface PatientPackage {
  id: number;
  branch: number;
  patient: number;
  patient_name?: string;
  package: number;
  package_name?: string;
  number: string;
  purchase_date: string;
  price: number | string;
  visits_included: number;
  visits_used: number;
  remaining_visits: number;
  remaining_value: number | string;
  consumed_value: number | string;
  expires_on?: string | null;
  treasury_account: number;
  status: string;
  notes?: string;
  consumptions: PatientPackageConsumption[];
  journal_entry?: number | null;
  journal_number?: string | null;
  /** قيد انتهاء/تسوية الباقة (patient_package_expiry). */
  expiry_journal_entry?: number | null;
  expiry_journal_number?: string | null;
}

export interface PatientAdvanceAllocation {
  id: number;
  advance: number;
  invoice: number;
  invoice_number?: string;
  amount: number | string;
  allocation_date: string;
  origin: string;
  reversed: boolean;
  notes?: string;
  journal_entry?: number | null;
  journal_number?: string | null;
  /** قيد فرق العملة المحقق (patient_advance_allocation_fx). */
  fx_journal_entry?: number | null;
  fx_journal_number?: string | null;
}

export interface PatientAdvance {
  id: number;
  branch: number;
  patient: number;
  patient_name?: string;
  number: string;
  advance_date: string;
  amount: number | string;
  allocated_amount: number | string;
  refunded_amount: number | string;
  remaining_amount: number | string;
  treasury_account: number;
  status: string;
  notes?: string;
  allocations: PatientAdvanceAllocation[];
}

export interface ClaimsProvision {
  id: number;
  as_of_date: string;
  basis_amount: number | string;
  pct: number | string;
  target_amount: number | string;
  posted_amount: number | string;
  notes?: string;
}

export interface MedicalDoctor {
  id: number;
  code: string;
  full_name_ar: string;
  full_name_en?: string;
  is_doctor: boolean;
  medical_specialty?: string;
  consultation_fee?: number | string;
  branch_name?: string;
  department_name?: string;
  phone?: string;
  email?: string;
  status?: string;
  visits_count?: number;
}

export interface CustodySettlementLine {
  id: number;
  settlement: number;
  expense_account: number;
  expense_account_code?: string;
  expense_account_name?: string;
  amount: number;
  receipt_ref: string;
  note?: string;
}

export interface CustodySettlement {
  id: number;
  custody: number;
  employee_name?: string;
  settlement_date: string;
  total_expenses: number;
  covered_expense: number;
  payable_amount: number;
  returned_amount: number;
  /** العجز المحمّل على الموظف (1150) وسببه. */
  shortage_amount: number;
  shortage_reason?: string;
  status: string;
  lines: CustodySettlementLine[];
}

export interface Custody {
  id: number;
  company?: number;
  employee: number;
  employee_name?: string;
  employee_code?: string;
  amount: number;
  purpose: string;
  issue_date: string;
  treasury_account: number;
  treasury_account_name?: string;
  /** حساب الدليل (العهدة) — فارغ = الجذر 1160. */
  ledger_account?: number | null;
  ledger_account_code?: string;
  ledger_account_name?: string;
  status: string;
  expense_journal?: number | null;
  total_expensed: number;
  total_returned: number;
  payable_to_employee: number;
  remaining_balance: number;
  settlements: CustodySettlement[];
}

export interface AccrualPayment {
  id: number;
  accrual: number;
  treasury_account: number;
  amount: number;
  payment_date: string;
  status: string;
}

export interface Accrual {
  id: number;
  company?: number;
  description: string;
  expense_account: number;
  expense_account_code?: string;
  expense_account_name?: string;
  /** حساب الدليل (الالتزام) — فارغ = الجذر 2120. */
  ledger_account?: number | null;
  ledger_account_code?: string;
  ledger_account_name?: string;
  amount: number;
  due_date: string;
  record_date: string;
  status: string;
  /** قيد إثبات الاستحقاق — يفتح كارت القيد بسطوره. */
  record_journal?: number | null;
  paid_amount: number;
  remaining_balance: number;
  payments: AccrualPayment[];
}

export interface Amortization {
  id: number;
  prepayment: number;
  year: number;
  month: number;
  amount: number;
  period_date: string;
  /** قيد إطفاء الشهر — يفتح كارت القيد بسطوره. */
  journal_entry?: number | null;
  status: string;
}

export interface AmortizationScheduleRow {
  year: number;
  month: number;
  period_date: string;
  amount: string;
  amortized: boolean;
}

export interface Prepayment {
  id: number;
  company?: number;
  description: string;
  expense_account: number;
  expense_account_code?: string;
  expense_account_name?: string;
  /** حساب الدليل (الأصل) — فارغ = الجذر 1300. */
  ledger_account?: number | null;
  ledger_account_code?: string;
  ledger_account_name?: string;
  total_amount: number;
  months: number;
  start_month: string;
  record_date: string;
  treasury_account: number;
  status: string;
  monthly_amount: number;
  /** قيمة أول شهر متناسبة بالأيام (M-006) — للعرض فقط؛ القسط المستوي يفضل monthly_amount. */
  first_amount?: string | number;
  amortized_amount: number;
  remaining_balance: number;
  months_amortized: number;
  amortizations: Amortization[];
}

export interface AmortizationRunResult {
  year: number;
  month: number;
  posted: { prepayment: number; amortization: number; amount: string }[];
  skipped: { prepayment: number; reason: string }[];
  errors: { prepayment: number; error: string }[];
}

export const costCentersApi = {
  list: (company: number) =>
    apiGet<CostCenter[]>(`/cost_centers/cost-centers/${qs({ company })}`),
  create: (body: unknown) =>
    apiPost<CostCenter>("/cost_centers/cost-centers/", body),
  update: (id: number, body: unknown) =>
    apiPatch<CostCenter>(`/cost_centers/cost-centers/${id}/`, body),
  remove: (id: number) =>
    apiDelete(`/cost_centers/cost-centers/${id}/`),
};

export const custodyApi = {
  custodies: {
    list: (company: number, opts?: { status?: string }) =>
      apiGet<Custody[]>(`/custody/custodies/${qs({ company, status: opts?.status })}`),
    get: (id: number) => apiGet<Custody>(`/custody/custodies/${id}/`),
    create: (body: unknown) => apiPost<Custody>("/custody/custodies/", body),
    settle: (id: number, body: unknown) =>
      apiPost<CustodySettlement>(`/custody/custodies/${id}/settle/`, body),
    reverseIssue: (id: number) =>
      apiPostNoBody<Custody>(`/custody/custodies/${id}/reverse_issue/`),
  },
  settlements: {
    list: (company: number) =>
      apiGet<CustodySettlement[]>(`/custody/settlements/${qs({ company })}`),
    reverse: (id: number) =>
      apiPostNoBody<CustodySettlement>(`/custody/settlements/${id}/reverse/`),
    /** سداد مستحق الموظف من زيادة مصروفات العهدة (M-041). */
    payPayable: (id: number, body: unknown) =>
      apiPost<CustodySettlement>(`/custody/settlements/${id}/pay-payable/`, body),
  },
};

/** صف مطابقة المقدمات (GET /accruals/prepayments/reconciliation/). */
export interface PrepaymentReconciliationRow {
  id: number;
  description: string;
  record_date: string;
  start_month: string;
  months: number;
  months_amortized: number;
  total_amount: string;
  amortized_amount: string;
  remaining_balance: string;
  status: string;
  tied_out: boolean;
}

/** مطابقة المقدمات: المتبقي مقابل رصيد دفتر الأصل — الأرقام من الخادم لا تُحسب هنا. */
export interface PrepaymentReconciliation {
  company: number;
  rows: PrepaymentReconciliationRow[];
  totals: {
    total_amount: string;
    amortized_amount: string;
    remaining_balance: string;
    reversed_amount: string;
    open_count: number;
    reversed_count: number;
  };
  ledger_balance: string;
  difference: string;
  balanced: boolean;
  tie_scope: string;
  note_ar: string;
}

/** صف أعمار المقدمات (GET /accruals/prepayments/aging/). */
export interface PrepaymentAgingRow {
  id: number;
  description: string;
  start_month: string;
  months: number;
  months_left: number;
  remaining_balance: string;
  current_amount: string;
  non_current_amount: string;
}

/** أعمار المقدمات + فصل المتداول/غير المتداول. */
export interface PrepaymentAging {
  company: number;
  as_of: string;
  rows: PrepaymentAgingRow[];
  totals: { remaining_balance: string; current_amount: string; non_current_amount: string };
  buckets: Record<"0_3" | "3_6" | "6_12" | "over_12", string>;
  note_ar: string;
}

export const accrualsApi = {
  accruals: {
    list: (company: number, opts?: { status?: string }) =>
      apiGet<Accrual[]>(`/accruals/accruals/${qs({ company, status: opts?.status })}`),
    get: (id: number) => apiGet<Accrual>(`/accruals/accruals/${id}/`),
    create: (body: unknown) => apiPost<Accrual>("/accruals/accruals/", body),
    pay: (id: number, body: unknown) =>
      apiPost<AccrualPayment>(`/accruals/accruals/${id}/pay/`, body),
    reverse: (id: number) =>
      apiPostNoBody<Accrual>(`/accruals/accruals/${id}/reverse/`),
  },
  payments: {
    reverse: (id: number) =>
      apiPostNoBody<AccrualPayment>(`/accruals/accrual-payments/${id}/reverse/`),
  },
  prepayments: {
    list: (company: number, opts?: { status?: string }) =>
      apiGet<Prepayment[]>(`/accruals/prepayments/${qs({ company, status: opts?.status })}`),
    get: (id: number) => apiGet<Prepayment>(`/accruals/prepayments/${id}/`),
    create: (body: unknown) => apiPost<Prepayment>("/accruals/prepayments/", body),
    amortize: (id: number, body: unknown) =>
      apiPost<Amortization>(`/accruals/prepayments/${id}/amortize/`, body),
    schedule: (id: number) =>
      apiGet<{
        prepayment: number;
        total_amount: string;
        months: number;
        months_amortized: number;
        remaining_balance: string;
        schedule: AmortizationScheduleRow[];
      }>(`/accruals/prepayments/${id}/schedule/`),
    reverse: (id: number) =>
      apiPostNoBody<Prepayment>(`/accruals/prepayments/${id}/reverse/`),
    // تقريران على مستوى الشركة (403 لمن لا يملك branch:all).
    reconciliation: () =>
      apiGet<PrepaymentReconciliation>("/accruals/prepayments/reconciliation/"),
    aging: () => apiGet<PrepaymentAging>("/accruals/prepayments/aging/"),
  },
  amortizations: {
    reverse: (id: number) =>
      apiPostNoBody<Amortization>(`/accruals/amortizations/${id}/reverse/`),
  },
  runAmortization: (body: unknown) =>
    apiPost<AmortizationRunResult>("/accruals/amortization-runs/", body),
};

export interface ImportExportField {
  key: string;
  label_ar: string;
  required: boolean;
  kind: "str" | "decimal" | "date";
}

export interface ImportExportEntity {
  key: string;
  label_ar: string;
  fields: ImportExportField[];
}

export interface ImportColumn {
  index: number;
  header: string;
}

export interface ImportRowError {
  row: number;
  field: string;
  message: string;
}

export interface ImportPreview {
  total_rows: number;
  valid_rows: number;
  valid_invoices?: number | null;
  invalid_rows: number;
  preview: { row_no: number; values: Record<string, string> }[];
  errors: ImportRowError[];
}

export interface ImportResult {
  created: number;
  created_rows?: number;
  skipped: number;
  errors: ImportRowError[];
}

export const importExportApi = {
  entities: () =>
    apiGet<{ entities: ImportExportEntity[] }>("/import_export/entities/"),
  upload: (entity: string, file: File) => {
    const form = new FormData();
    form.append("entity", entity);
    form.append("file", file);
    return apiUploadForm<{
      entity: string;
      columns: ImportColumn[];
      total_rows: number;
      sample_rows: { row_no: number; values: unknown[] }[];
    }>("/import_export/upload/", form);
  },
  preview: (entity: string, file: File, mapping: Record<string, number>) => {
    const form = new FormData();
    form.append("entity", entity);
    form.append("file", file);
    form.append("mapping", JSON.stringify(mapping));
    return apiUploadForm<ImportPreview>("/import_export/preview/", form);
  },
  run: (entity: string, file: File, mapping: Record<string, number>) => {
    const form = new FormData();
    form.append("entity", entity);
    form.append("file", file);
    form.append("mapping", JSON.stringify(mapping));
    return apiUploadForm<ImportResult>("/import_export/import/", form);
  },
  export: (entity: string) =>
    apiDownload(`/import_export/export/?entity=${entity}`, `${entity}-export.xlsx`),
  template: (entity: string) =>
    apiDownload(`/import_export/template/?entity=${entity}`, `${entity}-template.xlsx`),
};

// ---------- الأرصدة الافتتاحية: معاينة إلزامية قبل أي حفظ ----------
export interface OpeningImportEntity {
  key: string;
  label_ar: string;
  fields: ImportExportField[];
}

export interface OpeningRowMessage {
  field: string;
  column: string;
  message: string;
}

export type OpeningRowStatus = "ok" | "warning" | "error";

export interface OpeningPreviewRow {
  row_no: number;
  status: OpeningRowStatus;
  messages: OpeningRowMessage[];
}

export interface OpeningPreview {
  entity: string;
  label_ar: string;
  branch: string;
  summary: { total: number; ok: number; warning: number; error: number };
  rows: OpeningPreviewRow[];
  totals: { debit: string; credit: string };
  balancing: { code: string; amount: string; side: string; note_ar: string } | null;
  blocking: string;
  can_import: boolean;
}

export interface OpeningImportResult {
  created: number;
  rows: number[];
  rolled_back: boolean;
  errors: ImportRowError[];
}

function openingForm(entity: string, file: File, mapping: Record<string, number>) {
  const form = new FormData();
  form.append("entity", entity);
  form.append("file", file);
  form.append("mapping", JSON.stringify(mapping));
  return form;
}

export const openingImportApi = {
  entities: () =>
    apiGet<{ entities: OpeningImportEntity[] }>("/import_export/opening/entities/"),
  upload: (entity: string, file: File) => {
    const form = new FormData();
    form.append("entity", entity);
    form.append("file", file);
    return apiUploadForm<{
      entity: string;
      columns: ImportColumn[];
      total_rows: number;
      sample_rows: { row_no: number; values: unknown[] }[];
    }>("/import_export/opening/upload/", form);
  },
  preview: (entity: string, file: File, mapping: Record<string, number>) =>
    apiUploadForm<OpeningPreview>(
      "/import_export/opening/preview/",
      openingForm(entity, file, mapping),
    ),
  run: (
    entity: string,
    file: File,
    mapping: Record<string, number>,
    opts?: { branch?: string | null },
  ) => {
    const form = openingForm(entity, file, mapping);
    // الحفظ لا يحدث إلا بتأكيد صريح بعد المعاينة — يصل للخادم كعلم
    // مستقل، فطلب بلا تأكيد يُرفض ولا يُحفظ منه شيء.
    form.append("confirm", "true");
    if (opts?.branch) form.append("branch", opts.branch);
    return apiUploadForm<OpeningImportResult>("/import_export/opening/import/", form);
  },
  errorsFile: (entity: string, file: File, mapping: Record<string, number>) =>
    apiUploadFormDownload(
      "/import_export/opening/errors-file/",
      openingForm(entity, file, mapping),
      `${entity}-errors.xlsx`,
    ),
  template: (entity: string) =>
    apiDownload(`/import_export/opening/template/?entity=${entity}`, `${entity}-template.xlsx`),
};

// ---------- الحزمة (ب): التجارة والمخزون ----------

export type PriceListDiscountType = "" | "PERCENT" | "AMOUNT";

export interface PriceListTier {
  id?: number;
  /** بداية نطاق الكمية (شاملة). */
  min_quantity: number | string;
  /** نهاية النطاق (غير شاملة) — فارغة = بلا حد أعلى. */
  max_quantity?: number | string | null;
  discount_type: "PERCENT" | "AMOUNT";
  discount_value: number | string;
}

export interface PriceListLine {
  id?: number;
  product: number;
  product_name?: string;
  product_sku?: string;
  price: number;
  min_quantity?: number | string;
  discount_type?: PriceListDiscountType;
  discount_value?: number | string;
  valid_from?: string | null;
  valid_to?: string | null;
  /** شرائح كمية البند: خصم لمن اشترى كمية في النطاق. */
  tiers?: PriceListTier[];
}

export interface PriceList {
  id: number;
  name: string;
  kind: "SALE" | "PURCHASE";
  currency?: number | null;
  currency_code?: string | null;
  is_default?: boolean;
  is_active?: boolean;
  customer?: number | null;
  customer_name?: string | null;
  supplier?: number | null;
  supplier_name?: string | null;
  target_display?: string | null;
  /** خصم مستوى القائمة: نسبة أو مبلغ على إجمالي المستند. */
  discount_type?: PriceListDiscountType;
  discount_value?: number | string;
  discount_display?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  notes?: string;
  lines?: PriceListLine[];
  lines_count?: number;
  created_at?: string;
}

export interface ResolvedLinePricing {
  /** سعر الوحدة من القائمة — null يعني لا قائمة سارية (سعر الصنف). */
  price: number | null;
  price_list: number | null;
  price_list_name: string | null;
  /** خصم السطر كاملًا (خصم البند + شريحة الكمية) للكمية المطلوبة. */
  discount_amount: number;
  line_discount: number;
  tier_discount: number;
  tier: PriceListTier | null;
  currency_mismatch?: string | null;
}

/** حلّ سعر منتج من قوائم الأسعار (مع شريك اختياري) — يعيد السعر
 *  المحلول أو null إن لم يوجد سعر في القائمة (فيبقى سعر المنتج).
 *  بلا priceListId يحلّ الخادم من قائمة العميل ثم الافتراضية — نفس
 *  ترتيب الترحيل، فلا تخمّن الواجهة السعر. */
export async function resolveLinePricing(
  kind: "SALE" | "PURCHASE",
  productId: string | number,
  priceListId?: string | number,
  partner?: { id: string | number; kind: "customer" | "supplier" },
  quantity?: string | number,
  onDate?: string,
): Promise<ResolvedLinePricing | null> {
  const params = new URLSearchParams({
    kind,
    product: String(productId),
  });
  // تاريخ المستند جزء من السعر: قائمة/شريحة سارية في تاريخه لا في تاريخ اليوم،
  // وإلا حفظت فاتورة بتاريخ سابق سعر قائمة اليوم.
  if (onDate) params.set("on_date", onDate);
  // شريحة الكمية جزء من السعر: بلا إرسال الكمية كان الخادم يحلّ سعر
  // الشريحة الأولى فتُرحَّل 10 وحدات بسعر 90 (900) بدل شريحة 70 (700).
  if (quantity !== undefined && quantity !== null && String(quantity) !== "") {
    params.set("quantity", String(quantity));
  }
  if (priceListId !== undefined && priceListId !== null && String(priceListId) !== "") {
    params.set("price_list", String(priceListId));
  }
  if (partner) {
    params.set("partner", String(partner.id));
    params.set("partner_kind", partner.kind);
  }
  const resolved = await apiGet<{
    price?: string | number | null;
    discount_amount?: string | number | null;
    line_discount?: string | number | null;
    tier_discount?: string | number | null;
    list_discount?: string | number | null;
    price_list?: number | null;
    price_list_name?: string | null;
    tier?: PriceListTier | null;
    currency_mismatch?: string | null;
  }>(`/price_lists/price-lists/resolve/?${params.toString()}`, { cache: false });
  const num = (value: unknown): number => {
    const parsed = Number(value ?? 0);
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const price = resolved.price == null || resolved.price === "" ? null : Number(resolved.price);
  return {
    price: price != null && Number.isFinite(price) ? price : null,
    price_list: resolved.price_list ?? null,
    price_list_name: resolved.price_list_name ?? null,
    discount_amount: num(resolved.discount_amount),
    line_discount: num(resolved.line_discount),
    tier_discount: num(resolved.tier_discount),
    tier: resolved.tier ?? null,
    currency_mismatch: resolved.currency_mismatch ?? null,
  };
}

/** حلّ سعر منتج من قوائم الأسعار (مع شريك اختياري) — يعيد السعر
 *  المحلول أو null إن لم يوجد سعر في القائمة (فيبقى سعر المنتج).
 *  بلا priceListId يحلّ الخادم من قائمة العميل ثم الافتراضية — نفس
 *  ترتيب الترحيل، فلا تخمّن الواجهة السعر. */
export async function resolvePrice(
  kind: "SALE" | "PURCHASE",
  productId: string | number,
  priceListId?: string | number,
  partner?: { id: string | number; kind: "customer" | "supplier" },
  quantity?: string | number,
  onDate?: string,
): Promise<number | null> {
  const pricing = await resolveLinePricing(kind, productId, priceListId, partner, quantity, onDate);
  return pricing?.price ?? null;
}

export interface ProductBatch {
  id: number;
  product: number;
  product_name?: string;
  branch?: number;
  branch_name?: string;
  batch_number: string;
  expiry_date?: string | null;
  quantity: number;
  is_expired?: boolean;
  created_at?: string;
}

export interface ProductSerial {
  id: number;
  product: number;
  product_name?: string;
  branch?: number;
  branch_name?: string;
  batch?: number | null;
  serial_number: string;
  status: "AVAILABLE" | "SOLD" | "RETURNED";
  created_at?: string;
}

export interface DeliveryNoteLine {
  id?: number;
  order_line: number;
  order_line_product?: string;
  product: number;
  product_name?: string;
  quantity: number;
  batch?: number | null;
  serial_numbers?: string[];
  unit_cost?: number;
}

export interface DeliveryNote {
  id: number;
  sales_order: number;
  sales_order_number?: string;
  branch?: number;
  branch_name?: string;
  number?: string;
  delivery_date: string;
  status?: string;
  notes?: string;
  lines: DeliveryNoteLine[];
  created_at?: string;
  /** قيد إذن التسليم (إثبات البيع/تكلفة البضاعة). */
  journal_entry?: number | null;
}

export interface StockCountLine {
  id: number;
  session?: number;
  product: number;
  product_name?: string;
  batch?: number | null;
  batch_number?: string | null;
  system_quantity?: number | null;
  counted_quantity?: number | null;
  difference?: number | null;
}

export interface StockCountSession {
  id: number;
  branch?: number;
  branch_name?: string;
  /** المخزن المختار للجلسة (بند ٢٣) — فارغ = جرد الفرع كله. */
  warehouse?: number | null;
  warehouse_name?: string;
  number?: string;
  count_date: string;
  status?: string;
  adjustment?: number | null;
  adjustment_number?: string | null;
  adjustment_status?: string | null;
  /** قيد تسوية الجرد الناتجة عن الجلسة (من التعديل المرتبط). */
  adjustment_journal_entry?: number | null;
  notes?: string;
  lines?: StockCountLine[];
  created_at?: string;
}

export interface StockMovementRow {
  id: number;
  product: number;
  product_name?: string;
  branch?: number;
  branch_name?: string;
  kind: string;
  quantity: number;
  unit_cost?: number;
  total_cost?: number;
  source_type?: string;
  source_id?: string;
  created_at: string;
}

export interface StockLedgerRow {
  id?: number;
  date: string;
  product_id?: number;
  product_name?: string;
  kind: string;
  kind_display?: string;
  source_type?: string;
  source_id?: string;
  quantity_in: number | string;
  quantity_out: number | string;
  balance: number | string;
  unit_cost?: number | string;
  total_cost?: number | string;
}

export interface StockLedger {
  opening_balance: string;
  rows: StockLedgerRow[];
  closing_balance: string;
  count?: number;
}

export interface Allocation {
  id?: number;
  invoice: number;
  invoice_number?: string;
  amount: number;
  /** حالة سداد الفاتورة وقت العرض — مشتقة من التخصيصات لا من حقل. */
  invoice_payment_status?: string | null;
}

export interface Attachment {
  id: number;
  branch?: number | null;
  content_type?: number;
  object_id?: number;
  /** رابط التنزيل عبر الـAPI (لا مسار تخزين داخلي). */
  download_url?: string;
  original_name: string;
  size?: number;
  uploaded_by_name?: string | null;
  created_at?: string;
}

export interface SupplierRFQLine {
  id?: number;
  rfq?: number;
  product: number;
  product_name?: string;
  quantity: number;
  notes?: string;
}

export interface SupplierRFQ {
  id: number;
  branch?: number;
  branch_name?: string;
  number?: string;
  title?: string;
  needed_by?: string | null;
  rfq_date: string;
  status?: string;
  notes?: string;
  lines: SupplierRFQLine[];
  quotes_count?: number;
  created_at?: string;
}

export interface SupplierQuoteLine {
  id?: number;
  quote?: number;
  rfq_line: number;
  rfq_line_product?: string;
  unit_price: number;
  line_total?: string;
}

export interface SupplierQuote {
  id: number;
  rfq: number;
  rfq_number?: string;
  supplier: number;
  supplier_name?: string;
  status?: string;
  delivery_days?: number;
  valid_until?: string | null;
  notes?: string;
  lines: SupplierQuoteLine[];
  total?: string;
  created_at?: string;
}

export interface RfqComparisonOffer {
  quote_id: number;
  supplier_id: number;
  supplier_name: string;
  unit_price: string;
  line_total: string;
  delivery_days: number;
  valid_until?: string | null;
}

export interface RfqComparisonLine {
  rfq_line_id: number;
  product_id: number;
  product_name: string;
  quantity: string;
  best: RfqComparisonOffer | null;
  offers: RfqComparisonOffer[];
}

export interface RfqComparison {
  rfq_id: number;
  rfq_number: string;
  status: string;
  lines: RfqComparisonLine[];
  best_overall: {
    quote_id: number;
    supplier_id: number;
    supplier_name: string;
    total: string;
    delivery_days: number;
  } | null;
  totals: {
    quote_id: number;
    supplier_id: number;
    supplier_name: string;
    total: string;
    delivery_days: number;
  }[];
}

export interface PurchaseAnalyticsRow {
  supplier_id?: number;
  supplier_name?: string;
  product_id?: number;
  product_name?: string;
  sku?: string;
  category?: string | null;
  invoice_count?: number;
  quantity?: string;
  total: string;
  // تباين الأسعار
  order_number?: string;
  order_date?: string;
  old_price?: string;
  new_price?: string;
  variance_percent?: string;
  // الالتزام بالتوريد
  first_receipt_date?: string;
  days_to_receive?: number;
  on_time?: boolean;
}

export interface PurchaseAnalytics {
  company?: number;
  date_from: string;
  date_to: string;
  rows: PurchaseAnalyticsRow[];
  grand_total?: string;
  count?: number;
  order_count?: number;
  on_time_count?: number;
  late_count?: number;
  avg_days_to_receive?: string | null;
}

/**
 * تحصيل/صرف شيك مع تأكيد التحصيل المبكر: الخادم يرد 409 بكود
 * early_cheque_collection_confirmation_required لشيك وارد قبل استحقاقه؛
 * نسأل المستخدم (وسبب اختياري) ونعيد الطلب بعلم التأكيد. إن رفض لا يتغير
 * شيء ولا تظهر رسالة خطأ ونرجع null.
 */
export async function clearChequeWithEarlyConfirm<T>(
  chequeId: number,
  body: Record<string, unknown>,
): Promise<T | null> {
  const path = `/cheques/cheques/${chequeId}/clear/`;
  try {
    return await apiPost<T>(path, body);
  } catch (e) {
    if (
      !(e instanceof ApiConfirmationError) ||
      e.code !== EARLY_CHEQUE_COLLECTION_CODE
    ) {
      throw e;
    }
    if (!window.confirm(e.message)) return null;
    const reason = (window.prompt("سبب التحصيل المبكر (اختياري):", "") ?? "").trim();
    return apiPost<T>(path, {
      ...body,
      confirm_early_collection: true,
      early_collection_reason: reason,
    });
  }
}
