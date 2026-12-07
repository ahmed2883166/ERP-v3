import { afterEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "../api";

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("paginated list handling", () => {
  it("unwraps envelope and follows next pages", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          count: 3,
          next: "http://test/api/retail/products/?page=2",
          previous: null,
          results: [{ id: 1 }, { id: 2 }],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          count: 3,
          next: null,
          previous: "http://test/api/retail/products/?page=1",
          results: [{ id: 3 }],
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiGet<{ id: number }[]>("/retail/products/")).resolves.toEqual([
      { id: 1 },
      { id: 2 },
      { id: 3 },
    ]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("leaves plain lists and objects untouched", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([{ id: 1 }]))
      .mockResolvedValueOnce(jsonResponse({ id: 9, results: [{ id: 1 }] }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiGet("/core/branches/")).resolves.toEqual([{ id: 1 }]);
    await expect(apiGet("/hr/cycles/9/")).resolves.toEqual({
      id: 9,
      results: [{ id: 1 }],
    });
  });
});
