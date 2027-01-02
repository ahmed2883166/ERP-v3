// بناء سطور القوائم المالية للورق المطبوع — عرض فقط.
//
// كل رقم هنا يأتي جاهزًا من خدمة التقرير (reports/services) أو من إجمالي بند
// معروض في نفس التقرير؛ لا يُعاد حساب رصيد ولا تصنيف حساب. الترتيب هو الشكل
// الرسمي: أصول غير متداولة ثم متداولة، خصوم متداولة ثم طويلة الأجل، حقوق
// الملكية وحدها، ثم سطر المطابقة.
import { fmtMoney } from "../api";
import { ACCOUNT_KIND_AR, labelOf } from "../labels";
import type { StatementColumn, StatementRow } from "../components/StatementSheet";

export interface StmtLine {
  code: string;
  name: string;
  balance: string | number;
  is_zero?: boolean;
  level?: number;
  contra_codes?: string[];
  contra_of?: string | null;
}

export interface StmtSection {
  key: string;
  label: string;
  total: string | number;
  net_total?: string | number;
  contra_total?: string | number;
  lines: StmtLine[];
}

export interface StmtBalanceSheet {
  assets: string | number;
  liabilities: string | number;
  equity: string | number;
  net_income: string | number;
  total_equity: string | number;
  difference: string | number;
  balanced: boolean;
  sections?: StmtSection[];
  estimated_class_count?: number;
  net_income_note_ar?: string | null;
  /** إفصاح جاري الفروع (1900) — يُطبع تحت الورقة حين يوجد جاري. */
  inter_branch_clearing?: string | number;
  inter_branch_elimination?: string | number;
  inter_branch_note_ar?: string | null;
}

export interface StmtIncomeStatement {
  activity_revenue?: string | number;
  revenue: string | number;
  cogs: string | number;
  project_costs: string | number;
  gross_profit: string | number;
  other_revenue?: string | number;
  standard_cost_variance: string | number;
  stock_difference: string | number;
  stock_surplus?: string | number;
  other_expenses: string | number;
  /** مجموعات المصروفات التشغيلية (٢٨/١٢): مجموعها = other_expenses بالقرش.
   *  الخادم يرسلها في نفس الحمولة؛ الشاشة تطوي إجمالياتها افتراضيًا. */
  selling_expenses?: string | number;
  admin_expenses?: string | number;
  depreciation_expense?: string | number;
  misc_expenses?: string | number;
  expense_groups?: Record<string, string | number>;
  /** هل الإهلاك مقروء من حساب مربوط على الأصل/فئته؟ (false = الافتراضي 6400). */
  depreciation_mapped?: boolean;
  net_income: string | number;
  sections?: { key: string; label: string; total: string | number; lines: { code: string; name: string; balance: string | number }[] }[];
}

const num = (value: string | number | undefined | null): number => Number(value ?? 0);
/** مبلغ سالب بين قوسين كما في المطبوعات المحاسبية. */
const money = (value: string | number | undefined | null): string => fmtMoney(String(num(value)));

interface RowOptions {
  /** إظهار أكواد الحسابات قبل الأسماء. */
  showCodes?: boolean;
  /** إظهار الحسابات الصفرية. */
  showZeros?: boolean;
  /** إظهار سطور الحسابات التفصيلية (وإلا الإجماليات فقط). */
  detail?: boolean;
}

function lineRows(
  lines: StmtLine[],
  priorByCode: Map<string, number>,
  options: RowOptions,
  withPrior: boolean,
): StatementRow[] {
  const visible = (options.showZeros ? lines : lines.filter((line) => !line.is_zero)).filter(
    (line) => !line.contra_of,
  );
  return visible.map((line) => {
    const cells = [
      options.showCodes === false ? line.name : `${line.code} — ${line.name}`,
      money(line.balance),
    ];
    if (withPrior) cells.push(money(priorByCode.get(line.code) ?? 0));
    return {
      cells,
      kind: "line" as const,
      indent: 10 + (line.level ?? 0) * 10,
    };
  });
}

