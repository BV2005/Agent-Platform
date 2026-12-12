from __future__ import annotations

from typing import Any

from openai import AsyncOpenAI

from app.engine.exceptions import (
    ChatGPTNotEligibleError,
    ChatGPTSignInRejectedError,
    ChatGPTSignInRequiredError,
    ChatGPTUnsupportedFieldError,
    ChatGPTUsageLimitError,
    EngineError,
    ProviderApiKeyMissingError,
    ProviderCredentialUnavailableError,
    ProviderError,
    ProviderInvalidRequestError,
    ProviderPermissionError,
    ProviderResponseError,
    ProviderServerError,
)
from app.engine.providers.base import BaseAdapter
from app.engine.providers.error_translation import OPENAI, translate_openai_error
from app.schemas.providers import ModelRequest, ModelResponse, StopReason

_STOP_REASONS: dict[str, StopReason] = {
    "stop": "end_turn",
    "length": "max_tokens",
    "content_filter": "refusal",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
}


# OpenAI's model list mixes chat models with embedding, image, audio and moderation models.
# Kept: IDs in a chat family; dropped: any ID naming a non-chat use.
_CHAT_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")
_NON_CHAT_MARKERS = (
    "embedding", "dall-e", "whisper", "tts", "moderation", "audio", "realtime",
    "transcribe", "image", "search", "davinci", "babbage",
)


def is_chat_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return lowered.startswith(_CHAT_PREFIXES) and not any(
        marker in lowered for marker in _NON_CHAT_MARKERS
    )


# ChatGPT plan usage errors (Responses API error.code) -> engine error class.
_CHATGPT_ERRORS: dict[str, type[ProviderError]] = {
    "subscription_sharing_usage_limit_exceeded": ChatGPTUsageLimitError,
    "subscription_sharing_user_not_eligible": ChatGPTNotEligibleError,
    "subscription_sharing_invalid_user": ChatGPTSignInRejectedError,
    "subscription_sharing_unsupported_capability": ChatGPTUnsupportedFieldError,
    "subscription_sharing_route_not_supported": ProviderInvalidRequestError,
    "subscription_sharing_usage_unavailable": ProviderServerError,
    "subscription_sharing_user_unavailable": ProviderServerError,
    "chatpass_v2_scope_not_authorized": ProviderPermissionError,
    "chatpass_v2_invalid_authorization_context": ProviderPermissionError,
}
# Responses API incomplete_details.reason -> stop reason.
_INCOMPLETE_REASONS: dict[str, StopReason] = {
    "max_output_tokens": "max_tokens",
    "content_filter": "refusal",
}


def chatgpt_error(
    code: str | None,
    *,
    status: int | None = None,
    message: str | None = None,
    param: str | None = None,
    request_id: str | None = None,
) -> ProviderError:
    """An engine error for a ChatGPT plan usage failure. The raw message is kept for logs only."""
    error_class = _CHATGPT_ERRORS.get(code or "", ProviderResponseError)
    detail = message if message is None or param is None else f"{message} (param: {param})"
    return error_class(
        OPENAI,
        http_status=status,
        provider_error_code=code,
        provider_request_id=request_id,
        provider_message=detail,
    )


