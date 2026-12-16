// كل حالة في InsuranceClaim.Status لازم يكون لها نص عربي في خريطة الشارة.
// الشريحة (StatusPill) تعرض المفتاح الخام لو غاب عن الخريطة، فتظهر
// "DISPUTED" بالإنجليزية للمستخدم — وده اللي كان بيحصل قبل الإصلاح.
import { describe, expect, it } from "vitest";
import { CLAIM_STATUS_AR } from "../medical/shared";

// نفس قيم InsuranceClaim.Status في medical/models.py — تُحدَّث معها.
const CLAIM_STATUSES = [
  "DRAFT",
  "SUBMITTED",
  "APPROVED",
  "PARTIALLY_APPROVED",
  "REJECTED",
  "DISPUTED",
  "SETTLED",
];

const ARABIC = /[\u0600-\u06FF]/;

describe("CLAIM_STATUS_AR — شارات حالات مطالبات التأمين", () => {
  it("تغطي كل حالات الموديل", () => {
    const missing = CLAIM_STATUSES.filter((status) => !CLAIM_STATUS_AR[status]);
    expect(missing).toEqual([]);
  });

  it("كل تسمية عربية — لا نص إنجليزي يظهر للمستخدم", () => {
    for (const status of CLAIM_STATUSES) {
      const label = CLAIM_STATUS_AR[status];
      expect(label, status).toMatch(ARABIC);
      expect(label, status).not.toBe(status);
    }
  });

  it("الحالتان اللتان كانتا تسقطان إلى الإنجليزية لهما تسمية الآن", () => {
    expect(CLAIM_STATUS_AR.DISPUTED).toBe("معترَض عليها");
    expect(CLAIM_STATUS_AR.SETTLED).toBe("مسوَّاة");
  });
});
