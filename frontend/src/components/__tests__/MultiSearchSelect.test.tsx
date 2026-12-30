import { describe, expect, it } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { MultiSearchSelect } from "../MultiSearchSelect";

const OPTIONS = [
  { value: "5", label: "مورد أ", extra: "01000000000" },
  { value: "6", label: "مورد ب", extra: "01111111111" },
  { value: "7", label: "شركة النور", extra: "01222222222" },
];

function Harness() {
  const [values, setValues] = useState<string[]>([]);
  return (
    <MultiSearchSelect
      label="الموردون المسموحون"
      values={values}
      onChange={setValues}
      options={OPTIONS}
    />
  );
}

const input = () => screen.getByLabelText("الموردون المسموحون") as HTMLInputElement;

function type(text: string) {
  fireEvent.focus(input());
  fireEvent.change(input(), { target: { value: text } });
}

describe("MultiSearchSelect — اختيار متعدد", () => {
  it("يضيف المورّد كشريحة والقيمة تتحفظ", () => {
    render(<Harness />);
    type("مورد أ");
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(screen.getByText("مورد أ")).toBeTruthy();
    expect(input().getAttribute("data-value")).toBe("5");
  });

  it("البحث بالكود/الهاتف يوصل لنفس المورّد", () => {
    render(<Harness />);
    type("0122222");
    const listId = input().getAttribute("aria-controls") as string;
    const list = document.getElementById(listId) as HTMLElement;
    fireEvent.click(within(list).getByText("شركة النور"));
    expect(input().getAttribute("data-value")).toBe("7");
  });

  it("لا يكرر نفس المورّد مرتين", () => {
    render(<Harness />);
    type("مورد أ");
    fireEvent.keyDown(input(), { key: "Enter" });
    type("مورد أ");
    // الخيار المختار بيختفي من القايمة، فمفيش إيه يتضاف تاني.
    const listId = input().getAttribute("aria-controls") as string;
    const list = document.getElementById(listId) as HTMLElement;
    expect(within(list).queryByText("مورد أ")).toBeNull();
    expect(input().getAttribute("data-value")).toBe("5");
  });

  it("زر × يشيل الشريحة والقيمة", () => {
    render(<Harness />);
    type("مورد ب");
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(input().getAttribute("data-value")).toBe("6");
    fireEvent.click(screen.getByRole("button", { name: "إزالة مورد ب" }));
    expect(input().getAttribute("data-value")).toBe("");
    // الشرائح بقت فاضية: زر الإزالة اختفى.
    expect(screen.queryByRole("button", { name: "إزالة مورد ب" })).toBeNull();
    // والمورّد رجع يظهر في القايمة كخيار متاح (مش مختار).
    const list = screen.getByRole("listbox");
    const option = within(list).getByRole("option", { name: /مورد ب/ });
    expect(option.getAttribute("aria-selected")).toBe("false");
  });

  it("Backspace على خانة فاضية يشيل آخر شريحة", () => {
    render(<Harness />);
    type("مورد أ");
    fireEvent.keyDown(input(), { key: "Enter" });
    type("مورد ب");
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(input().getAttribute("data-value")).toBe("5,6");
    fireEvent.keyDown(input(), { key: "Backspace" });
    expect(input().getAttribute("data-value")).toBe("5");
  });
});
