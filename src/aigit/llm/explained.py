"""Ciò che gli strumenti trovano leggendo la struttura del progetto (funzioni orfane, strutture ripetute) e che solo il modello sa giudicare.

Più problemi in una domanda sola; la risposta resta sul problema (`extra[chiave]["answer"]`) e vale finché il codice che ha letto non cambia.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from ..models import Finding
from ..places import digest, read
from .gateway import LlmBadResponse, LlmGateway, LlmUnavailable
from .redact import redact


@dataclass(frozen=True)
class Topic:
    key: str                                                     # il nome in `extra`, e dell'evento dal vivo
    lens: str
    system: str
    block: Callable[[Path, int, Finding], str]                   # il problema n, con il suo codice
    valid: Callable[[object, list[Finding]], list[dict]]
    put: Callable[[Finding, dict], None]
    lines: Callable[[Finding], int]
    places: Callable[[Finding], list[dict]]                      # il codice da cui dipende la risposta: {file, start, end}
    version: str = "2"
    tokens: int = 1200
    most: int = 6                                                # problemi in una domanda


def answers(obj, group: list[Finding], what: str) -> list[dict]:
    """Le risposte in ordine, una per problema; ValueError se ne manca una."""
    if isinstance(obj, dict):
        obj = next((v for v in obj.values() if isinstance(v, list)), [obj])
    got = {int(x["n"]): x for x in obj if isinstance(x, dict) and str(x.get("n", "")).isdigit()} if isinstance(obj, list) else {}
    for n in range(1, len(group) + 1):
        if n not in got:
            raise ValueError(f"manca la risposta per {what} {n}")
    return [got[n] for n in range(1, len(group) + 1)]


def text_of(repo: Path, places: list[dict]) -> str:
    return digest("\n".join("\n".join((read(repo, p["file"]) or "").split("\n")[p["start"] - 1:p["end"]]) for p in places))


def recall(store, repo: Path, topic: Topic, found: list[Finding]) -> None:
    """La risposta già data, se il codice è ancora quello."""
    for f in found:
        f.extra[topic.key].update(sha=text_of(repo, topic.places(f)), asked=topic.version)
        old = (store.finding_by_fp(f.fingerprint) or {}).get("extra", {}).get(topic.key, {})
        if old.get("answer") and old.get("sha") == f.extra[topic.key]["sha"] and old.get("asked") == topic.version:
            topic.put(f, old["answer"])


def explain(gw: LlmGateway, cfg: dict, repo: Path, topic: Topic, found: list[Finding], review_id: int, on_event=None, live=None, calls: int = 10 ** 6) -> dict:
    """`calls`: quante domande si possono ancora fare. Chiede al modello quelli ancora senza risposta, a gruppi. Torna un riassunto; ciò che non riesce resta senza risposta e lo dice."""
    todo = [f for f in found if not f.extra[topic.key].get("answer")]
    out = {"explained": 0, "asked": 0, "failed": []}
    if not todo:
        return out
    room, groups, size = (int(cfg["llm"].get("packet_lines", 0)) or 250) * 3, [[]], 0
    for f in todo:
        if groups[-1] and (size + topic.lines(f) > room or len(groups[-1]) >= topic.most):
            groups.append([])
            size = 0
        groups[-1].append(f)
        size += topic.lines(f)

    for group in groups[max(0, calls):]:
        out["failed"].append({"symbols": [f.extra.get("symbol", "") for f in group], "why": "finite le chiamate al modello di questa review (llm.max_calls)"})
    groups = groups[:max(0, calls)]

    def ask(group: list[Finding]):
        prompt = redact("\n\n".join(topic.block(repo, n, f) for n, f in enumerate(group, 1)))[0]
        return gw.complete_json("review", topic.system, prompt, lambda o: topic.valid(o, group), lens=topic.lens, version=topic.version,
                                max_tokens=topic.tokens * len(group) + 2000)[0]

    gw.review_id = review_id
    with ThreadPoolExecutor(max(1, int(cfg["llm"].get("workers", 1)))) as pool:
        for group, job in [(g, pool.submit(ask, g)) for g in groups]:
            try:
                said = job.result()
            except (LlmUnavailable, LlmBadResponse, ValueError) as e:
                out["failed"].append({"symbols": [f.extra.get("symbol", "") for f in group], "why": str(e)[:300]})
                if on_event:
                    on_event({"event": topic.key, "findings": [], "not_explained": out["failed"][-1]})
                continue
            out["asked"] += 1
            for f, a in zip(group, said, strict=True):
                topic.put(f, a)
                out["explained"] += 1
            if on_event:
                on_event({"event": topic.key, "findings": [{**live(f), "file": f.file} for f in group]})
    return out
