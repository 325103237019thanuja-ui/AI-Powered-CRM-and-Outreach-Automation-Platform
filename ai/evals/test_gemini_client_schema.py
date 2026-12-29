import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from ai.gemini_client import GeminiClient


def test_generate_includes_response_json_schema():
    schema = {
        "type": "object",
        "properties": {
            "confidence": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
            },
        },
        "required": ["confidence"],
        "additionalProperties": False,
    }

    config = MagicMock()
    config.mock_mode = False
    config.gemini_api_key = "test-api-key"
    config.gemini_model = "gemini-test-model"
    config.timeout_seconds = 5

    api_response = MagicMock()
    api_response.status_code = 200
    api_response.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps({"confidence": 0.8}),
                        }
                    ]
                }
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 5,
            "totalTokenCount": 15,
        },
    }
    api_response.raise_for_status.return_value = None

    http_client = MagicMock()
    http_client.__enter__.return_value = http_client
    http_client.__exit__.return_value = False
    http_client.post.return_value = api_response

    with patch("httpx.Client", return_value=http_client):
        client = GeminiClient(config=config)
        result, usage = client.generate(
            "Diagnose this error",
            schema=schema,
        )

    request_payload = http_client.post.call_args.kwargs["json"]
    generation_config = request_payload["generationConfig"]

    assert generation_config["responseMimeType"] == "application/json"
    assert generation_config["responseJsonSchema"] == schema
    assert result == {"confidence": 0.8}
    assert usage["total_tokens"] == 15


def test_generate_omits_response_json_schema_when_none():
    config = MagicMock()
    config.mock_mode = False
    config.gemini_api_key = "test-api-key"
    config.gemini_model = "gemini-test-model"
    config.timeout_seconds = 5

    api_response = MagicMock()
    api_response.status_code = 200
    api_response.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [{"text": '{"ok": true}'}],
                }
            }
        ]
    }
    api_response.raise_for_status.return_value = None

    http_client = MagicMock()
    http_client.__enter__.return_value = http_client
    http_client.__exit__.return_value = False
    http_client.post.return_value = api_response

    with patch("httpx.Client", return_value=http_client):
        client = GeminiClient(config=config)
        client.generate("Test without schema")

    request_payload = http_client.post.call_args.kwargs["json"]
    assert "responseJsonSchema" not in request_payload["generationConfig"]


def _config(mock_mode=False, api_key="test-api-key"):
    config = MagicMock()
    config.mock_mode = mock_mode
    config.gemini_api_key = api_key
    config.gemini_model = "gemini-test-model"
    config.timeout_seconds = 5
    return config


def _ok_response():
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"text": '{"ok": true}'}]}}
        ],
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 5,
            "totalTokenCount": 15,
        },
    }
    response.raise_for_status.return_value = None
    return response


def _error_response(status_code):
    request = httpx.Request("POST", "https://example.test")
    response = MagicMock()
    response.status_code = status_code
    response.raise_for_status.side_effect = httpx.HTTPStatusError(
        f"HTTP {status_code}",
        request=request,
        response=httpx.Response(status_code, request=request),
    )
    return response


def _http_client(post_side_effect):
    http_client = MagicMock()
    http_client.__enter__.return_value = http_client
    http_client.__exit__.return_value = False
    http_client.post.side_effect = post_side_effect
    return http_client


def _generate(http_client, config=None):
    with patch("httpx.Client", return_value=http_client), patch(
        "ai.gemini_client.time.sleep"
    ):
        return GeminiClient(config=config or _config()).generate("Hello")


def test_api_key_sent_in_header_not_url():
    http_client = _http_client([_ok_response()])

    _generate(http_client)

    url = http_client.post.call_args.args[0]
    headers = http_client.post.call_args.kwargs["headers"]
    assert "key=" not in url
    assert "test-api-key" not in url
    assert headers["x-goog-api-key"] == "test-api-key"


def test_missing_key_with_mock_off_raises_instead_of_fake_success():
    client = GeminiClient(config=_config(mock_mode=False, api_key=None))

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        client.generate("Hello")


def test_mock_mode_on_still_returns_fixture_without_key():
    client = GeminiClient(config=_config(mock_mode=True, api_key=None))

    result, usage = client.generate("Hello")

    assert result["subject"]
    assert usage["total_tokens"] == 185


@pytest.mark.parametrize("status_code", [400, 401])
def test_client_errors_are_not_retried(status_code):
    http_client = _http_client([_error_response(status_code)] * 3)

    with pytest.raises(httpx.HTTPStatusError):
        _generate(http_client)

    assert http_client.post.call_count == 1


def test_unparseable_response_is_not_retried():
    response = _ok_response()
    response.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"text": "not json"}]}}
        ]
    }
    http_client = _http_client([response] * 3)

    with pytest.raises(json.JSONDecodeError):
        _generate(http_client)

    assert http_client.post.call_count == 1


@pytest.mark.parametrize("status_code", [429, 503])
def test_retryable_status_is_retried_then_succeeds(status_code):
    http_client = _http_client([_error_response(status_code), _ok_response()])

    result, usage = _generate(http_client)

    assert result == {"ok": True}
    assert http_client.post.call_count == 2


def test_retryable_status_gives_up_after_three_attempts():
    http_client = _http_client([_error_response(429)] * 3)

    with pytest.raises(httpx.HTTPStatusError):
        _generate(http_client)

    assert http_client.post.call_count == 3


def test_timeout_is_retried_then_succeeds():
    http_client = _http_client(
        [httpx.TimeoutException("timed out"), _ok_response()]
    )

    result, usage = _generate(http_client)

    assert result == {"ok": True}
    assert http_client.post.call_count == 2


def test_timeout_gives_up_after_three_attempts():
    http_client = _http_client([httpx.TimeoutException("timed out")] * 3)

    with pytest.raises(httpx.TimeoutException):
        _generate(http_client)

    assert http_client.post.call_count == 3
