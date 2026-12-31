"""Worker-only, one-turn text questions via the public ChatGPT plan API.

https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
"""

import http.client
import json
import re
import time

MAX_TEXT = 12000
_MAX_WIRE = 4 * 1024 * 1024
_MAX_LINE = 1024 * 1024


class PlanError(RuntimeError):
    def __init__(self):
        super().__init__("The ChatGPT plan request could not be completed.")


def _events(stream, deadline):
    """Bound the stream and parse SSE records, including multiline data and CRLF."""
    remaining = _MAX_WIRE
    name, data = b"", []
    while time.monotonic() < deadline:
        raw = stream.readline(min(remaining, _MAX_LINE) + 1)
        remaining -= len(raw)
        if not raw or remaining < 0 or len(raw) > _MAX_LINE:
            break
        line = raw.removesuffix(b"\n").removesuffix(b"\r")
        if not line:
            if data:
                event = json.loads(b"\n".join(data).decode("utf-8"))
                if name not in (b"", b"message", event["type"].encode("ascii")):
                    raise PlanError()
                yield event
            name, data = b"", []
            continue
        field, _, value = line.partition(b":")
        if field == b"data":
            data.append(value.removeprefix(b" "))
        elif field == b"event":
            name = value.removeprefix(b" ")
    raise PlanError()  # EOF, timeout, or limit before response.completed


def _answer(stream, deadline):
    # Ignore all intermediate events. Only a completed assistant message is
    # displayable, never a tool request, reasoning item, error or partial draft.
    for event in _events(stream, deadline):
        if event["type"] in ("error", "response.failed", "response.incomplete",
                              "response.cancelled"):
            raise PlanError()
        if event["type"] == "response.completed":
            response = event["response"]
            if response["status"] != "completed" or response.get("error"):
                raise PlanError()
            parts = [
                part["text"] for item in response["output"]
                if item["type"] == "message" and item["role"] == "assistant"
                and item.get("status", "completed") == "completed"
                and item.get("phase") in (None, "final_answer")
                for part in item["content"] if part["type"] == "output_text"
            ]
            clean = "".join(c for c in "\n".join(parts) if c == "\n" or c.isprintable())
            if not clean.strip():
                raise PlanError()
            if len(clean) > MAX_TEXT:
                return clean[:MAX_TEXT - 1] + "…"
            return clean


def _catalog(response):
    data = response.read(_MAX_WIRE + 1)
    if len(data) > _MAX_WIRE:
        raise PlanError()
    models = json.loads(data.decode("utf-8"))["models"]
    if not isinstance(models, list):
        raise PlanError()
    return [m["slug"] for m in models if m.get("visibility") == "list"
            and isinstance(m.get("slug"), str) and 0 < len(m["slug"]) <= 256
            and m["slug"].strip() == m["slug"]]


def _request(session, body=None):
    # Fixed TLS host, paths and methods. No proxy discovery, redirects or retries.
    try:
        token, scopes = session["access_token"], session["scopes"]
        if (not isinstance(scopes, list)
                or not {"resource.invoke", "chatgpt.tokens.use.direct"} <= set(scopes)
                or type(session["expires_at"]) is not int or session["expires_at"] <= time.time()
                or len(token) > 65536 or not re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", token)):
            raise PlanError()
        media = "application/json" if body is None else "text/event-stream"
        headers = {"Authorization": "Bearer " + token, "Accept": media}
        deadline = time.monotonic() + 120
        conn = http.client.HTTPSConnection("api.openai.com", timeout=30)
        try:
            if body is None:
                conn.request("GET", "/v1/models", headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                conn.request("POST", "/v1/responses", json.dumps(body).encode(), headers)
            response = conn.getresponse()
            kind = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if response.status != 200 or kind != media:
                raise PlanError()
            if body is None:
                return _catalog(response)
            return _answer(response, deadline)
        finally:
            conn.close()
    except Exception:
        # Network and parse exceptions can include parts of a token or prompt.
        pass
    raise PlanError()


def count_models(session) -> int:
    """Count visible catalog entries. No inference request is sent."""
    return len(_request(session))


def ask(session, question: str) -> str:
    """Send exactly the typed text, with no tools, attachments or prior context."""
    if type(question) is not str or len(question) > MAX_TEXT or not question.strip():
        raise PlanError()
    choices = _request(session)
    if not choices:
        raise PlanError()
    return _request(session, {
        "model": choices[0], "store": False, "stream": True,
        "input": [{"role": "user", "content": question}],
    })
