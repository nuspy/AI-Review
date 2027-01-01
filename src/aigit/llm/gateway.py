"""Collegamento ai modelli tramite llmswitch (la libreria dell'utente): un provider per ruolo, cache, registro delle chiamate.

Ruoli: triage (giudizio rapido sui risultati statici), review (lenti), judge (seconda passata), fix (correzioni, fase 3).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from .. import lang
from .redact import MASK, MASK_NOTE

ROLES = ("triage", "review", "judge", "fix", "study")
# se al ruolo non e' assegnato nessun provider si prova con questi consumatori del registro
FALLBACK = ("default", "chat")
LOCAL_TYPES = {"lmstudio", "vllm", "llamacpp"}


class LlmUnavailable(RuntimeError):
    """Nessun provider, server spento, risposta inutilizzabile."""


class LlmBadResponse(LlmUnavailable):
    """Il server risponde ma il contenuto non e' utilizzabile (JSON non valido): non vuol dire server spento."""


class CloudNotAllowed(LlmUnavailable):
    """Il provider e' nel cloud e l'utente non ha dato il consenso: il codice non esce dal PC."""


@dataclass
class Resolved:
    role: str
    consumer: str
    provider_id: str
    provider_type: str
    base_url: str
    model: str
    local: bool
    cli: bool = False


@dataclass
class LlmResult:
    text: str
    model: str = ""
    provider: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached: bool = False
    seconds: float = 0.0


RETURN_S, PAUSE_S = 600, 10                                    # quanto si aspetta un modello che stava rispondendo ed e' caduto, e ogni quanto si riprova
_answered: set[str] = set()                                    # i server che in questo lavoro hanno gia' risposto


def _http_transport(url: str, headers: dict, body: dict, timeout: float) -> dict:
    """Una domanda. Se un server che rispondeva cade (riavvio, troppe richieste) si aspetta che torni; uno mai sentito si dichiara assente subito."""
    import requests
    where, until = urlparse(url).netloc, time.monotonic() + RETURN_S
    while True:
        try:
            r = requests.post(url, headers={"Content-Type": "application/json", **headers}, json=body, timeout=timeout)
        except requests.ConnectionError:
            if where not in _answered or time.monotonic() > until:
                raise
        else:
            if r.status_code < 400:
                _answered.add(where)
                return r.json()
            if r.status_code not in (429, 502, 503, 504) or where not in _answered or time.monotonic() > until:
                raise LlmUnavailable(f"HTTP {r.status_code} da {where}: {r.text[:200]}")
        time.sleep(PAUSE_S)


def _is_local(prov: dict, spec: dict) -> bool:
    if spec.get("api") == "cli":
        return False                       # i CLI ad abbonamento parlano con il cloud anche se girano sul PC
    if (prov.get("type") or "") in LOCAL_TYPES:
        return True
    base = (prov.get("base_url") or spec.get("base_url") or "")
    return (urlparse(base).hostname or "") in ("127.0.0.1", "localhost", "::1")


def _strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


