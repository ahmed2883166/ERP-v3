// حركات العملاء والموردين على الموبايل (قرار أحمد ٢٨/١٢): الجدول خمسة أعمدة،
// وقاعدة الكروت التلقائية في table-cards.ts تشتغل من ستة أعمدة أو أكتر — فكان
// الجدول ينضغط على ٣٩٠ ويُقصّ عمودا «دائن» و«الرصيد بعد الحركة» خارج الحاوية،
// يعني المستخدم مش شايف رصيده، وهو جوهر الشاشة. الاختبار يثبّت الطلب الصريح
// للكروت، واحترام table-cards.ts له تحت ستة أعمدة، وتعليم عمود الرصيد.
import { describe, expect, it } from "vitest";

const page = (
  import.meta.glob("../PartnersMovements.tsx", {
    query: "?raw",
    import: "default",
    eager: true,
  }) as Record<string, string>
);
const cards = (
  import.meta.glob("../../../table-cards.ts", {
    query: "?raw",
    import: "default",
    eager: true,
  }) as Record<string, string>
);

const pageSource = Object.values(page)[0] ?? "";
const cardsSource = Object.values(cards)[0] ?? "";

describe("حركات العملاء والموردين — كروت الموبايل", () => {
  it("الشاشة تطلب وضع الكروت صراحةً لجدول الحركات", () => {
    expect(pageSource).toMatch(/tableClassName="[^"]*table-cards/);
  });

  it("table-cards.ts يحترم الكلاس اليدوي حتى تحت ستة أعمدة", () => {
    expect(cardsSource).toMatch(/const forced = table\.classList\.contains\("table-cards"\)/);
    expect(cardsSource).toMatch(/forced \|\| visibleHeads\.length >= MIN_COLUMNS/);
  });

  it("عمود «الرصيد بعد الحركة» متعلَّم ليكون أبرز سطر في الكارت", () => {
    expect(pageSource).toMatch(/header: "الرصيد بعد الحركة"[\s\S]{0,160}className: "balance"/);
  });
});
