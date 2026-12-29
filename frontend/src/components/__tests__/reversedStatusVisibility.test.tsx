// ٢٨/١٢ — الفاتورة المعكوسة تبان في القائمة:
// ١) بادج «معكوسة» بلون مستقل (مش رمادي زي «مسودة»)،
// ٢) «مرحّلة» و«معكوسة» في الشيبس الأساسية مش جوه «المزيد…».
import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";

import { ListFilters } from "../ListFilters";
import { DOCUMENT_STATUS_BADGE } from "../ui";

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "PENDING_APPROVAL", label: "بانتظار الاعتماد" },
  { value: "APPROVED", label: "معتمدة" },
  { value: "REJECTED", label: "مرفوضة" },
  { value: "POSTED", label: "مرحّلة" },
  { value: "REVERSED", label: "معكوسة" },
];

const renderFilters = (primaryStatuses?: string[]) =>
  render(
    <ListFilters
      search=""
      onSearchChange={() => {}}
      status=""
      onStatusChange={() => {}}
      statusOptions={STATUS_OPTIONS}
      primaryStatuses={primaryStatuses}
    />,
  );

const overflowSelect = () => screen.getByLabelText("حالات إضافية");

describe("بادج الحالة المعكوسة", () => {
  it("«معكوسة» مش بنفس لون «مسودة» ولا «مرحّلة»", () => {
    const reversed = DOCUMENT_STATUS_BADGE.REVERSED;
    expect(reversed.label).toBe("معكوسة");
    expect(reversed.tone).not.toBe(DOCUMENT_STATUS_BADGE.DRAFT.tone);
    expect(reversed.tone).not.toBe(DOCUMENT_STATUS_BADGE.POSTED.tone);
  });
});

describe("شيبس فلتر الحالة", () => {
  it("«معكوسة» كانت تسقط في «المزيد…» بلا ترتيب صريح", () => {
    renderFilters();
    // دليل على العيب القديم: بلا ترتيب صريح بتظهر جوه القائمة المنسدلة.
    expect(within(overflowSelect()).queryByRole("option", { name: "معكوسة" })).not.toBeNull();
  });

  it("بترتيب صريح: «مرحّلة» و«معكوسة» شيبس أساسية ومش في «المزيد…»", () => {
    renderFilters(["POSTED", "REVERSED"]);
    expect(screen.getByRole("button", { name: "مرحّلة" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "معكوسة" })).toBeInTheDocument();
    const select = within(overflowSelect());
    expect(select.queryByRole("option", { name: "معكوسة" })).toBeNull();
    expect(select.queryByRole("option", { name: "مرحّلة" })).toBeNull();
  });
});
