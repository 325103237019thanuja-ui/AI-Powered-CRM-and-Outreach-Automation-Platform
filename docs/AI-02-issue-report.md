# AI-02 Issue Report — Gemini Client Wrapper

Task: review the existing AI-02 implementation (`ai/gemini_client.py`), identify
issues, and raise them with proper details. No code fix is included in this PR,
as instructed. The issue is also raised here:
https://github.com/bhaumikbisht-lab/AI-Powered-CRM-and-Outreach-Automation-Platform/issues/1
(Issues are disabled on the captain's repository, so it was raised in my fork.)

## Problem

Reviewing the existing AI-02 implementation in `ai/gemini_client.py`, I found
three issues in `GeminiClient.generate()`:

**1. API key is sent in the URL**
```python
url = (... f"{self.config.gemini_model}:generateContent"
       f"?key={self.config.gemini_api_key}")
```
URLs get recorded in logs and error messages, so the key can leak. The key
should go in the `x-goog-api-key` header instead.

**2. Fake success when the API key is missing**
```python
if self.config.mock_mode or not self.config.gemini_api_key:
    ...return mock_payload, usage
```
With mock mode explicitly **off** but no key set, the client silently returns
fake draft content with fake token usage (120/65/185). Per `docs/ai-guide.md`,
real calls happen only when `GEMINI_MOCK_MODE=false` **and** a valid key is
present — so mock-off + no-key is a misconfiguration and should fail loudly,
not look like success. No existing test covers this case.

**3. Non-retryable errors are retried**

The broad `except Exception` retries everything 3 times, including HTTP
400/401 and JSON parse failures. Retrying the same request cannot fix those;
it only wastes time and quota. Only transient failures — HTTP 429/5xx and
network timeouts — should be retried.

## Proposed fix (for whoever picks this up)

- Send the API key in the `x-goog-api-key` header; remove `?key=` from the URL.
- Return the mock payload only when `mock_mode` is on; mock-off + missing key
  raises `RuntimeError` with a clear message.
- Retry only 429/5xx (existing backoff) and `httpx.TimeoutException`;
  400/401 and unparseable responses fail immediately.
- Add tests for all of the above.

## How I will explain this in the presentation

1. API key in the URL can leak through logs — it belongs in a header.
2. Missing key silently returns fake mock output — misconfiguration looks
   like success.
3. Permanent errors (400/401, bad JSON) are retried 3 times — only transient
   errors (429/5xx, timeouts) should retry.
