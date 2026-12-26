// المسارات التي تبنيها الواجهة لازم تطابق ما يسجّله الباك بالحرف.
// كان الإصلاحان هنا شرطة سفلية مقابل شرطة: `/cancel_disbursement/` و
// `/cancel_acquisition/` بينما الباك يسجّل `cancel-disbursement/` و
// `cancel-acquisition/`، فكان الزرّان يرجعان 404 بلا أن يلاحظ أحد.
import { afterEach, describe, expect, it, vi } from "vitest";
import { assetsApi, hrApi } from "../api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

function calledUrl(fetchMock: ReturnType<typeof vi.fn>): string {
  return String(fetchMock.mock.calls[0][0]);
}

describe("route spelling matches the backend URLconf", () => {
  it("cancels an employee-loan disbursement on the hyphenated route", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(jsonResponse(200, { loan: { id: 7 } }));
    vi.stubGlobal("fetch", fetchMock);

    await hrApi.loans.cancelDisbursement(7);

    // الباك: api/hr/^employee-loans/(?P<pk>[^/.]+)/cancel-disbursement/$
    expect(calledUrl(fetchMock)).toBe(
      "/api/hr/employee-loans/7/cancel-disbursement/",
    );
  });

  it("cancels an asset acquisition on the hyphenated route", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { id: 9 }));
    vi.stubGlobal("fetch", fetchMock);

    await assetsApi.assets.cancelAcquisition(9);

    // الباك: api/assets/^assets/(?P<pk>[^/.]+)/cancel-acquisition/$
    expect(calledUrl(fetchMock)).toBe(
      "/api/assets/assets/9/cancel-acquisition/",
    );
  });
});
