import json
import logging
import re
import time
from typing import TypeVar

from django.conf import settings
from google import genai
from google.genai import errors as genai_errors
from pydantic import BaseModel, ValidationError

from .sanitizers import redact_secrets

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class GeminiError(Exception):
    """Base error raised by the shared Gemini service with safe user-facing messages."""


class GeminiUnavailableError(GeminiError):
    """Raised when AI is disabled or GEMINI_API_KEY is not configured."""


class GeminiRateLimitError(GeminiError):
    """Raised when Gemini API quota/rate limits are exceeded."""


class GeminiResponseValidationError(GeminiError):
    """Raised when Gemini returns malformed or schema-invalid JSON."""


def is_ai_configured() -> bool:
    """Return True only when AI is enabled and a non-empty API key is configured."""
    return bool(
        getattr(settings, "AI_ENABLED", True)
        and getattr(settings, "GEMINI_API_KEY", "").strip()
    )


def get_configured_model() -> str:
    return getattr(settings, "GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def _strip_markdown_fences(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _extract_status_code(exc: Exception) -> int | None:
    for attr in ("code", "status_code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    return None


class GeminiClientService:
    """
    Shared lightweight wrapper around the official google-genai SDK using the
    stable v1 Interactions API with strict JSON schema validation, timeouts,
    limited retries, and zero provider-side interaction storage (store=False).
    """

    def __init__(self, client=None):
        self._injected_client = client

    def _get_client(self):
        if self._injected_client is not None:
            return self._injected_client
        if not is_ai_configured():
            raise GeminiUnavailableError(
                "Gemini AI is not configured (GEMINI_API_KEY missing or AI_ENABLED=False)."
            )
        return genai.Client(api_key=settings.GEMINI_API_KEY.strip())

    def generate_structured(
        self,
        *,
        system_instruction: str,
        user_input: str,
        schema_cls: type[T],
        model_name: str | None = None,
        temperature: float = 0.2,
    ) -> tuple[T, str]:
        """
        Invoke Gemini Interactions API (`store=False`), parse structured JSON,
        and validate strictly against the provided Pydantic schema.
        Returns (validated_model_instance, resolved_model_name).
        """
        if not self._injected_client and not is_ai_configured():
            raise GeminiUnavailableError(
                "Gemini AI is disabled or GEMINI_API_KEY is not configured."
            )

        client = self._get_client()
        resolved_model = (model_name or get_configured_model()).strip()
        max_input_chars = getattr(settings, "GEMINI_MAX_INPUT_CHARS", 12000)
        max_output_tokens = getattr(settings, "GEMINI_MAX_OUTPUT_TOKENS", 2048)
        timeout_seconds = float(getattr(settings, "GEMINI_TIMEOUT_SECONDS", 25))
        max_retries = max(0, int(getattr(settings, "GEMINI_MAX_RETRIES", 2)))

        bounded_input = redact_secrets(user_input or "")[:max_input_chars]
        response_schema = schema_cls.model_json_schema()

        last_error: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                interaction = client.interactions.create(
                    model=resolved_model,
                    system_instruction=system_instruction,
                    input=bounded_input,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": response_schema,
                    },
                    generation_config={
                        "temperature": temperature,
                        "max_output_tokens": max_output_tokens,
                    },
                    store=False,
                    timeout=timeout_seconds,
                )
                raw_text = _strip_markdown_fences(getattr(interaction, "output_text", "") or "")
                if not raw_text:
                    raise GeminiResponseValidationError(
                        "Gemini returned an empty response."
                    )
                parsed_obj = json.loads(raw_text)
                validated = schema_cls.model_validate(parsed_obj)
                return validated, resolved_model
            except GeminiResponseValidationError:
                raise
            except (json.JSONDecodeError, ValidationError) as exc:
                logger.warning("Gemini structured output validation failed: %s", type(exc).__name__)
                raise GeminiResponseValidationError(
                    "Gemini response could not be validated against the required JSON schema."
                ) from exc
            except genai_errors.APIError as exc:
                status_code = _extract_status_code(exc)
                last_error = exc
                if status_code == 429:
                    if attempt < max_retries:
                        time.sleep(0.25 * (attempt + 1))
                        continue
                    raise GeminiRateLimitError(
                        "Gemini API rate limit reached. Please try again in a moment."
                    ) from exc
                if status_code in {408, 500, 502, 503, 504} and attempt < max_retries:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                if status_code in {401, 403}:
                    raise GeminiUnavailableError(
                        "Gemini API authentication failed. Verify GEMINI_API_KEY configuration."
                    ) from exc
                raise GeminiError(
                    "Gemini AI request failed due to an upstream service error."
                ) from exc
            except TimeoutError as exc:
                last_error = exc
                if attempt < max_retries:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise GeminiError("Gemini AI request timed out.") from exc
            except Exception as exc:
                last_error = exc
                exc_name = type(exc).__name__.lower()
                if "timeout" in exc_name or "timed out" in str(exc).lower():
                    if attempt < max_retries:
                        time.sleep(0.2 * (attempt + 1))
                        continue
                    raise GeminiError("Gemini AI request timed out.") from exc
                if "ratelimit" in exc_name or "429" in str(exc):
                    raise GeminiRateLimitError(
                        "Gemini API rate limit reached. Please try again shortly."
                    ) from exc
                logger.warning("Unexpected Gemini client failure: %s", type(exc).__name__)
                raise GeminiError("AI assistance is temporarily unavailable.") from exc

        raise GeminiError("AI assistance request failed.") from last_error