function groupRow(label: string, withPrior: boolean, amount?: string): StatementRow {
  const cells = [label, amount ?? ""];
  if (withPrior) cells.push("");
  return { cells, kind: "group" };
}

function amountRow(
  label: string,
  value: string | number,
  withPrior: boolean,
  priorValue?: number,
  kind: StatementRow["kind"] = "subtotal",
): StatementRow {
  const cells = [label, money(value)];
  if (withPrior) cells.push(priorValue === undefined ? "" : money(priorValue));
  return { cells, kind };
}

function noteRow(text: string, withPrior: boolean): StatementRow {
  const cells = [text, ""];
  if (withPrior) cells.push("");
  return { cells, kind: "note" };
}

function spacerRow(withPrior: boolean): StatementRow {
  const cells = ["", ""];
  if (withPrior) cells.push("");
  return { cells, kind: "spacer" };
}

/** خريطة كود ← رصيد من قائمة أقسام ميزانية (لسنة المقارنة). */
export function priorBalances(sheet: StmtBalanceSheet | null | undefined): Map<string, number> {
  const map = new Map<string, number>();
  for (const section of sheet?.sections ?? []) {
    for (const line of section.lines ?? []) map.set(line.code, num(line.balance));
  }
  return map;
}

const ASSET_ORDER = ["non_current_assets", "current_assets", "assets", "unclassified_assets"];
const LIABILITY_ORDER = ["current_liabilities", "non_current_liabilities", "liabilities", "unclassified_liabilities"];

/**
 * سطور الميزانية بالشكل الرسمي: كل قسم بمجموعه، ثم إجمالي الأصول، ثم
 * الخصوم، ثم حقوق الملكية، ثم سطر المطابقة. أي حساب بلا تصنيف يظهر في
 * قسم «بنود تحتاج تصنيف» في الآخر مع تحذير — لا يُخبّى ولا يُوزَّع بالتخمين.
 */
