import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { resolvePrice } from "../../api";

// apiGet داخلي يستدعي fetch مباشرة — لذلك نزيّف fetch نفسه
// (spyOn على apiGet لا يعترض الاستدعاء الداخلي في نفس الموديول).
function mockFetch(payload: unknown, ok = true) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok,
    status: ok ? 200 : 400,
    json: async () => payload,
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("resolvePrice", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("يعيد السعر المحلول كرقم من نص", async () => {
    const fetchMock = mockFetch({ price: "77.00" });
    await expect(resolvePrice("SALE", 5, 2)).resolves.toBe(77);
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("/price_lists/price-lists/resolve/");
    expect(url).toContain("kind=SALE");
    expect(url).toContain("product=5");
    expect(url).toContain("price_list=2");
  });

  it("يضمّن الشريك عند تمريره", async () => {
    const fetchMock = mockFetch({ price: 120 });
    await expect(
      resolvePrice("PURCHASE", 9, 3, { id: 4, kind: "supplier" }),
    ).resolves.toBe(120);
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("partner=4");
    expect(url).toContain("partner_kind=supplier");
  });

  it("يرسل الكمية ليُحلّ سعر شريحة الكمية لا الشريحة الأولى", async () => {
    const fetchMock = mockFetch({ price: "70.00" });
    await expect(resolvePrice("SALE", 5, 2, undefined, 10)).resolves.toBe(70);
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("quantity=10");
  });

  it("لا يرسل كمية فارغة", async () => {
    const fetchMock = mockFetch({ price: "90.00" });
    await resolvePrice("SALE", 5, 2, undefined, "");
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).not.toContain("quantity=");
  });

  it("يعيد null عند غياب السعر", async () => {
    mockFetch({});
    await expect(resolvePrice("SALE", 5, 2)).resolves.toBeNull();
  });

  it("يعيد null عند سعر غير رقمي", async () => {
    mockFetch({ price: "abc" });
    await expect(resolvePrice("SALE", 5, 2)).resolves.toBeNull();
  });
});
