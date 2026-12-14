import { describe, expect, it, vi, afterEach } from "vitest";
import { contractingApi } from "../../api";

/** شاشة صرف محتجَزات مقاولي الباطن تتكلم مع المسار الجديد نفسه. */
function mockFetch(payload: unknown) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => payload,
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("contractingApi.subRetentionReleases", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("يقرأ من مسار صرف المحتجَزات بفلتر الشركة", async () => {
    const fetchMock = mockFetch([]);
    await contractingApi.subRetentionReleases.list(7);
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("/contracting/subcontractor-retention-releases/");
    expect(url).toContain("company=7");
  });

  it("ينشئ صرفًا على نفس المسار", async () => {
    const fetchMock = mockFetch({ id: 1 });
    await contractingApi.subRetentionReleases.create({
      contract: 9,
      treasury_account: 2,
      release_date: "2026-12-14",
      amount: 1000,
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/contracting/subcontractor-retention-releases/");
    expect(String((init as RequestInit).method)).toBe("POST");
    expect(String((init as RequestInit).body)).toContain("\"contract\":9");
  });
});