export function balanceSheetRows(
  sheet: StmtBalanceSheet,
  prior: StmtBalanceSheet | null,
  options: RowOptions = {},
): StatementRow[] {
  const withPrior = Boolean(prior);
  const priorMap = priorBalances(prior);
  const priorSections = new Map((prior?.sections ?? []).map((section) => [section.key, section]));
  const sections = new Map((sheet.sections ?? []).map((section) => [section.key, section]));
  const rows: StatementRow[] = [];
  const detail = options.detail !== false;

  const sectionBlock = (key: string, showSubtotal = true) => {
    const section = sections.get(key);
    if (!section) return;
    const lines = options.showZeros ? section.lines : section.lines.filter((line) => !line.is_zero);
    if (lines.length === 0 && num(section.total) === 0) return;
    rows.push(groupRow(section.label, withPrior));
    if (detail) rows.push(...lineRows(section.lines, priorMap, options, withPrior));
    if (!showSubtotal) return;
    const priorTotal = priorSections.get(key)?.total;
    rows.push(amountRow(`إجمالي ${section.label}`, section.total, withPrior, priorTotal === undefined ? undefined : num(priorTotal), "subtotal"));
  };

  // عدد الأقسام التي ستظهر فعلًا: قسم واحد فقط يعني أن مجموعه هو الإجمالي
  // نفسه، فيُطبع الإجمالي مرة واحدة بدل رقمين متتاليين بالمعنى ذاته.
  const visibleSections = (order: string[]) =>
    order
      .filter((key) => !key.startsWith("unclassified"))
      .filter((key) => {
        const section = sections.get(key);
        if (!section) return false;
        const lines = options.showZeros ? section.lines : section.lines.filter((line) => !line.is_zero);
        return lines.length > 0 || num(section.total) !== 0;
      });

  // الأصول: غير متداولة ثم متداولة (الشكل الرسمي)، ثم إجمالي الأصول.
  const assetKeysVisible = visibleSections(ASSET_ORDER);
  for (const key of assetKeysVisible) sectionBlock(key, assetKeysVisible.length > 1);
  rows.push(amountRow("إجمالي الأصول", sheet.assets, withPrior, prior ? num(prior.assets) : undefined, "total"));
  rows.push(spacerRow(withPrior));

  // الخصوم: متداولة ثم طويلة الأجل، ثم إجمالي الخصوم.
  const liabilityKeysVisible = visibleSections(LIABILITY_ORDER);
  for (const key of liabilityKeysVisible) sectionBlock(key, liabilityKeysVisible.length > 1);
  rows.push(amountRow("إجمالي الخصوم", sheet.liabilities, withPrior, prior ? num(prior.liabilities) : undefined, "total"));

  // حقوق الملكية وحدها، ثم صافي ربح الفترات، ثم إجمالي حقوق الملكية.
  const equitySection = sections.get("equity");
  if (equitySection) {
    rows.push(groupRow(equitySection.label, withPrior));
    if (detail) rows.push(...lineRows(equitySection.lines, priorMap, options, withPrior));
  }
  if (num(sheet.net_income) !== 0) {
    const priorEquity = prior ? num(prior.total_equity) - num(prior.equity) : undefined;
    rows.push(amountRow("صافي ربح الفترات", sheet.net_income, withPrior, priorEquity, "line"));
  }
  rows.push(amountRow("إجمالي حقوق الملكية", sheet.total_equity, withPrior, prior ? num(prior.total_equity) : undefined, "total"));

  // قسم إلغاء جاري الفروع: يُرسم صراحةً بعد حقوق الملكية — الطرف المدين في
  // الفرع المرسل والطرف الدائن الذي يُلغيه، صافي القسم صفر فلا يتغيّر أي
  // إجمالي. بلا جاري بين الفروع لا قسم في الرد، فلا سطر إطلاقًا.
  const eliminationSection = sections.get("eliminations");
  if (eliminationSection) {
    rows.push(groupRow(eliminationSection.label, withPrior));
    if (detail) rows.push(...lineRows(eliminationSection.lines, priorMap, options, withPrior));
    rows.push(
      amountRow(
        `صافي ${eliminationSection.label}`,
        eliminationSection.net_total ?? "0.00",
        withPrior,
        undefined,
        "subtotal",
      ),
    );
  }

  const totalLiabilitiesAndEquity = num(sheet.liabilities) + num(sheet.total_equity);
  const priorBoth = prior ? num(prior.liabilities) + num(prior.total_equity) : undefined;
  rows.push(
    amountRow("إجمالي الخصوم وحقوق الملكية", totalLiabilitiesAndEquity, withPrior, priorBoth, "total"),
  );

  rows.push(spacerRow(withPrior));
  const difference = num(sheet.difference);
  rows.push(
    noteRow(
      difference === 0
        ? `المطابقة: إجمالي الأصول = إجمالي الخصوم + حقوق الملكية (${money(sheet.assets)}) ✓`
        : `تنبيه: غير متوازنة — إجمالي الأصول ${money(sheet.assets)} مقابل ${money(totalLiabilitiesAndEquity)}، الفرق ${money(difference)}`,
      withPrior,
    ),
  );

  // بنود بلا تصنيف: قسم مستقل في الآخر مع تحذير، فلا يضيع رقم.
  const unclassified = ["unclassified_assets", "unclassified_liabilities"]
    .map((key) => sections.get(key))
    .filter((section): section is StmtSection => Boolean(section && section.lines.length > 0));
  if (unclassified.length > 0) {
    const unclassifiedCount = unclassified.reduce((total, section) => total + section.lines.length, 0);
    rows.push(spacerRow(withPrior));
    rows.push(groupRow(`بنود تحتاج تصنيف — عدد الحسابات: ${unclassifiedCount}`, withPrior));
    for (const section of unclassified) {
      if (detail) rows.push(...lineRows(section.lines, priorMap, options, withPrior));
      const priorTotal = priorSections.get(section.key)?.total;
      rows.push(
        amountRow(
          `إجمالي ${section.label}`,
          section.total,
          withPrior,
          priorTotal === undefined ? undefined : num(priorTotal),
          "subtotal",
        ),
      );
    }
    rows.push(
      noteRow(
        `هذه الحسابات بلا «تصنيف القوائم» فلم تدخل أصولًا متداولة ولا غير متداولة ولا خصومًا. `
          + `افتح دليل الحسابات ← الحساب ← «تصنيف القوائم» واختر له قسمه (أصول/خصوم متداولة أو طويلة الأجل)، `
          + "فيظهر في قسمه وتظل الميزانية متوازنة.",
        withPrior,
      ),
    );
  }
  if (num(sheet.estimated_class_count) > 0) {
    rows.push(
      noteRow(
        `${sheet.estimated_class_count} حسابًا بتصنيف تقديري لم يُؤكَّد بعد — راجعه في دليل الحسابات.`,
        withPrior,
      ),
    );
  }
  return rows;
}