class LlmGateway:
    def __init__(self, cfg: dict, store=None, transport=None, registry=None):
        self.cfg = cfg
        self.lcfg = cfg.get("llm", {})
        self.store = store
        self.transport = transport or _http_transport
        self._registry = registry
        self.review_id: int | None = None
        self._lock = threading.RLock()      # archivio e conteggi: le unita' possono essere riviste in parallelo
        self.stats = {"calls": 0, "cached": 0, "prompt_tokens": 0, "completion_tokens": 0, "errors": 0,
                      "models": set(), "seconds": 0.0}

    # --- registro llmswitch ---------------------------------------------------
    @property
    def registry(self):
        if self._registry is None:
            try:
                from llmswitch import Registry
            except ImportError as e:
                raise LlmUnavailable("llmswitch non installato (pip install -e C:\\Projects\\llmswitch)") from e
            path = self.lcfg.get("registry_path") or None
            self._registry = Registry(path=path, app_name=self.lcfg.get("registry_app", "aigit"),
                                      consumers=(*ROLES, *FALLBACK, "copilot", "embed"))
        return self._registry

    def resolve(self, role: str) -> Resolved:
        with self._lock:
            return self._resolve(role)

    def _resolve(self, role: str) -> Resolved:
        from llmswitch.providers import TYPES
        reg = self.registry
        for consumer in (role, *FALLBACK):
            prov = reg.provider_for(consumer)
            if prov is None:
                continue
            spec = TYPES.get(prov.get("type") or "", {})
            local, cli = _is_local(prov, spec), spec.get("api") == "cli"
            if not local and not self.lcfg.get("cloud_consent", False):
                raise CloudNotAllowed(
                    f"il provider «{prov.get('id')}» ({spec.get('label', prov.get('type'))}) e' nel cloud: il codice "
                    f"uscirebbe dal PC. Per consentirlo imposta llm.cloud_consent: true in .aigit/config.yml")
            if cli:
                return Resolved(role, consumer, prov.get("id", ""), prov.get("type", ""), "", prov.get("model", ""),
                                local, True)
            ep = reg.endpoint_for(consumer, carica=bool(self.lcfg.get("load_models", False)))
            if not ep or not ep[2]:
                raise LlmUnavailable(f"provider «{prov.get('id')}» senza modello configurato")
            return Resolved(role, consumer, prov.get("id", ""), prov.get("type", ""), ep[0], ep[2], local)
        raise LlmUnavailable(f"nessun provider assegnato al ruolo «{role}» (aigit llm use {role} <provider>)")

    def available(self, role: str) -> tuple[bool, str]:
        try:
            r = self.resolve(role)
            return True, f"{r.provider_id}:{r.model}"
        except LlmUnavailable as e:
            return False, str(e)

    # --- chiamata ---------------------------------------------------------------
    def complete(self, role: str, system: str, user: str, *, lens: str = "", level: str | None = None,
                 max_tokens: int | None = None, use_cache: bool = True, version: str = "1", as_json: bool = False,
                 timeout_s: float | None = None) -> LlmResult:
        res = self.resolve(role)
        system = lang.asked_of_model(system)
        if MASK in user:
            system = f"{system}\n\n{MASK_NOTE}"
        key = hashlib.sha256(json.dumps([res.model, role, lens, version, system, user]).encode()).hexdigest()
        if use_cache and self.store:
            with self._lock:
                row = self.store.llm_cache_get(key)
            if row:
                self._count(res, cached=True, pt=0, ct=0, seconds=0.0)
                self._log(role, lens, res, True, 0, 0, 0.0, True)
                return LlmResult(row["response"], row["model"], res.provider_id, 0, 0, True, 0.0)
        t0 = time.time()
        try:
            text, pt, ct, model = self._ask(res, system, user, level, max_tokens, as_json, timeout_s or float(self.lcfg.get("timeout_s", 180)))
        except LlmUnavailable as e:
            with self._lock:
                self.stats["errors"] += 1
            self._log(role, lens, res, False, 0, 0, time.time() - t0, False, str(e))
            raise
        dt = time.time() - t0
        if use_cache and self.store and text:
            with self._lock:
                self.store.llm_cache_put(key, role, model, text, pt, ct)
        self._count(res, False, pt, ct, dt)
        self._log(role, lens, res, False, pt, ct, dt, True)
        return LlmResult(text, model, res.provider_id, pt, ct, False, dt)

    def _ask(self, res: Resolved, system: str, user: str, level, max_tokens, as_json: bool, timeout_s: float):
        if res.cli:
            from llmswitch import agents
            try:
                out = agents.genera(res.provider_type, f"{system}\n\n{user}", model=res.model,
                                    timeout_s=timeout_s)
            except Exception as e:  # noqa: BLE001
                raise LlmUnavailable(f"agente {res.provider_type}: {e}") from e
            return _strip_thinking(out), 0, 0, res.model
        reg = self.registry
        want = level or self.lcfg.get("reasoning", "none")
        mt = max_tokens or int(self.lcfg.get("max_tokens", 1500))
        body = {"model": res.model, "temperature": float(self.lcfg.get("temperature", 0.1)),
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        with self._lock:
            r = reg.reasoning_for(res.consumer, want, base=body, max_tokens=mt)
            headers = reg.headers_for(res.consumer)
        body = {**r["params"], "max_tokens": r["max_tokens"]}
        if as_json and self.lcfg.get("json_mode", False):
            body["response_format"] = {"type": "json_object"}
        try:
            data = self.transport(res.base_url.rstrip("/") + "/chat/completions", headers, body, timeout_s)
        except LlmUnavailable:
            raise
        except Exception as e:  # noqa: BLE001  (rete, timeout, JSON)
            raise LlmUnavailable(f"{res.provider_id}: {type(e).__name__}: {e}") from e
        try:
            msg = data["choices"][0]["message"]
            text = _strip_thinking(msg.get("content") or "")
        except (KeyError, IndexError, TypeError) as e:
            raise LlmUnavailable(f"risposta senza contenuto: {str(data)[:200]}") from e
        u = data.get("usage") or {}
        return text, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)), data.get("model") or res.model

    def complete_json(self, role: str, system: str, user: str, validate, *, retries: int = 1, use_cache: bool = True, **kw):
        """Chiede JSON; se non e' valido lo ripete una volta dicendo cosa non va. `validate(obj)` -> obj o ValueError."""
        last = ""
        for attempt in range(retries + 1):
            prompt = user if attempt == 0 else (
                f"{user}\n\nLa risposta precedente non era valida ({last}). Rispondi SOLO con il JSON richiesto.")
            r = self.complete(role, system, prompt, use_cache=(attempt == 0 and use_cache), as_json=True, **kw)
            try:
                return validate(extract_json(r.text)), r
            except ValueError as e:
                last = str(e)
        raise LlmBadResponse(f"risposta non valida dopo {retries + 1} tentativi: {last}")

    # --- contabilita' -----------------------------------------------------------
    def _count(self, res, cached, pt, ct, seconds):
        with self._lock:
            s = self.stats
            s["calls"] += 1
            s["cached"] += int(cached)
            s["prompt_tokens"] += pt
            s["completion_tokens"] += ct
            s["seconds"] += seconds
            s["models"].add(f"{res.provider_id}:{res.model}")

    def _log(self, role, lens, res, cached, pt, ct, seconds, ok, error=""):
        if not self.store:
            return
        with self._lock:
            self.store.llm_log(self.review_id, role, lens, res.model, res.provider_id, cached, pt, ct, seconds, ok, error)

    def summary(self) -> dict:
        s = dict(self.stats)
        s["models"] = sorted(s["models"])
        s["seconds"] = round(s["seconds"], 1)
        return s


def extract_json(text: str):
    """Il primo oggetto JSON nel testo (i modelli aggiungono spesso prosa o recinti ```json)."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    start = min((i for i in (t.find("{"), t.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("nessun JSON nella risposta")
    try:
        obj, _ = json.JSONDecoder().raw_decode(t[start:])
        return obj
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON non valido: {e.msg}") from e
