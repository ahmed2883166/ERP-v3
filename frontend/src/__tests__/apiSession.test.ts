import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  apiExchangeSession,
  apiGet,
  apiPost,
  ensureCsrfCookie,
  getCsrfToken,
} from "../api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function setCsrf(value: string | null): void {
  document.cookie =
    value === null
      ? "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/"
      : `csrftoken=${value}; path=/`;
}

function initOf(fetchMock: ReturnType<typeof vi.fn>, call = 0): RequestInit {
  return fetchMock.mock.calls[call][1] as RequestInit;
}

function headersOf(fetchMock: ReturnType<typeof vi.fn>, call = 0): Record<string, string> {
  return initOf(fetchMock, call).headers as Record<string, string>;
}

beforeEach(() => {
  localStorage.clear();
  setCsrf(null);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("session auth over cookies", () => {
  it("sends the CSRF header and credentials, and no token when none is stored", async () => {
    setCsrf("csrf-abc");
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(200, { id: 1 }));
    vi.stubGlobal("fetch", fetchMock);

    await apiPost("/retail/products/", { name: "x" });

    expect(getCsrfToken()).toBe("csrf-abc");
    const init = initOf(fetchMock);
    expect(init.credentials).toBe("include");
    const headers = headersOf(fetchMock);
    expect(headers["X-CSRFToken"]).toBe("csrf-abc");
    expect(headers["X-ERP-Client"]).toBe("web");
    expect(headers["Authorization"]).toBeUndefined();
  });

  it("picks up a rotated CSRF cookie on the next request", async () => {
    setCsrf("first");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(200, {}))
      .mockResolvedValueOnce(jsonResponse(200, {}));
    vi.stubGlobal("fetch", fetchMock);

    await apiPost("/auth/login/", { username: "u", password: "p" });
    setCsrf("second");
    await apiPost("/retail/products/", {});

    expect(headersOf(fetchMock, 0)["X-CSRFToken"]).toBe("first");
    expect(headersOf(fetchMock, 1)["X-CSRFToken"]).toBe("second");
  });

  it("still sends a stored token while one exists (rollback mode)", async () => {
    localStorage.setItem("erp_token", "legacy-token");
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(200, {}));
    vi.stubGlobal("fetch", fetchMock);

    await apiGet("/auth/me/");

    expect(headersOf(fetchMock)["Authorization"]).toBe("Token legacy-token");
    expect(initOf(fetchMock).credentials).toBe("include");
  });

  it("can prove the cookie alone works, without the stored token", async () => {
    localStorage.setItem("erp_token", "legacy-token");
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(200, { username: "u" }));
    vi.stubGlobal("fetch", fetchMock);

    await apiGet("/auth/me/", { auth: false });

    expect(headersOf(fetchMock)["Authorization"]).toBeUndefined();
    expect(initOf(fetchMock).credentials).toBe("include");
  });

  it("exchanges a stored token for a session", async () => {
    localStorage.setItem("erp_token", "legacy-token");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(200, { auth_mode: "session", user: { id: 1 } }));
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiExchangeSession();

    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/session/");
    expect(headersOf(fetchMock)["Authorization"]).toBe("Token legacy-token");
    expect(res.auth_mode).toBe("session");
  });

  it("fetches the CSRF cookie before the first unsafe request", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(200, { detail: "ok" }));
    vi.stubGlobal("fetch", fetchMock);

    await ensureCsrfCookie();

    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/csrf/");
    expect(initOf(fetchMock).credentials).toBe("include");
  });
});
