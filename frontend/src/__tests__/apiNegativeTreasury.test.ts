import { afterEach, describe, expect, it, vi } from "vitest";
import { apiPost } from "../api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const warning = {
  code: "negative_treasury_confirmation_required",
  detail: "تحذير: الرصيد سيصبح -500. هل أنت متأكد؟",
  warnings: [],
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("negative treasury confirmation", () => {
  it("confirms and resubmits with the explicit header", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(409, warning))
      .mockResolvedValueOnce(jsonResponse(201, { id: 1 }));
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(window, "confirm").mockReturnValue(true);

    await expect(apiPost("/accounting/journals/", {})).resolves.toEqual({
      id: 1,
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const retryHeaders = fetchMock.mock.calls[1][1].headers as Record<
      string,
      string
    >;
    expect(retryHeaders["X-Confirm-Negative-Treasury"]).toBe("true");
  });

  it("cancel leaves everything unposted", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(409, warning));
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(window, "confirm").mockReturnValue(false);

    await expect(apiPost("/accounting/journals/", {})).rejects.toThrow(
      "الرصيد سيصبح -500",
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
