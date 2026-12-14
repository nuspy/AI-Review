"""Atlassian Document Format (Jira Cloud, API v3): da e verso testo semplice."""
from __future__ import annotations


def to_text(node) -> str:
    """Testo leggibile da un documento ADF (o da una stringa, che torna com'e'). Mai solleva: un nodo ignoto si salta."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    out: list[str] = []
    _walk(node, out, 0)
    text = "".join(out)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()


def _walk(n, out: list[str], depth: int) -> None:
    if not isinstance(n, dict):
        return
    t = n.get("type")
    kids = n.get("content") or []
    attrs = n.get("attrs") or {}
    if t == "text":
        out.append(n.get("text", ""))
    elif t == "hardBreak":
        out.append("\n")
    elif t == "mention":
        out.append(attrs.get("text") or "@" + str(attrs.get("id", "")))
    elif t in ("inlineCard", "blockCard", "embedCard"):
        out.append(str(attrs.get("url", "")))
    elif t == "emoji":
        out.append(attrs.get("text") or attrs.get("shortName", ""))
    elif t == "rule":
        out.append("\n---\n")
    elif t == "heading":
        out.append("\n" + "#" * int(attrs.get("level", 1)) + " ")
        _kids(kids, out, depth)
        out.append("\n")
    elif t in ("bulletList", "orderedList"):
        for i, item in enumerate(kids, 1):
            out.append("\n" + "  " * depth + (f"{i}. " if t == "orderedList" else "- "))
            _item(item, out, depth + 1)
        out.append("\n")
    elif t == "codeBlock":
        out.append("\n```\n")
        _kids(kids, out, depth)
        out.append("\n```\n")
    elif t == "table":
        for row in kids:
            cells = []
            for cell in row.get("content") or []:
                buf: list[str] = []
                _kids(cell.get("content") or [], buf, depth)
                cells.append(" ".join("".join(buf).split()))
            out.append("\n| " + " | ".join(cells) + " |")
        out.append("\n")
    elif t in ("paragraph", "blockquote", "panel", "expand", "nestedExpand", "mediaSingle", "mediaGroup", "doc"):
        _kids(kids, out, depth)
        if t != "doc":
            out.append("\n\n")
    else:
        _kids(kids, out, depth)


def _kids(kids, out, depth):
    for k in kids:
        _walk(k, out, depth)


def _item(item, out, depth):
    for k in (item or {}).get("content") or []:
        if k.get("type") in ("bulletList", "orderedList"):
            _walk(k, out, depth)
        else:
            buf: list[str] = []
            _walk(k, buf, depth)
            out.append("".join(buf).strip())


def from_text(text: str) -> dict:
    """Documento ADF da testo semplice: un paragrafo per blocco separato da riga vuota, a capo come hardBreak."""
    paragraphs = []
    for block in (text or "").replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        content: list[dict] = []
        for i, line in enumerate(block.split("\n")):
            if i:
                content.append({"type": "hardBreak"})
            if line:
                content.append({"type": "text", "text": line})
        paragraphs.append({"type": "paragraph", "content": content})
    return {"type": "doc", "version": 1, "content": paragraphs or [{"type": "paragraph", "content": []}]}
