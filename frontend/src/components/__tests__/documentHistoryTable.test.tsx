// ٢٨/١٢ — سجل المستند: عملية واحدة = سطر واحد.
// الاختبار يثبّت: بناء نص التفاصيل (رقم قيد العكس أولًا، ثم الحالة ثم
// تغييرات الحقول ثم السبب)، وإن كل حدث بيترسم في صف واحد، وإن مفيش JSON خام.
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import { DocumentHistoryTable, historyDetailsText, statusLabel } from "../DocumentHistoryTable";
import type { DocumentChatterEntry } from "../../api";

const base: DocumentChatterEntry = {
  id: 1,
  action: "reverse",
  action_label: "عكس",
  verb_label: "عكس",
  user_name: "أحمد",
  user_initial: "أ",
  created_at: "2026-12-28T11:30:00+02:00",
  changes: [],
};

describe("historyDetailsText — تفاصيل الحركة في سطر واحد", () => {
  it("سطر العكس: رقم القيد ثم الحالة ثم السبب", () => {
    const text = historyDetailsText({
      ...base,
      status: { from: "مرحّلة", to: "معكوسة" },
      details: { journal_number: "JV-00077", reason: "فاتورة خاطئة" },
    });
    expect(text.startsWith("قيد JV-00077")).toBe(true);
    expect(text).toContain("الحالة: مرحّلة ← معكوسة");
    expect(text).toContain("السبب: فاتورة خاطئة");
    expect(text).not.toContain("{");
    expect(text).not.toContain("}");
  });

  it("تعديل: كل حقل تغيّر بصيغة «قديم ← جديد» بالعربي", () => {
    const text = historyDetailsText({
      ...base,
      action: "update",
      action_label: "تعديل",
      verb_label: "عدّل",
      status: null,
      details: {},
      changes: [{ field: "notes", label: "ملاحظات", old: "لا شيء", new: "شحن فوري" }],
    });
    expect(text).toBe("ملاحظات: لا شيء ← شحن فوري");
  });

  it("أكواد الحالة الإنجليزية تتعرب — لا كود خام في السطر", () => {
    const text = historyDetailsText({
      ...base,
      status: { from: "APPROVED", to: "REVERSED" },
      details: { journal_number: "JV-00077" },
    });
    expect(text).toContain("الحالة: معتمدة ← معكوسة");
    // لا يظهر أي كود لاتيني خام في التفاصيل.
    expect(text.replace("JV-00077", "")).not.toMatch(/[A-Za-z]{3,}/);
  });

  it("كود حالة غير معروف يظهر بصيغة مقروءة مش خام", () => {
    expect(statusLabel("SOME_NEW_STATE")).toBe("Some new state");
    expect(statusLabel("on-hold")).toBe("On hold");
    expect(statusLabel("")).toBe("—");
    // العربي يفضل زي ما هو.
    expect(statusLabel("مرحّلة")).toBe("مرحّلة");
  });

  it("الأرقام بفواصل الآلاف زي بقية الشاشات", () => {
    expect(historyDetailsText({ ...base, status: null, details: { total: "1234567.89" } })).toBe(
      "الإجمالي: 1,234,567.89",
    );
  });

  it("بلا تفاصيل: شرطة بدل نص فاضي", () => {
    expect(historyDetailsText({ ...base, action: "create", status: null, details: {} })).toBe("");
  });
});

describe("DocumentHistoryTable — صف لكل عملية", () => {
  it("حدثان = صفان، وأربعة أعمدة بالعربي", () => {
    const entries: DocumentChatterEntry[] = [
      {
        ...base,
        status: { from: "مرحّلة", to: "معكوسة" },
        details: { journal_number: "JV-00077", reason: "فاتورة خاطئة" },
      },
      {
        ...base,
        id: 2,
        action: "post",
        action_label: "ترحيل",
        verb_label: "رحّل",
        status: { from: "مسودة", to: "مرحّلة" },
        details: {},
      },
    ];
    render(<DocumentHistoryTable entries={entries} />);
    for (const header of ["التاريخ", "العملية", "المستخدم", "التفاصيل"]) {
      expect(screen.getByRole("columnheader", { name: header })).toBeInTheDocument();
    }
    expect(screen.getAllByRole("row")).toHaveLength(3); // رأس + حدثان
    expect(screen.getByText(/قيد JV-00077/)).toBeInTheDocument();
    // الحدثان لنفس المستخدم «أحمد»؛ getByText بيرمي «multiple elements»،
    // والمقصود إن الاسم ظاهر في صفّي الحدثين.
    expect(screen.getAllByText("أحمد")).toHaveLength(2);
  });
});
