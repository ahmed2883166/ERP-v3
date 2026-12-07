import { afterEach, describe, expect, it, vi } from "vitest";
import { assetsApi } from "../api";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("component replacement reversal", () => {
  it("posts to the replacement reverse endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 7, status: "REVERSED" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(assetsApi.replacements.reverse(7)).resolves.toEqual({
      id: 7,
      status: "REVERSED",
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/assets/replacements/7/reverse/");
    expect(init.method).toBe("POST");
  });
});
