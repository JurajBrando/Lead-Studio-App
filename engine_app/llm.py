"""Direct LLM access for the chat operator.

Reads the key file the person keeps on the Desktop (or AFFILIATE_KEYS_FILE),
then talks to an OpenAI-compatible endpoint. Nvidia is tried first because it
is the fastest working provider; Mistral and Runcrate follow. A provider that
failed with auth or credits is skipped for a few minutes, so every chat does
not pay the same timeout again.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from . import settings_store

KEYS_FILE = os.environ.get("AFFILIATE_KEYS_FILE") or r"C:\Users\admin\Desktop\Nová položka Textový dokument (6).txt"

PROVIDERS = (
    {
        "id": "nvidia",
        "name": "Nvidia",
        "base": "https://integrate.api.nvidia.com/v1",
        "models": ("nvidia/nemotron-3.5-bolt-e4b", "poolside/laguna-xs-2.1"),
        "env": "NVIDIA_API_KEY",
        "rx": re.compile(r"nvapi-[A-Za-z0-9_\-]+"),
    },
    {
        "id": "mistral",
        "name": "Mistral",
        "base": "https://api.mistral.ai/v1",
        "models": ("mistral-small-latest",),
        "env": "MISTRAL_API_KEY",
        "rx": re.compile(r"mstrl_[A-Za-z0-9_\-]+"),
    },
    {
        "id": "runcrate",
        "name": "Runcrate",
        "base": "https://api.runcrate.ai/v1",
        "models": ("mistralai/Mistral-Small-3.2-24B-Instruct-2506",),
        "env": "RUNCRATE_API_KEY",
        "rx": re.compile(r"rc_live_[A-Za-z0-9_\-]+"),
    },
)

_LOCK = threading.Lock()
_FAILED = {}
COOLDOWN = 300


class LLMError(Exception):
    pass


def _text():
    try:
        with open(KEYS_FILE, encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def _key(provider):
    value = os.environ.get(provider["env"], "").strip()
    if value:
        return value
    match = provider["rx"].search(_text())
    return match.group(0) if match else ""


def providers():
    out = []
    hidden = settings_store.hidden_llm()
    for provider in PROVIDERS:
        if provider["id"] in hidden:
            continue
        key = _key(provider)
        if key:
            out.append(dict(provider, key=key))
    for provider in settings_store.custom_llm():
        if provider["id"] in hidden or not provider["key"] or not provider["models"]:
            continue
        out.append({"id": provider["id"], "name": provider["name"],
                    "base": provider["base"], "models": tuple(provider["models"]),
                    "key": provider["key"], "custom": True})
    return out


def catalog():
    """Every provider, with a hint whether a key is stored, for Settings."""
    hidden = settings_store.hidden_llm()
    out = []
    for provider in PROVIDERS:
        out.append({"id": provider["id"], "name": provider["name"],
                    "base": provider["base"], "models": list(provider["models"]),
                    "has_key": bool(_key(provider)), "hidden": provider["id"] in hidden,
                    "custom": False})
    for provider in settings_store.custom_llm():
        out.append({"id": provider["id"], "name": provider["name"],
                    "base": provider["base"], "models": provider["models"],
                    "has_key": bool(provider["key"]), "hidden": provider["id"] in hidden,
                    "custom": True})
    return out


def test(provider_id):
    """Send one tiny prompt so Settings can prove the key works."""
    found = [p for p in providers() if p["id"] == str(provider_id)]
    if not found:
        return {"ok": False, "error": "No API key for that provider."}
    provider = found[0]
    try:
        text = _post(provider, provider["models"][0],
                     [{"role": "user", "content": "Reply with the single word: ready"}],
                     20, 0.0, 40)
    except LLMError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "provider": provider["name"], "model": provider["models"][0],
            "reply": text[:200]}


def status():
    found = providers()
    if not found:
        return {"ok": False, "configured": False,
                "error": "No API key found. Expected %s or set AFFILIATE_KEYS_FILE." % KEYS_FILE}
    first = found[0]
    return {"ok": True, "configured": True, "provider": first["name"],
            "model": first["models"][0], "providers": [p["name"] for p in found],
            "keys_file": KEYS_FILE}


def _cooling(provider_id):
    with _LOCK:
        failed = _FAILED.get(provider_id, 0)
    return failed and time.time() - failed < COOLDOWN


def _fail(provider_id):
    with _LOCK:
        _FAILED[provider_id] = time.time()


def _post(provider, model, messages, max_tokens, temperature, timeout):
    payload = {
        "model": model,
        "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    req = urllib.request.Request(
        provider["base"] + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + provider["key"],
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = json.loads(res.read().decode("utf-8", "ignore") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read(300).decode("utf-8", "ignore")
        raise LLMError("%s %s: %s" % (provider["name"], exc.code, detail[:220]))
    except Exception as exc:  # noqa: BLE001
        raise LLMError("%s: %s" % (provider["name"], str(exc)[:220]))
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise LLMError("%s answered without a chat message." % provider["name"])
    text = (message.get("content") or "").strip()
    if not text and message.get("reasoning_content"):
        text = str(message["reasoning_content"]).strip()
    if not text:
        raise LLMError("%s answered without text." % provider["name"])
    return text


def chat(messages, max_tokens=900, temperature=0.2, timeout=75):
    found = providers()
    if not found:
        raise LLMError(status()["error"])
    found.sort(key=lambda p: _FAILED.get(p["id"], 0))
    errors = []
    for provider in found:
        if _cooling(provider["id"]):
            errors.append("%s is cooling down after a failure" % provider["name"])
            continue
        for model in provider["models"]:
            try:
                return _post(provider, model, messages, max_tokens, temperature, timeout)
            except LLMError as exc:
                errors.append(str(exc))
                if re.search(r"\b(401|402|403)\b", str(exc)):
                    break
        _fail(provider["id"])
    raise LLMError("No provider answered. " + " | ".join(errors[-4:]))
