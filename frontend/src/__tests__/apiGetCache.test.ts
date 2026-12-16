// طبقة الكاش المشتركة للقراءات: نفس المسار لا يُطلب مرتين في نافذة قصيرة،
// والطلبات المتوازية تُشارك وعدًا واحدًا، وأي كتابة تُفرّغ الكاش.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  apiGet,
  apiPost,
  clearApiCache,
  setActiveBranch,
  setGetCacheTtl,
  DEFAULT_GET_CACHE_TTL_MS,
} from "../api";

function ok(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    headers: new Headers({ "content-type": "application/json" }),
    json: async () => body,
  } as unknown as Response;
}

const fetchMock = vi.fn();

beforeEach(() => {
  clearApiCache();
  setGetCacheTtl(DEFAULT_GET_CACHE_TTL_MS);
  setActiveBranch(null);
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  clearApiCache();
  setGetCacheTtl(DEFAULT_GET_CACHE_TTL_MS);
  vi.unstubAllGlobals();
});

describe("كاش القراءات المشترك", () => {
  it("نفس المسار مرتين = طلب شبكة واحد", async () => {
    fetchMock.mockResolvedValue(ok([{ id: 1 }]));
    const a = await apiGet("/core/branches/?company=1");
    const b = await apiGet("/core/branches/?company=1");
    expect(a).toEqual([{ id: 1 }]);
    expect(b).toEqual([{ id: 1 }]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("طلبان متوازيان لنفس المسار يُشاركان الطلب نفسه", async () => {
    let resolveFetch: ((r: Response) => void) | null = null;
    fetchMock.mockImplementation(
      () => new Promise<Response>((resolve) => { resolveFetch = resolve; }),
    );
    const first = apiGet("/modules/my-menus/?company=1");
    const second = apiGet("/modules/my-menus/?company=1");
    resolveFetch!(ok({ a: 1 }));
    expect(await first).toEqual({ a: 1 });
    expect(await second).toEqual({ a: 1 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("أي كتابة تُفرّغ الكاش فيُقرأ من الخادم من جديد", async () => {
    fetchMock.mockResolvedValue(ok([{ id: 1 }]));
    await apiGet("/retail/products/?company=1");
    await apiPost("/retail/products/", { name: "صنف" });
    await apiGet("/retail/products/?company=1");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("الفرع النشط جزء من المفتاح: تبديله لا يقرأ كاش فرع آخر", async () => {
    fetchMock.mockResolvedValue(ok({ rows: [] }));
    await apiGet("/reports/dashboard-summary/?company=1");
    setActiveBranch("7");
    await apiGet("/reports/dashboard-summary/?company=1");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("بعد انتهاء المدة يُطلب من الخادم من جديد", async () => {
    setGetCacheTtl(0);
    fetchMock.mockResolvedValue(ok({ n: 1 }));
    await apiGet("/core/companies/");
    await apiGet("/core/companies/");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("لا يُخزَّن طلب فاشل", async () => {
    fetchMock.mockResolvedValue({
      ok: false,
      status: 403,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ detail: "ليس لديك صلاحية" }),
    } as unknown as Response);
    await expect(apiGet("/currency/list/?company=1")).rejects.toBeTruthy();
    fetchMock.mockResolvedValue(ok({ currencies: [] }));
    await expect(apiGet("/currency/list/?company=1")).resolves.toEqual({ currencies: [] });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
