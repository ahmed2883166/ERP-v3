"""معرّف الجهاز من مصدره في نظام التشغيل — لا من متغير بيئة يملكه العميل.

الترخيص المرتبط بجهاز يقارن معرّفًا واحدًا. كان المعرّف يأتي من `ERP_MACHINE_ID`
في البيئة فقط، ومن ينسخ الترخيص إلى جهاز آخر ينسخ معه المتغير فيمرّ الفحص.
هنا يُقرأ المعرّف من الجهاز نفسه:

  * ويندوز: `HKLM\\SOFTWARE\\Microsoft\\Cryptography` ← `MachineGuid`
  * لينكس: `/etc/machine-id` ثم `/var/lib/dbus/machine-id`

القيمة هي نفسها التي كان ملف التشغيل يضعها في `ERP_MACHINE_ID` (MachineGuid)،
فالتراخيص الصادرة سابقًا تبقى صالحة ولا تحتاج إعادة إصدار. متغير البيئة يبقى
تجاوزًا للاختبارات وأداة المالك فقط، ولا يُقرأ داخل حزمة عميل.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

WINDOWS_KEY = r"SOFTWARE\Microsoft\Cryptography"
WINDOWS_VALUE = "MachineGuid"
LINUX_PATHS = ("/etc/machine-id", "/var/lib/dbus/machine-id")


def _windows_machine_guid() -> str:
    try:
        import winreg  # noqa: PLC0415  (موجود على ويندوز فقط)
    except ImportError:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINDOWS_KEY) as key:
            value, _ = winreg.QueryValueEx(key, WINDOWS_VALUE)
    except OSError:
        return ""
    return str(value or "").strip()


def _linux_machine_id() -> str:
    for candidate in LINUX_PATHS:
        try:
            text = Path(candidate).read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return ""


def os_machine_id() -> str:
    """معرّف الجهاز كما يقرأه النظام. نص فارغ إذا لم يتوفر."""
    if sys.platform.startswith("win"):
        return _windows_machine_guid()
    return _linux_machine_id()


def env_machine_id() -> str:
    """المعرّف من متغير البيئة (تجاوز صريح للاختبارات وأداة المالك)."""
    return (os.environ.get("ERP_MACHINE_ID") or "").strip()


def resolve_machine_id(*, allow_env: bool = True) -> str:
    """المعرّف المعتمد: الجهاز نفسه أولًا، ثم متغير البيئة إن سُمح به."""
    value = os_machine_id()
    if value:
        return value
    if allow_env:
        return env_machine_id()
    return ""
