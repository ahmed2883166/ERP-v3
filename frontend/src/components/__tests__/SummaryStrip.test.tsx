// شريط الملخّص الموحّد: سطر مضغوط فيه «عنوان قيمة» — الجدول هو البطل.
// الاختبار يثبّت إن كل بند يظهر بعنوانه وقيمته، وإن القيمة المهمة (الصافي/
// الإجمالي) بتاخد الدرجة الأكبر، وإن الشريط بيلف بدل ما يعمل تمرير أفقي.
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import { SummaryStrip } from "../SummaryStrip";

describe("SummaryStrip", () => {
  it("يعرض كل بند بعنوانه وقيمته", () => {
    render(
      <SummaryStrip
        items={[
          { label: "رصيد افتتاحي", value: "1,000.00" },
          { label: "مدين", value: "250.00" },
          { label: "الصافي", value: "750.00", strong: true },
        ]}
      />,
    );
    expect(screen.getByText("رصيد افتتاحي")).toBeInTheDocument();
    expect(screen.getByText("1,000.00")).toBeInTheDocument();
    expect(screen.getByText("مدين")).toBeInTheDocument();
    expect(screen.getByText("250.00")).toBeInTheDocument();
    expect(screen.getByText("الصافي")).toBeInTheDocument();
  });

  it("يميّز القيمة الأبرز بدرجة أكبر بدون لون جديد", () => {
    render(<SummaryStrip items={[{ label: "الصافي", value: "750.00", strong: true }]} />);
    const strong = screen.getByText("750.00");
    expect(strong.tagName).toBe("STRONG");
    expect(strong.style.fontSize).toBe("1.05em");
  });

  it("سطر واحد بيلف على الشاشات الضيقة (مفيش تمرير أفقي)", () => {
    const { container } = render(
      <SummaryStrip items={[{ label: "أ", value: "1" }, { label: "ب", value: "2" }]} />,
    );
    const strip = container.firstElementChild as HTMLElement;
    expect(strip.style.flexWrap).toBe("wrap");
    expect(strip.style.display).toBe("flex");
  });
});
