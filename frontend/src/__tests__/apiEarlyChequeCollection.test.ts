import { afterEach, describe, expect, it, vi } from "vitest";
import { clearChequeWithEarlyConfirm } from "../api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const warning = {
  code: "early_cheque_collection_confirmation_required",
  detail: "الشيك مستحق في 01/06/2026 — تحصيله قبل ميعاده (تاريخ التحصيل 15/01/2026). تأكيد؟",
  warnings: [],
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("early cheque collection confirmation", () => {
  it("confirms and resubmits with the flag and the reason", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(409, warning))
      .mockResolvedValueOnce(jsonResponse(200, { id: 7, status: "CLEARED" }));
    vi.stubGlobal("fetch", fetchMock);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.spyOn(window, "prompt").mockReturnValue(" حاجة السيولة ");

    await expect(clearChequeWithEarlyConfirm(7, { allocations: [] })).resolves.toEqual({
      id: 7,
      status: "CLEARED",
    });
    expect(confirm).toHaveBeenCalledWith(warning.detail);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const retryBody = JSON.parse(fetchMock.mock.calls[1][1].body as string);
    expect(retryBody).toEqual({
      allocations: [],
      confirm_early_collection: true,
      early_collection_reason: "حاجة السيولة",
    });
  });

  it("decline changes nothing and shows no error", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(409, warning));
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(window, "confirm").mockReturnValue(false);

    await expect(clearChequeWithEarlyConfirm(7, {})).resolves.toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("other errors still surface", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(jsonResponse(400, { detail: "خطأ آخر" })),
    );
    await expect(clearChequeWithEarlyConfirm(7, {})).rejects.toThrow("خطأ آخر");
  });
});
