"""تطبيع XML (Canonical XML 1.1) — أساس البصمة والتوقيع عند ZATCA.

ZATCA تحسب البصمة على المستند بعد تطبيع C14N 1.1: نفس المستند بترتيب
سمات مختلف أو مسافات مختلفة يجب أن يعطي نفس البصمة بالحرف. التطبيع هنا
مكتوب على DOM (minidom) لأنه يحفظ البادئات كما في المصدر، بخلاف
ElementTree الذي يضيّعها.

المدى المدعوم: ما تستخدمه مستندات UBL فعليًا — عناصر، سمات (بما فيها
سمات مساحة الأسماء)، نص، وإعلانات xmlns في موضعها. تُهمَل التعليقات
وتعليمات المعالجة كما في المواصفة، وتُهمل عُقد النص الأبيض وحدها لأن
ZATCA تحذف المسافات البينية قبل التطبيع.
"""

from __future__ import annotations

from xml.dom import Node, minidom


class CanonicalizationError(Exception):
    """مستند غير صالح للتطبيع."""


def _escape_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\r", "&#xD;")


def _escape_attr(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace('"', "&quot;")
        .replace("\t", "&#x9;")
        .replace("\n", "&#xA;")
        .replace("\r", "&#xD;")
    )


def _split_name(node) -> tuple[str, str]:
    """(prefix, localName) من عقدة DOM."""
    name = node.nodeName
    if ":" in name:
        prefix, local = name.split(":", 1)
        return prefix, local
    return "", name


def _own_namespaces(element) -> dict[str, str]:
    out: dict[str, str] = {}
    if element.attributes is None:
        return out
    for index in range(element.attributes.length):
        attr = element.attributes.item(index)
        if attr.nodeName == "xmlns":
            out[""] = attr.nodeValue
        elif attr.nodeName.startswith("xmlns:"):
            out[attr.nodeName.split(":", 1)[1]] = attr.nodeValue
    return out


def _render(element, scope: dict[str, str], out: list[str]) -> None:
    prefix, local = _split_name(element)
    namespaces = {**scope, **_own_namespaces(element)}
    qname = f"{prefix}:{local}" if prefix else local

    attrs: list[tuple[str, str]] = []
    if element.attributes is not None:
        for index in range(element.attributes.length):
            attr = element.attributes.item(index)
            if attr.nodeName == "xmlns" or attr.nodeName.startswith("xmlns:"):
                continue
            attrs.append((attr.nodeName, attr.value))
    # ترتيب C14N: أبجديًا بالبادئة ثم الاسم المحلي (والسمات بلا بادئة أولًا).
    attrs.sort(key=lambda item: item[0])

    declarations = sorted(_own_namespaces(element).items(), key=lambda item: item[0])
    rendered_decls = "".join(
        f' xmlns:{name}="{_escape_attr(uri)}"' if name else f' xmlns="{_escape_attr(uri)}"'
        for name, uri in declarations
    )
    rendered_attrs = "".join(f' {name}="{_escape_attr(value)}"' for name, value in attrs)

    out.append(f"<{qname}{rendered_decls}{rendered_attrs}>")
    for child in element.childNodes:
        if child.nodeType == Node.ELEMENT_NODE:
            _render(child, namespaces, out)
        elif child.nodeType == Node.TEXT_NODE or child.nodeType == Node.CDATA_SECTION_NODE:
            # ZATCA تحذف المسافات البينية قبل التطبيع؛ النص الأبيض وحده يُهمل.
            if not child.data.strip():
                continue
            out.append(_escape_text(child.data))
        # التعليقات وتعليمات المعالجة تُهمل — كما تنص المواصفة.
    out.append(f"</{qname}>")


def c14n11(xml: str) -> str:
    """المستند بصيغة C14N 1.1 (بلا تعريف XML وبلا مسافات زائدة)."""
    if not xml or not xml.strip():
        raise CanonicalizationError("مستند فارغ لا يُطبَّع.")
    try:
        document = minidom.parseString(xml.encode("utf-8"))
    except Exception as exc:  # noqa: BLE001 — أي فشل تحليل يعني مستندًا غير صالح
        raise CanonicalizationError(f"مستند XML غير صالح: {exc}") from exc
    out: list[str] = []
    _render(document.documentElement, {}, out)
    return "".join(out)
