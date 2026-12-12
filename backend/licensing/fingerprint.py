"""بصمة الجهاز — أجزاء ثابتة نسبيًا، كل جزء مجزَّأ (SHA-256، 12 حرفًا).

الغرض: ربط الترخيص بجهاز بعينه بلا سيرفر ولا اتصال. لا تُجمَع أي بيانات
شخصية: القيم الخام (رقم اللوحة، معرّف المعالج، MachineGuid) لا تُخزَّن ولا
تُرسَل — تُجزَّأ محليًا ويُقارَن الجزء المجزَّأ فقط.

الاختيار مقصود: أجزاء لا تتغير مع إعادة التشغيل أو تحديث البرامج، وتُهمَل
القيم النائبة التي تُكتبها المصانع (To Be Filled By O.E.M. …) لأنها تتكرر
في كل الأجهزة فتضعف البصمة بدل أن تقوّيها.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

# قيم مصنعية عامة أو فارغة — ليست معرّفًا لأي جهاز.
_PLACEHOLDERS = {
    "",
    "none",
    "unknown",
    "default string",
    "to be filled by o.e.m.",
    "to be filled by o.e.m",
    "system serial number",
    "not specified",
    "not applicable",
    "n/a",
    "invalid",
    "0",
    "00000000",
    "ffffffff-ffff-ffff-ffff-ffffffffffff",
}

DEFAULT_THRESHOLD = 2

# استعلام واحد يخرج JSON — أسرع بكثير من أربع عمليات PowerShell منفصلة.
_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$out = [ordered]@{}
$out.uuid  = (Get-CimInstance -ClassName Win32_ComputerSystemProduct).UUID
$out.board = (Get-CimInstance -ClassName Win32_BaseBoard).SerialNumber
$out.cpu   = (Get-CimInstance -ClassName Win32_Processor | Select-Object -First 1).ProcessorId
$out.disk  = (Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DeviceID='C:'").VolumeSerialNumber
$out.guid  = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid).MachineGuid
$out | ConvertTo-Json -Compress
"""


def normalize(value) -> str:
    """يوحّد شكل القيمة ويُسقط القيم النائبة."""
    text = str(value or "").strip()
    if text.lower() in _PLACEHOLDERS:
        return ""
    text = re.sub(r"\s+", "", text).upper()
    if len(text) < 4 or set(text) <= {"0", "-"}:
        return ""
    return text


def digest(value) -> str:
    """جزء البصمة: SHA-256 لأول 12 حرفًا (لا يعود إلى القيمة الخام)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _windows_parts() -> dict:
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_SCRIPT],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        raw = json.loads(completed.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {name: raw.get(name) for name in ("uuid", "board", "cpu", "disk", "guid")}


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _in_container() -> bool:
    return Path("/.dockerenv").exists()


def _unix_parts() -> dict:
    """Linux/Docker: معرّف المضيف الافتراضي (DMI) ورقم اللوحة.

    داخل حاوية Docker يُستثنى `/etc/machine-id` لأنه يُولَّد من جديد لكل حاوية،
    فكان سيُبطل الترخيص عند كل إعادة بناء — وهو ما يحدث في التثبيت المحلي.
    """
    parts = {
        "uuid": _read_text("/sys/class/dmi/id/product_uuid"),
        "board": _read_text("/sys/class/dmi/id/board_serial"),
    }
    if not _in_container():
        parts["machine"] = _read_text("/etc/machine-id")
        node = uuid.getnode()
        if not (node >> 40) & 1:  # البت المحلي = عنوان عشوائي، لا يُعتمد
            parts["mac"] = f"{node:012x}"
    return parts


def collect_parts() -> dict:
    """أجزاء البصمة المجزَّأة للجهاز الحالي — مفتاحها اسم الجزء."""
    raw = _windows_parts() if os.name == "nt" else _unix_parts()
    parts = {}
    for name, value in raw.items():
        cleaned = normalize(value)
        if cleaned:
            parts[name] = digest(cleaned)
    return parts


def fingerprint_document(threshold: int = DEFAULT_THRESHOLD) -> dict:
    """ما يُرسَل للمرخِّص لإصدار الترخيص: الأجزاء المجزَّأة والعتبة."""
    return {"threshold": max(1, int(threshold)), "parts": collect_parts()}
