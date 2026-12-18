import { afterEach, describe, expect, it, vi } from "vitest";
import {
  apiBlobUrl,
  apiDownload,
  apiDownloadFrom,
  apiDownloadServerNamed,
  apiGet,
} from "../api";

function forbiddenResponse(): Response {
  return new Response(
    JSON.stringify({ detail: "You do not have permission to perform this action." }),
    { status: 403, headers: { "Content-Type": "application/json" } },
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ترجمة تفاصيل أخطاء التحميل والتنزيل", () => {
  it("يعرض detail في أخطاء API كنص عربي بلا بادئة خام", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(forbiddenResponse()));

    await expect(apiGet("/hr/employees/")).rejects.toMatchObject({
      message: "ليس لديك صلاحية لتنفيذ هذا الإجراء.",
    });
  });

  it.each([
    ["معاينة HTML", () => apiBlobUrl("/printing/")],
    ["تنزيل رابط مطلق", () => apiDownloadFrom("https://files.example.test/file", "file.pdf")],
    ["تنزيل ملف", () => apiDownload("/export/", "file.xlsx")],
    ["تنزيل نسخة احتياطية", () => apiDownloadServerNamed("/backup/download/")],
  ])("يترجم detail في %s", async (_label, request) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(forbiddenResponse()));

    await expect(request()).rejects.toThrow("ليس لديك صلاحية لتنفيذ هذا الإجراء.");
  });
});
