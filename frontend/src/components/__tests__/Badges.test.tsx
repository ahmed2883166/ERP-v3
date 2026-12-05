import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import {
  DocumentStatusBadge,
  PaymentStatusBadge,
  StatusBadge,
} from "../ui";

describe("StatusBadge", () => {
  it("يعرض النص بداخل شارة", () => {
    render(<StatusBadge tone="green">مسدد</StatusBadge>);
    const badge = screen.getByText("مسدد");
    expect(badge).toBeInTheDocument();
    expect(badge.tagName).toBe("SPAN");
  });
});

describe("DocumentStatusBadge", () => {
  it.each([
    ["DRAFT", "مسودة"],
    ["PENDING_APPROVAL", "بانتظار الاعتماد"],
    ["APPROVED", "معتمدة"],
    ["REJECTED", "مرفوضة"],
    ["POSTED", "مرحّلة"],
    ["REVERSED", "معكوسة"],
    ["CANCELLED", "ملغاة"],
  ])("الحالة %s تظهر «%s»", (status, label) => {
    render(<DocumentStatusBadge status={status} />);
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it("بلا حالة يعرض شرطة، وحالة غير معروفة تعرض نفسها", () => {
    const { rerender } = render(<DocumentStatusBadge status={null} />);
    expect(screen.getByText("—")).toBeInTheDocument();
    rerender(<DocumentStatusBadge status="WEIRD" />);
    expect(screen.getByText("WEIRD")).toBeInTheDocument();
  });
});

describe("PaymentStatusBadge", () => {
  it.each([
    ["paid", "مسدد"],
    ["partial", "مسدد جزئيًا"],
    ["unpaid", "غير مسدد"],
    ["returned", "مرتجعة"],
  ])("الحالة %s تظهر «%s»", (status, label) => {
    render(<PaymentStatusBadge status={status} />);
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it("بلا حالة يعرض شرطة", () => {
    render(<PaymentStatusBadge status={undefined} />);
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});
