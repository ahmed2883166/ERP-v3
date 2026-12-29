import { afterEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "../api";

// ردّ حجب الكتابة في وضع القراءة فقط (backend/core/license_gate.py:
// read_only_response) يحمل مع الرسالة العربية حقولًا للآلة: code وreason
// وread_only. الواجهة كانت تعرض كل مفتاح في الجسم، فظهر للمستخدم:
// «ملف الترخيص غير موجود… | reason: تعذّر تنفيذ العملية | read_only: …».
function licenseBlockedResponse(): Response {
  return new Response(
    JSON.stringify({
      detail: "ملف الترخيص غير موجود أو غير صالح — أعد تركيب الترخيص.",
      code: "license_read_only",
      reason: "missing",
      read_only: true,
    }),
    { status: 403, headers: { "Content-Type": "application/json" } },
  );
}

function validationResponse(body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status: 400,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("رسالة حجب الترخيص تصل نظيفة بلا حقول الآلة", () => {
  it("يعرض detail وحده، بلا reason ولا read_only ولا الرد العام", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(licenseBlockedResponse()));

    const error = await apiGet("/accounting/journal-entries/").catch(
      (e: Error) => e,
    );
    const message = (error as Error).message;
    expect(message).toBe(
      "ملف الترخيص غير موجود أو غير صالح — أعد تركيب الترخيص.",
    );
    expect(message).not.toContain("reason");
    expect(message).not.toContain("missing");
    expect(message).not.toContain("read_only");
    expect(message).not.toContain("تعذّر تنفيذ العملية");
  });
});

describe("حقول تحقق حقيقية بنفس الأسماء لا تُبتلع", () => {
  it("reason المصفوفة (حقل إلزامي) تظهر رسالتها", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          validationResponse({ reason: ["هذا الحقل مطلوب."] }),
        ),
    );

    await expect(apiGet("/cartrade/reversals/")).rejects.toThrow(
      "هذا الحقل مطلوب.",
    );
  });

  it("code المصفوفة (حقل إلزامي) تظهر رسالتها", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(validationResponse({ code: ["هذا الحقل مطلوب."] })),
    );

    await expect(apiGet("/countries/")).rejects.toThrow("هذا الحقل مطلوب.");
  });
});
