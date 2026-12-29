// «إخفاء المعكوس» — طلب أحمد ٢٨/١٢: القوايم تبقى نضيفة والافتراضي إخفاء
// المستندات المعكوسة، والمستخدم يظهرها لما يحتاجها.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { ListFilters } from "../components/ListFilters";

describe("ListFilters — إخفاء المعكوس", () => {
  it("الخيار يظهر فقط لما الشاشة تدعمه، والافتراضي مفعّل", () => {
    const onChange = vi.fn();
    render(
      <ListFilters
        search=""
        onSearchChange={() => undefined}
        hideReversed
        onHideReversedChange={onChange}
      />,
    );
    const box = screen.getByRole("checkbox", { name: "إخفاء المعكوس" }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    expect(onChange).toHaveBeenCalledWith(false);
  });

  it("بلا onHideReversedChange مفيش خيار (شاشة بلا مستندات معكوسة)", () => {
    render(<ListFilters search="" onSearchChange={() => undefined} />);
    expect(screen.queryByRole("checkbox", { name: "إخفاء المعكوس" })).toBeNull();
  });
});
