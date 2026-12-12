from __future__ import annotations

from typing import Any

from anthropic import AsyncAnthropic

from app.engine.exceptions import (
    EngineError,
    ProviderApiKeyMissingError,
    ProviderCredentialUnavailableError,
    ProviderResponseError,
)
from app.engine.providers.base import BaseAdapter
from app.engine.providers.error_translation import ANTHROPIC, translate_anthropic_error
from app.schemas.providers import ModelRequest, ModelResponse, StopReason

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "stop_sequence": "stop_sequence",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "context_window_exceeded",
    "refusal": "refusal",
    "tool_use": "tool_use",
    "pause_turn": "pause_turn",
}


class AnthropicAdapter(BaseAdapter):
    """Claude through the Anthropic SDK, with up to two server credentials.

    ``api_key`` is ANTHROPIC_API_KEY; ``console_profile`` names an ``ant auth login`` profile
    on the server (Console OAuth). Each request says which one to use (``credential``); with
    none, the API key is used when there is one. Every client gets one explicit credential,
    so the SDK never falls back to environment variables or another profile.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        console_profile: str | None = None,
        max_retries: int = 2,
        timeout: float | None = None,
    ) -> None:
        api_key = api_key.strip() if api_key else None
        if not api_key and console_profile is None:
            raise ProviderApiKeyMissingError(ANTHROPIC)
        options: dict[str, Any] = {"max_retries": max_retries}
        if timeout is not None:
            options["timeout"] = timeout
        self.clients: dict[str, AsyncAnthropic] = {}
        # The profile first: a missing one raises before any other client is opened.
        if console_profile is not None:
            self.clients["console"] = AsyncAnthropic(profile=console_profile, **options)
        if api_key:
            self.clients["api_key"] = AsyncAnthropic(api_key=api_key, **options)

    @property
    def credentials(self) -> frozenset[str]:
        """The credentials this server has: a subset of {"api_key", "console"}."""
        return frozenset(self.clients)

    def _client_for(self, credential: str | None) -> AsyncAnthropic:
        chosen = credential or ("api_key" if "api_key" in self.clients else "console")
        client = self.clients.get(chosen)
        if client is None:
            raise ProviderCredentialUnavailableError(ANTHROPIC, chosen)
        return client

    @property
    def client(self) -> AsyncAnthropic:
        """The client used when a request names no credential (the API key when there is one)."""
        return self._client_for(None)

    async def generate_response(self, request: ModelRequest) -> ModelResponse:
        client = self._client_for(request.credential)
        kwargs: dict[str, Any] = {
            "model": request.model_name,
            "messages": [{"role": "user", "content": request.task_prompt}],
            "max_tokens": request.max_tokens,
        }
        if request.system_prompt is not None:
            kwargs["system"] = request.system_prompt
        if request.parameters:
            # Validated against the model's parameter rules and already at their body paths
            # (e.g. output_config.effort); sent as body fields so new API parameters need no
            # SDK upgrade.
            kwargs["extra_body"] = request.parameters
        try:
            response = await client.messages.create(**kwargs)
        except EngineError:
            raise
        except Exception as exc:  # every SDK/transport failure becomes an EngineError
            raise translate_anthropic_error(exc) from exc
        return self._to_model_response(response)

    async def list_models(self, credential: str | None = None) -> list[Any]:
        """Every model the account can use, from GET /v1/models (auto-paginated)."""
        client = self._client_for(credential)
        try:
            return [model async for model in client.models.list()]
        except EngineError:
            raise
        except Exception as exc:
            raise translate_anthropic_error(exc) from exc

    @staticmethod
    def _to_model_response(response: Any) -> ModelResponse:
        try:
            output = "".join(block.text for block in response.content if block.type == "text")
            stop_reason = response.stop_reason
            return ModelResponse(
                model_name=response.model,
                task_output=output,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                finish_reason=stop_reason,
                stop_reason=_STOP_REASONS.get(stop_reason, "other") if stop_reason else None,
                provider_request_id=getattr(response, "_request_id", None),
            )
        except Exception as exc:
            raise ProviderResponseError(
                ANTHROPIC, provider_message=f"{type(exc).__name__}: {exc}"
            ) from exc

    async def close(self) -> None:
        for client in self.clients.values():
            await client.close()
