"""ملفات حالة محلية: آخر لحظة شوهد فيها البرنامج بترخيص سارٍ.

تُكتب في أكثر من مكان (مجلد النسخ، مجلد الترخيص، مجلد المستخدم) لأن شاهدًا
واحدًا يُحذف بسهولة. ولا تُكتب قيمة أقدم من المحفوظة أبدًا: الكتابة بوقت
مُرجَع للخلف كانت ستمحو الدليل الذي نبحث عنه.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timezone
from pathlib import Path

STATE_NAME = ".licensing-state.json"


def _as_moment(value) -> datetime | None:
    """يقبل تاريخًا (الصيغة القديمة) أو وقتًا كاملًا، ويعيده بتوقيت UTC."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), time.min, tzinfo=timezone.utc)
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def state_paths(*, backup_dir, license_dir, home: bool = True) -> list[Path]:
    """مواضع ملفات الحالة — ثلاثة مواضع مستقلة ما أمكن."""
    paths = []
    for directory in (backup_dir, license_dir):
        if directory:
            paths.append(Path(directory) / STATE_NAME)
    if home:
        try:
            paths.append(Path.home() / ".erp-v3" / STATE_NAME)
        except (RuntimeError, OSError):  # بلا مجلد مستخدم (حاوية بلا HOME)
            pass
    unique = []
    for path in paths:
        if path not in unique:
            unique.append(path)
    return unique


def read_moment(path: Path) -> datetime | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("last_seen_at", "last_seen"):
        moment = _as_moment(data.get(key))
        if moment is not None:
            return moment
    return None


def write_moment(path: Path, moment: datetime) -> bool:
    """يكتب اللحظة إن كانت أحدث من المحفوظة. يعيد True لو تغيّر الملف."""
    current = read_moment(path)
    if current is not None and moment <= current:
        return False
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        payload = {"last_seen_at": moment.astimezone(timezone.utc).isoformat()}
        Path(path).write_text(json.dumps(payload), encoding="utf-8")
        return True
    except OSError:
        return False
