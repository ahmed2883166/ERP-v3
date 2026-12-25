import { describe, expect, it } from "vitest";
import { humanizeError } from "../errors";
import { localizeDetail } from "../api";

describe("دفعة ٤ — تعريب مركزي", () => {
  it("رسائل DRF الإنجليزية لا تصل خامًا", () => {
    expect(humanizeError("This field is required.")).toContain("مطلوب");
    expect(humanizeError("Enter a valid integer.")).toContain("قيمة صحيحة");
    expect(humanizeError("already exists")).toContain("موجودة بالفعل");
    expect(localizeDetail("This field may not be blank.")).toContain("فارغًا");
  });

  it("كود خام وحده لا يظهر، والعربي من الخادم يمر كما هو", () => {
    expect(humanizeError("some_raw_code")).not.toContain("some_raw_code");
    expect(humanizeError("الفرع مغلق في هذه الفترة")).toBe("الفرع مغلق في هذه الفترة");
    expect(localizeDetail("detail: server denial")).toBe("server denial");
  });
});

import { branchSwitchMessage } from "../App";
import { createPermsFor, isCreatePath } from "../createPerm";

describe("دفعة ٤ — تبديل فرع وبوابة إنشاء", () => {
  it("تأكيد التبديل يعلن أثره، ومع نموذج غير محفوظ يحذّر من فقدانه", () => {
    expect(branchSwitchMessage("فرع الجيزة", false)).toContain("يغيّر نطاق");
    expect(branchSwitchMessage("فرع الجيزة", false)).not.toContain("لم تُحفظ");
    expect(branchSwitchMessage("كل الفروع", true)).toContain("لم تُحفظ");
  });

  it("مسارات /new معروفة الصلاحية للبوابة الموحدة", () => {
    expect(isCreatePath("/retail/invoices/new")).toBe(true);
    expect(createPermsFor("/retail/invoices/new")).toEqual(["retail:create"]);
    expect(isCreatePath("/retail/invoices")).toBe(false);
  });
});