class OpenAIAdapter(BaseAdapter):
    """OpenAI models through the API key (Chat Completions) or a user's ChatGPT plan.

    A request with ``credential="chatgpt"`` carries that user's Sign in with ChatGPT access
    token and goes to the Responses API with ``store: false`` and ``stream: true``, as
    ChatGPT plan usage requires; output limits and sampling fields are not sent there.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        chatgpt: bool = False,
        max_retries: int = 2,
        timeout: float | None = None,
    ) -> None:
        api_key = api_key.strip() if api_key else None
        if not api_key and not chatgpt:
            raise ProviderApiKeyMissingError(OPENAI)
        self._options: dict[str, Any] = {"max_retries": max_retries}
        if timeout is not None:
            self._options["timeout"] = timeout
        self.client: AsyncOpenAI | None = (
            AsyncOpenAI(api_key=api_key, **self._options) if api_key else None
        )
        self.chatgpt = chatgpt

    @property
    def credentials(self) -> frozenset[str]:
        """The credentials this server offers: a subset of {"api_key", "chatgpt"}."""
        offered = {"api_key"} if self.client is not None else set()
        if self.chatgpt:
            offered.add("chatgpt")
        return frozenset(offered)

    def _api_client(self) -> AsyncOpenAI:
        if self.client is None:
            raise ProviderCredentialUnavailableError(OPENAI, "api_key")
        return self.client

    async def generate_response(self, request: ModelRequest) -> ModelResponse:
        if request.credential == "chatgpt":
            return await self._generate_with_chatgpt(request)
        client = self._api_client()
        messages = [{"role": "user", "content": request.task_prompt}]
        if request.system_prompt is not None:
            messages.insert(0, {"role": "system", "content": request.system_prompt})
        token_key = "max_completion_tokens" if request.model_name.startswith(("o1", "o3", "o4")) else "max_tokens"
        parameters: dict[str, Any] = {token_key: request.max_tokens}
        if request.parameters:
            # Validated against the model's parameter rules, already at their body paths.
            parameters["extra_body"] = request.parameters
        try:
            response = await client.chat.completions.create(
                model=request.model_name,
                messages=messages,
                **parameters,
            )
        except EngineError:
            raise
        except Exception as exc:  # every SDK/transport failure becomes an EngineError
            raise translate_openai_error(exc) from exc
        return self._to_model_response(response)

    async def _generate_with_chatgpt(self, request: ModelRequest) -> ModelResponse:
        if not self.chatgpt:
            raise ProviderCredentialUnavailableError(OPENAI, "chatgpt")
        if request.access_token is None:
            raise ChatGPTSignInRequiredError()
        kwargs: dict[str, Any] = {
            "model": request.model_name,
            "input": [{"role": "user", "content": request.task_prompt}],
            "store": False,
            "stream": True,
        }
        if request.system_prompt is not None:
            # System messages are rejected here; instructions carry the system prompt.
            kwargs["instructions"] = request.system_prompt
        if request.parameters:
            kwargs["extra_body"] = request.parameters
        client = AsyncOpenAI(api_key=request.access_token.get_secret_value(), **self._options)
        final: Any = None
        request_id: str | None = None
        try:
            stream = await client.responses.create(**kwargs)
            raw = getattr(stream, "response", None)
            request_id = raw.headers.get("x-request-id") if raw is not None else None
            async for event in stream:
                kind = getattr(event, "type", "")
                if kind in ("response.completed", "response.incomplete"):
                    final = event.response
                elif kind == "response.failed":
                    error = getattr(event.response, "error", None)
                    raise chatgpt_error(
                        getattr(error, "code", None),
                        message=getattr(error, "message", None),
                        request_id=request_id,
                    )
                elif kind == "error":
                    raise chatgpt_error(
                        getattr(event, "code", None),
                        message=getattr(event, "message", None),
                        param=getattr(event, "param", None),
                        request_id=request_id,
                    )
        except EngineError:
            raise
        except Exception as exc:
            raise self._translate_chatgpt_exception(exc) from exc
        finally:
            await client.close()
        if final is None:
            # The stream ended without response.completed: never treat that as success.
            raise ProviderResponseError(
                OPENAI,
                provider_message="The ChatGPT stream ended before the response completed.",
                provider_request_id=request_id,
                retryable=True,
            )
        return self._chatgpt_response(final, request_id)

    @staticmethod
    def _translate_chatgpt_exception(exc: BaseException) -> EngineError:
        """SDK errors raised before the stream opened; ChatGPT error codes take precedence."""
        body = getattr(exc, "body", None)
        error = body.get("error", body) if isinstance(body, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if isinstance(code, str) and code in _CHATGPT_ERRORS:
            return chatgpt_error(
                code,
                status=getattr(exc, "status_code", None),
                message=error.get("message") if isinstance(error, dict) else None,
                param=error.get("param") if isinstance(error, dict) else None,
                request_id=getattr(exc, "request_id", None),
            )
        return translate_openai_error(exc)

    @staticmethod
    def _chatgpt_response(response: Any, request_id: str | None) -> ModelResponse:
        try:
            usage = getattr(response, "usage", None)
            details = getattr(response, "incomplete_details", None)
            reason = getattr(details, "reason", None) if details is not None else None
            status = getattr(response, "status", None)
            if status == "incomplete":
                stop_reason: StopReason | None = _INCOMPLETE_REASONS.get(reason or "", "other")
            else:
                stop_reason = "end_turn"
            return ModelResponse(
                model_name=response.model,
                task_output=response.output_text or "",
                input_tokens=getattr(usage, "input_tokens", None) if usage else None,
                output_tokens=getattr(usage, "output_tokens", None) if usage else None,
                finish_reason=reason or status,
                stop_reason=stop_reason,
                provider_request_id=request_id,
            )
        except Exception as exc:
            raise ProviderResponseError(
                OPENAI, provider_message=f"{type(exc).__name__}: {exc}"
            ) from exc

    async def list_models(self, credential: str | None = None) -> list[Any]:
        """The chat models the API key can use (GET /v1/models returns IDs, little else).

        ChatGPT-plan models are listed per user with their own token
        (``ChatGPTOAuthClient.list_models``), not here.
        """
        client = self._api_client()
        try:
            models = [model async for model in client.models.list()]
        except EngineError:
            raise
        except Exception as exc:
            raise translate_openai_error(exc) from exc
        return [model for model in models if is_chat_model(model.id)]

    @staticmethod
    def _to_model_response(response: Any) -> ModelResponse:
        if not getattr(response, "choices", None):
            raise ProviderResponseError(OPENAI, provider_message="Response contained no choices.")
        try:
            choice = response.choices[0]
            usage = response.usage
            finish_reason = choice.finish_reason
            stop_reason = _STOP_REASONS.get(finish_reason, "other") if finish_reason else None
            # A refusal arrives as finish_reason "stop" with no content and the explanation in
            # message.refusal. Report it as a refusal (keeping the text) so the harness rejects
            # it instead of storing an empty "completed" run.
            refusal = getattr(choice.message, "refusal", None)
            refusal_text = refusal if isinstance(refusal, str) and refusal else None
            if refusal_text:
                stop_reason = "refusal"
            return ModelResponse(
                model_name=response.model,
                task_output=choice.message.content or refusal_text or "",
                input_tokens=usage.prompt_tokens if usage else None,
                output_tokens=usage.completion_tokens if usage else None,
                finish_reason=finish_reason,
                stop_reason=stop_reason,
                provider_request_id=getattr(response, "_request_id", None),
            )
        except Exception as exc:
            raise ProviderResponseError(
                OPENAI, provider_message=f"{type(exc).__name__}: {exc}"
            ) from exc

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()
