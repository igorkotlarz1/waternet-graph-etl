"""Ollama HTTP client: text generation with a local LLM, built on the standard library."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from typing import Protocol

from etl.config import Settings, get_settings

# Longest part of a response body that an error message quotes.
BODY_EXCERPT_CHARS = 200


class LLMError(RuntimeError):
    """A failed LLM request: no connection, an HTTP error or an unusable response."""


class TextModel(Protocol):
    """Turns a prompt into text; satisfied by `OllamaClient` and by fake models in tests."""

    def generate(self, prompt: str, *, system: str | None = None) -> str:
        """Return the text generated for `prompt`, optionally guided by a `system` message."""


@dataclass(frozen=True)
class OllamaClient:
    """Client of the Ollama `POST /api/generate` endpoint.

    Attributes:
        base_url: Scheme, host and port of the server, e.g. `http://localhost:11434`.
        model: Ollama model tag, e.g. `qwen2.5-coder:7b`.
        timeout_s: Socket timeout for connecting and for each read, in seconds.
        temperature: Sampling temperature sent to the model in `options`.
        seed: Sampling seed sent in `options`; `None` lets Ollama choose.
    """

    base_url: str
    model: str
    timeout_s: float = 120.0
    temperature: float = 0.0
    seed: int | None = 42

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, *, model: str | None = None
    ) -> OllamaClient:
        """Build a client from `settings` (default: global settings); `model` overrides."""
        settings = settings if settings is not None else get_settings()
        return cls(base_url=settings.ollama_url, model=model or settings.ollama_model)

    def generate(self, prompt: str, *, system: str | None = None) -> str:
        """Send `prompt` to the model and return the generated text, stripped.

        Args:
            prompt: Text sent to the model.
            system: System message; left out of the request when `None`.

        Returns:
            The `response` field of the Ollama reply, without surrounding whitespace.

        Raises:
            LLMError: The server could not be reached, answered with a status outside
                2xx, or returned JSON without a string field `response`.
        """
        url = f"{self.base_url.rstrip('/')}/api/generate"
        options: dict[str, float | int] = {"temperature": self.temperature}
        if self.seed is not None:
            options["seed"] = self.seed
        payload: dict[str, object] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": options,
        }
        if system is not None:
            payload["system"] = system
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            # urllib raises for every non-2xx status instead of returning the response.
            body = b""
            with suppress(OSError, http.client.HTTPException):  # the status is enough
                body = exc.read()
            raise LLMError(_http_error(url, exc.code, body)) from exc
        except (OSError, http.client.HTTPException) as exc:
            # Covers URLError, timeouts, dropped connections and malformed HTTP replies.
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            raise LLMError(f"LLM request to {url} failed: {_text(reason)}") from exc

        try:
            data = json.loads(body)
        except ValueError as exc:  # invalid JSON or a body that is not UTF-8
            raise LLMError(
                f"LLM response from {url} is not valid JSON: {_text(exc)} (body: {_excerpt(body)})"
            ) from exc
        text = data.get("response") if isinstance(data, dict) else None
        if not isinstance(text, str):
            raise LLMError(
                f"LLM response from {url} has no string field 'response' (body: {_excerpt(body)})"
            )
        return text.strip()


def _http_error(url: str, status: int, body: bytes) -> str:
    """Error message for a response with a status outside 2xx."""
    return f"LLM request to {url} failed with HTTP {status} (body: {_excerpt(body)})"


def _text(value: object) -> str:
    """Readable one-line description of `value`; never empty."""
    return " ".join(str(value).split()) or type(value).__name__


def _excerpt(body: bytes, limit: int = BODY_EXCERPT_CHARS) -> str:
    """First `limit` characters of a response body, with whitespace collapsed."""
    text = " ".join(body.decode("utf-8", errors="replace").split())
    return text if len(text) <= limit else f"{text[:limit]}..."
