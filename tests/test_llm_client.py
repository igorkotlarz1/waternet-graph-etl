"""Tests of `etl.llm.client` with `urllib.request.urlopen` replaced by a fake: no network."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from etl.config import Settings
from etl.llm.client import LLMError, OllamaClient, TextModel

BASE_URL = "http://localhost:11434"
GENERATE_URL = f"{BASE_URL}/api/generate"


class FakeResponse:
    """What the client needs from `urlopen()`: a context manager whose `read()` gives the body."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


class FakeOllama:
    """Stand-in for `urllib.request.urlopen`: records every Request, replies or raises as told."""

    def __init__(self) -> None:
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float | None] = []
        self._outcome: bytes | Exception = b"{}"

    def reply(self, body: bytes | str) -> None:
        """Make the next call return `body` (a string is encoded as UTF-8)."""
        self._outcome = body.encode("utf-8") if isinstance(body, str) else body

    def fail(self, error: Exception) -> None:
        """Make the next call raise `error`."""
        self._outcome = error

    def __call__(
        self, request: urllib.request.Request, timeout: float | None = None
    ) -> FakeResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return FakeResponse(self._outcome)

    @property
    def only_request(self) -> urllib.request.Request:
        """The Request sent by a test that made exactly one call."""
        assert len(self.requests) == 1, f"expected one request, got {len(self.requests)}"
        return self.requests[0]


@pytest.fixture
def ollama(monkeypatch) -> FakeOllama:
    """Route the only way out of `etl.llm.client`, `urllib.request.urlopen`, to a fake."""
    fake = FakeOllama()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def test_generate_sends_payload_to_generate_endpoint(ollama):
    ollama.reply('{"response": "ok"}')
    client = OllamaClient(base_url=f"{BASE_URL}/", model="llama3", temperature=0.3, seed=7)

    client.generate("hello", system="be brief")

    request = ollama.only_request
    assert request.full_url == GENERATE_URL  # the trailing slash of base_url is gone
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert ollama.timeouts == [120.0]
    assert json.loads(request.data) == {
        "model": "llama3",
        "prompt": "hello",
        "stream": False,
        "options": {"temperature": 0.3, "seed": 7},
        "system": "be brief",
    }


def test_generate_omits_system_and_seed_when_not_set(ollama):
    ollama.reply('{"response": "ok"}')
    client = OllamaClient(base_url=BASE_URL, model="llama3", seed=None)

    client.generate("hello")

    body = json.loads(ollama.only_request.data)
    assert body == {
        "model": "llama3",
        "prompt": "hello",
        "stream": False,
        "options": {"temperature": 0.0},
    }


def test_generate_returns_stripped_response(ollama):
    ollama.reply(json.dumps({"response": "\n  MATCH (n:Junction)\n  RETURN n\n"}))
    client = OllamaClient(base_url=BASE_URL, model="llama3")

    assert client.generate("junctions?") == "MATCH (n:Junction)\n  RETURN n"


def test_generate_http_error_is_llm_error(ollama):
    body = io.BytesIO(b'{"error": "model not found"}')
    ollama.fail(urllib.error.HTTPError(GENERATE_URL, 500, "Internal Server Error", None, body))
    client = OllamaClient(base_url=BASE_URL, model="llama3")

    with pytest.raises(LLMError) as info:
        client.generate("hello")

    message = str(info.value)
    assert "500" in message
    assert GENERATE_URL in message
    assert "model not found" in message  # the body of the failed reply is quoted


def test_generate_connection_error_is_llm_error(ollama):
    ollama.fail(urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")))
    client = OllamaClient(base_url=BASE_URL, model="llama3")

    with pytest.raises(LLMError) as info:
        client.generate("hello")

    message = str(info.value)
    assert "Connection refused" in message  # the reason of the URLError is quoted
    assert GENERATE_URL in message


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (b"not json", "is not valid JSON"),
        (b'{"done": true}', "has no string field 'response'"),
    ],
    ids=["invalid-json", "no-response-field"],
)
def test_generate_unusable_body_is_llm_error(ollama, body, fragment):
    ollama.reply(body)
    client = OllamaClient(base_url=BASE_URL, model="llama3")

    with pytest.raises(LLMError) as info:
        client.generate("hello")

    assert fragment in str(info.value)
    assert GENERATE_URL in str(info.value)


def test_from_settings_reads_settings_and_honours_model_override():
    settings = Settings(ollama_url="http://ollama:11434", ollama_model="llama3", _env_file=None)

    assert OllamaClient.from_settings(settings) == OllamaClient(
        base_url="http://ollama:11434", model="llama3"
    )
    assert OllamaClient.from_settings(settings, model="gemma2:9b") == OllamaClient(
        base_url="http://ollama:11434", model="gemma2:9b"
    )


class FakeModel:
    """Satisfies `TextModel` by structure alone: a `generate` with the protocol's signature."""

    def generate(self, prompt: str, *, system: str | None = None) -> str:
        return f"answer to: {prompt}"


def _complete(model: TextModel, prompt: str) -> str:
    """Stands for code that asks for the `TextModel` protocol, not for `OllamaClient`."""
    return model.generate(prompt)


def test_text_model_protocol_accepts_a_fake():
    assert _complete(FakeModel(), "count junctions") == "answer to: count junctions"
