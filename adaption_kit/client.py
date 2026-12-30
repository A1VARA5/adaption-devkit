"""client.py - the connection to Adaption: the key, the client, the training price, readable errors."""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional


class KitError(Exception):
    """A problem to show the person as one line. ``code`` is the exit code."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


class SdkNotInstalled(KitError, RuntimeError):
    """The optional ``adaption`` SDK is not importable."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=2)


def api_key() -> Optional[str]:
    """ADAPTION_API_KEY from the environment, else from ./.env. No other line of that file is used."""
    key = os.environ.get("ADAPTION_API_KEY", "").strip()
    env = Path(".env")
    if not key and env.is_file():
        found = re.findall(r"^[ \t]*(?:export[ \t]+)?ADAPTION_API_KEY[ \t]*=[ \t]*(.*?)[ \t]*$",
                           env.read_text(encoding="utf-8-sig", errors="replace"), re.M)
        key = re.split(r"[ \t]+#", found[-1])[0].strip("\"'") if found else ""
        key = "" if key.startswith("#") else key
    return key or None


def make_client() -> Any:
    try:
        from adaption import Adaption  # type: ignore
    except ImportError as exc:
        raise SdkNotInstalled(
            "The 'adaption' SDK is not installed. Install it with 'pip install adaption'."
        ) from exc
    key = api_key()
    if not key:
        raise KitError("No API key. Set ADAPTION_API_KEY, or put ADAPTION_API_KEY=... in a .env file here "
                       "(keep .env out of git).", code=2)
    if not re.fullmatch(r"[!-~]+", key):
        raise KitError("ADAPTION_API_KEY has a space, line break or strange character in it. Copy the key again.", code=2)
    kwargs: Dict[str, Any] = {"api_key": key}
    if os.environ.get("ADAPTION_BASE_URL"):
        kwargs["base_url"] = os.environ["ADAPTION_BASE_URL"]
    return Adaption(**kwargs)


def send_once(client: Any) -> Any:
    """The same client with the SDK's hidden retries off. By default it sends a timed out launch 3 times."""
    return client.with_options(max_retries=0) if hasattr(client, "with_options") else client


def is_sdk_error(exc: BaseException) -> bool:
    return any(c.__module__.split(".")[0] == "adaption" for c in type(exc).__mro__)


def clean(text: Any) -> str:
    """Text from outside, safe to show: one line, no key, no links (they can be signed)."""
    text = re.sub(r"https?://\S+", "<link>", str(text))
    key = api_key()
    if key:
        text = text.replace(key, "<key>")
    return " ".join(text.split())[:400]


def explain(exc: BaseException) -> str:
    """One line for a person. No key, no signed link."""
    status = getattr(exc, "status_code", None)
    if status == 401:
        return "Adaption did not accept the API key (401). Check ADAPTION_API_KEY."
    if status == 403:
        return "This API key is not allowed to do that (403)."
    if status == 429:
        return "Too many requests or tokens in the last minute (429). Wait a minute and try again."
    body = getattr(exc, "body", None)
    text = body.get("message") if isinstance(body, dict) else None
    if isinstance(text, list):
        text = "; ".join(str(t) for t in text)
    return (clean(text or exc) or type(exc).__name__) + (f" ({status})" if status else "")


def credits(value: Any) -> Optional[float]:
    """A usable price, or None. True, NaN, text and negative numbers are not prices."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def training_quote(client: Any, request: Dict[str, Any]) -> Dict[str, Any]:
    """Ask what a training run costs. Starts nothing.

    The Python SDK has no price option for training. Adaption's own MCP tool does, so this calls that.
    """
    import httpx  # comes with the adaption SDK

    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "create_autoscientist_run", "arguments": {**request, "estimate": True}}}
    try:
        reply = httpx.post(str(client.base_url).rstrip("/") + "/api/v1/mcp", json=call, timeout=60,
                           headers={"Authorization": f"Bearer {client.api_key}",
                                    "Accept": "application/json, text/event-stream"})
    except httpx.HTTPError as exc:
        raise KitError(f"Could not reach Adaption for the training price ({type(exc).__name__}). "
                       "Nothing was started.") from exc
    if reply.status_code == 401:
        raise KitError("Adaption did not accept the API key (401). Check ADAPTION_API_KEY.")
    if reply.status_code != 200:
        raise KitError(f"Could not get a training price (HTTP {reply.status_code}). Nothing was started.")
    lines = [x[5:] for x in reply.text.splitlines() if x.startswith("data:")]
    try:
        message = json.loads(lines[-1] if lines else reply.text)
        if "error" in message:
            raise KitError("Adaption refused the price request: " + clean(message["error"].get("message")))
        result = message["result"]
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise KitError("Adaption refused this training request: " + clean(text))
        quote = json.loads(text)
        if not isinstance(quote, dict):
            raise ValueError("not an object")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise KitError("Could not read Adaption's training price. Nothing was started.") from exc
    return quote
