// L-029: الشاشة تعتمد على claim_id/claim_status/claim_number اللي الخادم بيرسلها
// (VisitInvoiceSerializer). غيابها من نوع VisitInvoice كان بيكسر `npm run build`
// عند Invoices.tsx:156 — والبوابة بتشغّل باكند بس فما حدش شافها.
// الاختبار ده حارس نوع: لو الحقول اتشالت من النوع، tsc بيفشل هنا قبل البناء.
import { describe, expect, it } from "vitest";
import type { VisitInvoice } from "../api";

describe("نوع VisitInvoice يحمل حقول المطالبة التأمينية", () => {
  it("يقبل claim_id وclaim_status وclaim_number", () => {
    const invoice: VisitInvoice = {
      id: 1,
      branch: 1,
      visit: 1,
      invoice_date: "2026-12-19",
      examination_fee: 0,
      total_amount: 0,
      patient_share: 0,
      insurance_share: 0,
      status: "POSTED",
      claim_id: 7,
      claim_status: "SUBMITTED",
      claim_number: "CLM-0007",
    };
    expect(invoice.claim_id).toBe(7);
    expect(invoice.claim_status).toBe("SUBMITTED");
    expect(invoice.claim_number).toBe("CLM-0007");
  });

  it("يقبل فاتورة بلا مطالبة (الحقول اختيارية)", () => {
    const invoice: VisitInvoice = {
      id: 2,
      branch: 1,
      visit: 2,
      invoice_date: "2026-12-19",
      examination_fee: 0,
      total_amount: 0,
      patient_share: 0,
      insurance_share: 0,
      status: "DRAFT",
    };
    expect(invoice.claim_id ?? null).toBeNull();
  });
});