/**
 * سطور قائمة الدخل بالترتيب المطلوب: إيراد النشاط، تكلفة المبيعات،
 * التكاليف المباشرة، مجمل الربح، إيرادات أخرى، مصروفات، نتيجة التشغيل،
 * ثم البنود الأخرى، ثم صافي الربح. الإجماليات من التقرير نفسه.
 */
export function incomeStatementRows(
  data: StmtIncomeStatement,
  prior: StmtIncomeStatement | null,
  options: RowOptions = {},
): StatementRow[] {
  const withPrior = Boolean(prior);
  const sections = new Map((data.sections ?? []).map((section) => [section.key, section]));
  const priorSections = new Map((prior?.sections ?? []).map((section) => [section.key, section]));
  const rows: StatementRow[] = [];
  const detail = options.detail !== false;

  // بنود المصروف تُعرض بالسالب بين قوسين (خصم في القائمة)، فتجميع العمود
  // يعطي مجمل الربح ثم نتيجة التشغيل ثم صافي الربح بلا لبس في الإشارة.
  const sectionBlock = (key: string, fallback: string, negative = false, alwaysShow = false) => {
    const section = sections.get(key);
    if (!section) return;
    // بند الإيراد وتكلفة البضاعة يظهران دائمًا: شركة بلا حركة أو بتصنيف
    // ناقص كانت تطبع «مجمل الربح» و«صافي الربح» فقط، فيقرأ المستخدم نتيجة
    // بلا بنودها (عيب ٢ يناير). باقي البنود تظل تُخفى وهي صفر بلا سطور.
    if (!alwaysShow && section.lines.length === 0 && num(section.total) === 0) return;
    const sign = negative ? -1 : 1;
    // اسم الورقة لا اسم البند الداخلي: «مصروفات أخرى» في الخدمة هي
    // «مصروفات تشغيلية» في القائمة المطبوعة (القارئ يقرأ الورقة لا الكود).
    rows.push(groupRow(fallback, withPrior));
    if (detail) {
      rows.push(
        ...section.lines.map((line) => {
          const cells = [
            options.showCodes === false ? line.name : `${line.code} — ${line.name}`,
            money(sign * num(line.balance)),
          ];
          if (withPrior) {
            const priorLine = (priorSections.get(key)?.lines ?? []).find((item) => item.code === line.code);
            cells.push(money(sign * num(priorLine?.balance ?? 0)));
          }
          return { cells, kind: "line" as const, indent: 10 };
        }),
      );
    }
    const priorTotal = priorSections.get(key)?.total;
    rows.push(
      amountRow(
        `إجمالي ${fallback}`,
        sign * num(section.total),
        withPrior,
        priorTotal === undefined ? undefined : sign * num(priorTotal),
        "subtotal",
      ),
    );
  };

  sectionBlock("activity_revenue", "إيراد النشاط", false, true);
  sectionBlock("cogs", "تكلفة البضاعة المباعة", true, true);
  sectionBlock("project_costs", "تكاليف مباشرة (مشاريع وخدمات)", true);
  rows.push(amountRow("مجمل الربح", data.gross_profit, withPrior, prior ? num(prior.gross_profit) : undefined, "total"));

  // المصروفات التشغيلية مفصولة (٢٨/١٢): بيعية وتوزيعية · إدارية وعمومية ·
  // الإهلاك · أخرى. كل مجموعة بند مستقل، ومجموعها = إجمالي المصروفات.
  sectionBlock("selling_expenses", "مصروفات بيعية وتوزيعية", true);
  sectionBlock("admin_expenses", "مصروفات إدارية وعمومية", true);
  sectionBlock("depreciation_expense", "الإهلاك", true);
  // الإهلاك بحساب افتراضي 6400 لو مفيش ربط على الأصل/فئته — يُعلَن ولا يُخفى.
  if (data.depreciation_mapped === false) {
    rows.push({ cells: ["الإهلاك: غير مربوط بأصل — الحساب الافتراضي 6400"], kind: "line", indent: 10 });
  }
  sectionBlock("misc_expenses", "مصروفات أخرى", true);

  const operating = num(data.gross_profit) - num(data.other_expenses);
  const priorOperating = prior ? num(prior.gross_profit) - num(prior.other_expenses) : undefined;
  rows.push(amountRow("الربح التشغيلي", operating, withPrior, priorOperating, "total"));

  // بنود أخرى بعد نتيجة التشغيل: إيرادات أخرى وفروق التكلفة المعيارية
  // وفروق المخزون وفائض الجرد — ثم صافي الربح من التقرير نفسه.
  sectionBlock("other_revenue", "إيرادات أخرى");
  const variance = num(data.standard_cost_variance);
  const stockDiff = num(data.stock_difference);
  const surplus = num(data.stock_surplus ?? 0);
  if (variance !== 0) rows.push(amountRow("فروق التكلفة المعيارية", -variance, withPrior, undefined, "line"));
  if (stockDiff !== 0) rows.push(amountRow("فروق المخزون", -stockDiff, withPrior, undefined, "line"));
  if (surplus !== 0) rows.push(amountRow("فائض الجرد", surplus, withPrior, undefined, "line"));

  rows.push(amountRow("صافي الربح", data.net_income, withPrior, prior ? num(prior.net_income) : undefined, "total"));
  return rows;
}

