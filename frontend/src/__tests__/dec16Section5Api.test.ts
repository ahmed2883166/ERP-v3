// إثبات بنود القسم 5 (تقرير ١٦ ديسمبر) — على مستوى الـAPI والمنطق المشترك.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiFieldError,
  WRITE_DEDUPE_WINDOW_MS,
  apiGet,
  apiPost,
  clearApiCache,
  setActiveBranch,
  setUnauthorizedHandler,
} from "../api";
import { allowedBranches, fallbackBranch } from "../App";

const BRANCHES = [
  { id: 1, name: "الفرع الرئيسي" },
  { id: 2, name: "فرع طنطا" },
];

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
    clone() {
      return this;
    },
  } as unknown as Response;
}

describe("٥/٧ — اختيار فرع الشاشة يصل في ترويسة X-Branch", () => {
  beforeEach(() => {
    clearApiCache();
    setActiveBranch("1");
  });
  afterEach(() => vi.restoreAllMocks());

  it("apiGet يرسل الفرع المطلوب بدل الفرع النشط المحفوظ", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse({ rows: [], total_value: 0 }));

    await apiGet("/reports/stock/?company=1&branch=2", { branch: "2" });

    const headers = (fetchMock.mock.calls[0][1] as RequestInit)
      .headers as Record<string, string>;
    // السيناريو: مدير على فرع «أ» يختار «ب» في التقرير — كان المعروض لا يتغيّر.
    expect(headers["X-Branch"]).toBe("2");
  });

  it("بلا اختيار صريح تبقى الترويسة على الفرع النشط", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse([]));
    await apiGet("/retail/stock/?company=1");
    const headers = (fetchMock.mock.calls[0][1] as RequestInit)
      .headers as Record<string, string>;
    expect(headers["X-Branch"]).toBe("1");
  });
});

describe("٥/١٠ — الضغط المزدوج لا يُنشئ مستندين", () => {
  it("طلبا كتابة متطابقان متزامنان = طلب شبكة واحد", async () => {
    let resolveFetch: (r: Response) => void = () => {};
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve;
        }),
    );
    const body = { company: 1, name: "رصيد افتتاحي" };
    const first = apiPost("/retail/opening-stock/", body);
    const second = apiPost("/retail/opening-stock/", body);
    resolveFetch(jsonResponse({ id: 1 }, 201));

    await expect(first).resolves.toEqual({ id: 1 });
    await expect(second).resolves.toEqual({ id: 1 });
    // ضغطتان بتأكيدين كانتا تُرحّلان قيدين؛ الآن طلب واحد.
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("إرسالان مقصودان بينهما أكثر من النافذة يمران معًا", async () => {
    const nowSpy = vi.spyOn(Date, "now");
    let clock = 1_000;
    nowSpy.mockImplementation(() => clock);
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(() => new Promise<Response>(() => {}));
    const body = { company: 1, name: "مستند متطابق" };
    void apiPost("/retail/opening-stock/", body);
    clock += WRITE_DEDUPE_WINDOW_MS + 4_700;
    void apiPost("/retail/opening-stock/", body);
    // مستندان متطابقان فعلًا: لا يجوز إلغاء الثاني بصمت.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    nowSpy.mockRestore();
  });

  it("طلب جديد بعد انتهاء الأول يمر عاديًا", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse({ id: 2 }, 201));
    await apiPost("/retail/opening-stock/", { company: 1 });
    await apiPost("/retail/opening-stock/", { company: 1 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("٥/١١ — معالج الأخطاء", () => {
  afterEach(() => {
    setUnauthorizedHandler(null);
    vi.restoreAllMocks();
  });

  it("401 يستدعي المعالج المركزي (رجوع لصفحة الدخول)", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ detail: "انتهت الجلسة" }, 401),
    );
    await expect(apiGet("/retail/invoices/?company=1")).rejects.toThrow();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("عدة 401 متزامنة تُشعر مرة واحدة فقط", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ detail: "انتهت الجلسة" }, 401),
    );
    await Promise.allSettled([apiGet("/a/"), apiGet("/b/"), apiGet("/c/")]);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("خطأ التحقق يحمل خريطة الحقول لمسار الحقل", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ name: ["مكرر"] }, 400),
    );
    await expect(apiPost("/partners/suppliers/", {})).rejects.toBeInstanceOf(
      ApiFieldError,
    );
  });

  it("اسم الحقل التقني يظهر عربيًا في رسالة التحقق", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ unit_price: ["هذا الحقل مطلوب."] }, 400),
    );
    await expect(apiPost("/retail/invoices/", {})).rejects.toThrow(
      "سعر الوحدة: هذا الحقل مطلوب.",
    );
  });
});

describe("٥/٢ — الفرع الاحتياطي لمبدّل الفروع", () => {
  it("لا يختار أول فرع في الشركة لمستخدم محدود بفرع آخر", () => {
    // السيناريو: محاسب فرع «ب» ضاع فرعه المحفوظ → كان يُخزَّن فرع «أ» فيرفض
    // الخادم كل طلب 403.
    expect(fallbackBranch(BRANCHES, 2, false)).toBe("2");
    expect(fallbackBranch(BRANCHES, "2", false)).toBe("2");
  });

  it("يمنح «كل الفروع» لمن يملك الصلاحية وحدها", () => {
    expect(fallbackBranch(BRANCHES, null, true)).toBe("all");
    expect(fallbackBranch(BRANCHES, 2, true)).toBe("2");
  });

  it("مستخدم بلا فرع وبلا صلاحية لا يُعطى فرعًا ممنوعًا", () => {
    expect(fallbackBranch(BRANCHES, null, false)).toBeNull();
    expect(allowedBranches(BRANCHES, null, false)).toEqual([]);
  });
});
