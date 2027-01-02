import { describe, expect, it } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { SearchSelect } from "../SearchSelect";

const OPTIONS = [
  { value: "12", label: "المخزون", code: "1200" },
  { value: "13", label: "الصندوق", code: "1210" },
];

function Harness() {
  const [value, setValue] = useState("");
  return (
    <SearchSelect
      label="الحساب"
      value={value}
      onChange={setValue}
      options={OPTIONS}
      emptyLabel={null}
    />
  );
}

const input = () => screen.getByLabelText("الحساب") as HTMLInputElement;

function pick(text: string) {
  fireEvent.focus(input());
  fireEvent.change(input(), { target: { value: text } });
  const listId = input().getAttribute("aria-controls") as string;
  const list = document.getElementById(listId) as HTMLElement;
  fireEvent.click(within(list).getByText(new RegExp(text)));
}

describe("SearchSelect — عرض القيمة المختارة", () => {
  it("بعد الاختيار الخانة تعرض الكود والاسم بشكل ثابت", () => {
    render(<Harness />);
    pick("المخزون");
    // القيمة ظاهرة للمستخدم، مش مخبية في الحالة.
    expect(input().value).toBe("1200 — المخزون");
    expect(input().getAttribute("data-value")).toBe("12");
  });

  it("زر × يفضّي القيمة والعرض", () => {
    render(<Harness />);
    pick("المخزون");
    expect(input().value).toBe("1200 — المخزون");
    fireEvent.click(screen.getByRole("button", { name: "مسح الحساب" }));
    expect(input().value).toBe("");
    expect(input().getAttribute("data-value")).toBe("");
  });

  it("الكتابة فوق قيمة مختارة تبدأ بحثًا جديدًا والقيمة القديمة تفضل لحد الاختيار", () => {
    render(<Harness />);
    pick("المخزون");
    // المستخدم بيفتح الخانة ويكتب من غير ما يدوس ×.
    fireEvent.focus(input());
    fireEvent.change(input(), { target: { value: "الصن" } });
    // نص البحث ظاهر، لكن القيمة المحفوظة ما اتمسحتش.
    expect(input().value).toBe("الصن");
    expect(input().getAttribute("data-value")).toBe("12");
    // وبعد اختيار بديل تتغيّر القيمة والعرض مع بعض.
    pick("الصندوق");
    expect(input().value).toBe("1210 — الصندوق");
    expect(input().getAttribute("data-value")).toBe("13");
  });

  it("النقر على الخانة بعد الاختيار يفتح القايمة ولا يمسح القيمة", () => {
    render(<Harness />);
    pick("المخزون");
    // القايمة اتقفلت بعد الاختيار والتركيز لسه في الخانة.
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(input().value).toBe("1200 — المخزون");
    // نقرة واحدة على الخانة (من غير كتابة ولا ×) تفتح القايمة من تاني.
    fireEvent.click(input());
    expect(screen.getByRole("listbox")).toBeTruthy();
    // والقيمة زي ما هي، والخيار الحالي معلَّم في القايمة.
    expect(input().value).toBe("1200 — المخزون");
    expect(input().getAttribute("data-value")).toBe("12");
    const list = document.getElementById(input().getAttribute("aria-controls") as string) as HTMLElement;
    expect(within(list).getByRole("option", { name: /1200 — المخزون/ })).toBeTruthy();
  });

  it("Escape بعد كتابة بحث يرجع لعرض القيمة المختارة بدل ما يمسحها", () => {
    render(<Harness />);
    pick("المخزون");
    fireEvent.focus(input());
    fireEvent.change(input(), { target: { value: "الصن" } });
    fireEvent.keyDown(input(), { key: "Escape" });
    expect(input().value).toBe("1200 — المخزون");
    expect(input().getAttribute("data-value")).toBe("12");
  });
});

describe("SearchSelect — الاختيار بالماوس (عيب ٢ يناير)", () => {
  // العيب: mousedown على الخيار كان بيسحب التركيز من الخانة → onBlur يجدول
  // إغلاق القايمة → onClick بيضيع → السطر مش بيتضاف. الحل: منع الـdefault
  // على pointerdown/mousedown فيبقى التركيز في الخانة والنقر يوصل كامل.
  it("النقر الكامل (pointerdown + mousedown + click) بيسجّل الاختيار", () => {
    render(<Harness />);
    fireEvent.focus(input());
    fireEvent.change(input(), { target: { value: "الصندوق" } });
    const listId = input().getAttribute("aria-controls") as string;
    const list = document.getElementById(listId) as HTMLElement;
    const option = within(list).getByText(/الصندوق/).closest("button") as HTMLElement;
    fireEvent.pointerDown(option);
    fireEvent.mouseDown(option);
    fireEvent.click(option);
    expect(input().getAttribute("data-value")).toBe("13");
    expect(input().value).toBe("1210 — الصندوق");
  });

  it("mousedown على الخيار ما بيقفلش القايمة قبل النقر", () => {
    render(<Harness />);
    fireEvent.focus(input());
    const listId = input().getAttribute("aria-controls") as string;
    const list = document.getElementById(listId) as HTMLElement;
    const option = within(list).getAllByRole("option")[0];
    const event = new MouseEvent("mousedown", { bubbles: true, cancelable: true });
    option.dispatchEvent(event);
    // preventDefault مطلوب: بدونه الخانة تفقد التركيز والقايمة تتقفل.
    expect(event.defaultPrevented).toBe(true);
  });

  it("الضغط بره القايمة بيقفلها بلا ما يغيّر القيمة", () => {
    render(<Harness />);
    pick("المخزون");
    fireEvent.focus(input());
    fireEvent.blur(input());
    fireEvent.click(document.body);
    expect(input().getAttribute("data-value")).toBe("12");
  });
});