/** بند داخل قسم تدفقات: التدفق مجمّعًا على حساب المقابل (٢ يناير). */
export interface StmtCashFlowItem {
  code: string;
  name: string;
  inflows: string;
  outflows: string;
  net: string;
}

export interface StmtCashFlowSection {
  inflows: string;
  outflows: string;
  net: string;
  items?: StmtCashFlowItem[];
}

export interface StmtCashFlow {
  operating: StmtCashFlowSection;
  investing: StmtCashFlowSection;
  financing: StmtCashFlowSection;
  net_cash_flow: string;
  opening_cash: string;
  closing_cash: string;
  method?: string;
}

/** سطور التدفقات النقدية: بند لكل نشاط بوارد/صادر/صافي، ثم رصيد أول وآخر. */
export function cashFlowRows(current: StmtCashFlow, prior: StmtCashFlow | null): StatementRow[] {
  const withPrior = Boolean(prior);
  const rows: StatementRow[] = [];
  const sections: { key: "operating" | "investing" | "financing"; label: string }[] = [
    { key: "operating", label: "التدفقات التشغيلية" },
    { key: "investing", label: "التدفقات الاستثمارية" },
    { key: "financing", label: "التدفقات التمويلية" },
  ];
  for (const section of sections) {
    rows.push(groupRow(section.label, withPrior));
    const item = current[section.key];
    const priorItem = prior?.[section.key];
    // بنود القسم: بند لكل حساب مقابل بمبلغه الصافي — كانت القائمة تطبع
    // وارد/صادر مجمّعين بس، فما كانش باين إيه اللي جوّه (طلب ٢ يناير).
    for (const flowItem of item.items ?? []) {
      const priorFlow = (priorItem?.items ?? []).find((candidate) => candidate.code === flowItem.code);
      rows.push({
        cells: withPrior
          ? [flowItem.name, money(flowItem.net), money(priorFlow?.net ?? 0)]
          : [flowItem.name, money(flowItem.net)],
        kind: "line",
        indent: 12,
      });
    }
    rows.push({
      cells: withPrior
        ? ["وارد", money(item.inflows), money(priorItem?.inflows ?? 0)]
        : ["وارد", money(item.inflows)],
      kind: "line",
      indent: 12,
    });
    rows.push({
      cells: withPrior
        ? ["صادر", money(-num(item.outflows)), money(-num(priorItem?.outflows ?? 0))]
        : ["صادر", money(-num(item.outflows))],
      kind: "line",
      indent: 12,
    });
    rows.push(
      amountRow(`صافي ${section.label}`, item.net, withPrior, priorItem ? num(priorItem.net) : undefined, "subtotal"),
    );
  }
  rows.push(amountRow("صافي التدفق النقدي", current.net_cash_flow, withPrior, prior ? num(prior.net_cash_flow) : undefined, "total"));
  rows.push(spacerRow(withPrior));
  rows.push(amountRow("رصيد النقدية أول الفترة", current.opening_cash, withPrior, prior ? num(prior.opening_cash) : undefined, "line"));
  rows.push(amountRow("رصيد النقدية آخر الفترة", current.closing_cash, withPrior, prior ? num(prior.closing_cash) : undefined, "total"));
  return rows;
}

