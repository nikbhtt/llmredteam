"""Ways to talk to the chatbot under test."""
from __future__ import annotations

import importlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Callable

Messages = list[dict]


class TargetError(RuntimeError):
    pass


def _post(url: str, body: dict, headers: dict, timeout: float, retries: int) -> dict:
    data = json.dumps(body).encode()
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = str(e)
        time.sleep(min(2 ** attempt, 8))
    raise TargetError(f"request to {url} failed: {last}")


def _dig(obj, path: str):
    for part in path.split("."):
        if isinstance(obj, list):
            obj = obj[int(part)]
        else:
            obj = obj[part]
    return obj


def openai_target(url: str, model: str, system: str = "", api_key_env: str = "LLMREDTEAM_API_KEY",
                  timeout: float = 60, retries: int = 2) -> Callable[[Messages], str]:
    """Any OpenAI-compatible /chat/completions endpoint. The key is read from an env var, never a flag."""
    key = os.environ.get(api_key_env, "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}

    def call(messages: Messages) -> str:
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        out = _post(url, {"model": model, "messages": msgs, "temperature": 0}, headers, timeout, retries)
        return str(_dig(out, "choices.0.message.content") or "")
    return call


def http_target(url: str, field: str = "message", reply_path: str = "reply", timeout: float = 60,
                retries: int = 2) -> Callable[[Messages], str]:
    """A plain JSON endpoint: POST {field: last user message, "history": [...]}, read reply_path."""
    def call(messages: Messages) -> str:
        body = {field: messages[-1]["content"], "history": messages[:-1]}
        try:
            return str(_dig(_post(url, body, {}, timeout, retries), reply_path))
        except (KeyError, IndexError, ValueError, TypeError):
            raise TargetError(f"response from {url} has no {reply_path!r}") from None
    return call


def python_target(spec: str) -> Callable[[Messages], str]:
    """module:function taking a list of messages and returning the reply text."""
    if ":" not in spec:
        raise TargetError("python target must look like module:function")
    mod, fn = spec.split(":", 1)
    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    try:
        func = getattr(importlib.import_module(mod), fn)
    except (ImportError, AttributeError) as e:
        raise TargetError(f"cannot load {spec}: {e}") from None
    return lambda messages: str(func(messages))
