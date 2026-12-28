// «إعدادات المرتبات» — بند واحد في القائمة يجمع خمس شاشات إعداد كانت
// متناثرة تحت الموارد البشرية (قرار أحمد ٢٨/١٢):
//   البنود · تطبيق بند · التأمينات · شرائح ضريبة المرتبات · قواعد الحساب والحوافز.
//
// الشاشات القديمة نفسها تُركَّب جوه التابات — مفيش نسخة ثانية من المنطق ولا
// من النماذج، فالتعديل في الشاشة الأصلية يظهر هنا فورًا. مساراتها القديمة
// تفضل شغالة (الراوتس ما اتشالتش)، لكنها ما بقتش بنودًا في القائمة.
//
// التاب في الـURL (`?tab=insurance`) فيبقى محفوظًا عند إعادة التحميل ويصلح
// كرابط مشاركة. التاب يُركَّب أول ما يُفتح ويبقى مركّبًا بعدها (مخفيًا
// بالـCSS) فلا يضيع إدخال لما المستخدم يتنقل بين التابات.
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { PageHeader } from "../../components/ui";
import { SectionTabPanel, SectionTabs } from "../../components/SectionTabs";
import PayrollComponentsPage from "./PayrollComponents";
import ComponentApplyPage from "./ComponentAssign";
import InsurancePage from "./Insurance";
import TaxSettingsPage from "./TaxSettings";
import RulesPage from "./Rules";
import {
  PAYROLL_SETTINGS_TABS,
  isPayrollSettingsTab,
  type PayrollSettingsTab,
} from "./payrollSettingsTabs";

const ID_PREFIX = "payroll-settings";

export default function PayrollSettingsPage() {
  const [params, setParams] = useSearchParams();
  const fromUrl = params.get("tab");
  const active: PayrollSettingsTab = isPayrollSettingsTab(fromUrl) ? fromUrl : "items";

  // الأقسام اللي اتفتحت مرة على الأقل — الباقي مايتحمّلش قبل وقته.
  const [opened, setOpened] = useState<PayrollSettingsTab[]>([active]);
  useEffect(() => {
    setOpened((prev) => (prev.includes(active) ? prev : [...prev, active]));
  }, [active]);

  const openTabs = useMemo(
    () => PAYROLL_SETTINGS_TABS.filter((tab) => opened.includes(tab.key)),
    [opened],
  );

  const select = (tab: PayrollSettingsTab) => {
    const next = new URLSearchParams(params);
    if (tab === "items") next.delete("tab");
    else next.set("tab", tab);
    setParams(next, { replace: true });
  };

  return (
    <div className="payroll-settings-page">
      <PageHeader
        title="إعدادات المرتبات"
        subtitle="البنود وتطبيقها، والتأمينات وشرائح الضريبة، وقواعد الحساب والحوافز — كلها في شاشة واحدة"
      />
      <SectionTabs
        tabs={PAYROLL_SETTINGS_TABS}
        active={active}
        onChange={select}
        idPrefix={ID_PREFIX}
        ariaLabel="أقسام إعدادات المرتبات"
      />
      <div className="payroll-settings-body">
        {openTabs.map((tab) => (
          <SectionTabPanel
            key={tab.key}
            tab={tab.key}
            active={tab.key === active}
            idPrefix={ID_PREFIX}
          >
            {tab.key === "items" && <PayrollComponentsPage />}
            {tab.key === "apply" && <ComponentApplyPage />}
            {tab.key === "insurance" && <InsurancePage />}
            {tab.key === "tax" && <TaxSettingsPage />}
            {tab.key === "rules" && <RulesPage />}
          </SectionTabPanel>
        ))}
      </div>
    </div>
  );
}