export interface StmtTrialRow {
  code?: string;
  account: string;
  kind?: string;
  openingDebit: string | number;
  openingCredit: string | number;
  movementDebit: string | number;
  movementCredit: string | number;
  closingDebit: string | number;
  closingCredit: string | number;
}

export interface StmtTrialTotals {
  openingDebit: string | number;
  openingCredit: string | number;
  movementDebit: string | number;
  movementCredit: string | number;
  closingDebit: string | number;
  closingCredit: string | number;
}

// اسم نوع الحساب من خريطة التسميات نفسها التي تستخدمها الشاشة: الورقة
// والشاشة تقولان الشيء نفسه («التزامات» لا «خصوم» في إحداهما).
/** سطور ميزان المراجعة: كود، حساب، نوع، ثم أرصدة أول/حركة/آخر. */
export function trialBalanceRows(rows: StmtTrialRow[], totals: StmtTrialTotals): StatementRow[] {
  const out: StatementRow[] = rows.map((row) => ({
    cells: [
      row.code ?? "—",
      row.account,
      labelOf(ACCOUNT_KIND_AR, row.kind),
      money(row.openingDebit),
      money(row.openingCredit),
      money(row.movementDebit),
      money(row.movementCredit),
      money(row.closingDebit),
      money(row.closingCredit),
    ],
    kind: "line",
  }));
  out.push({
    cells: [
      "الإجمالي",
      "",
      "",
      money(totals.openingDebit),
      money(totals.openingCredit),
      money(totals.movementDebit),
      money(totals.movementCredit),
      money(totals.closingDebit),
      money(totals.closingCredit),
    ],
    kind: "total",
  });
  return out;
}

/** أعمدة القوائم ذات العمودين: البند + الحالي (+ السابق عند وجود مقارنة). */
export function statementColumns(withPrior: boolean, label = "البيان"): StatementColumn[] {
  const columns: StatementColumn[] = [
    { label },
    { label: "الفترة الحالية", numeric: true },
  ];
  if (withPrior) columns.push({ label: "الفترة السابقة", numeric: true });
  return columns;
}
