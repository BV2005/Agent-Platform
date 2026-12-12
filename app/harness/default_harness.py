from __future__ import annotations

import math
from collections.abc import Mapping

from app.engine.exceptions import (
    ContentRefusedError,
    ContextBudgetExceededError,
    ContextWindowExhaustedError,
    GenerationError,
    IncompleteResponseError,
    ModelNotInCatalogError,
    OutputTruncatedError,
)
from app.engine.model_config import ModelConfigValidator, request_parameters
from app.engine.providers.registry import ProviderRegistry
from app.harness.base import BaseHarness
from app.schemas.agent import AgentConfig
from app.schemas.execution import AgentSnapshot, Conversation, ExecutionContext
from app.schemas.providers import Credential, ModelInfo, ModelRequest, ModelResponse

# Output budget when the agent sets no max_tokens. Capped well below large models' limits
# (e.g. 64k): a non-streaming request that long can outlast the provider timeout and be
# retried, paying for several partial generations.
_DEFAULT_MAX_TOKENS = 8_192
# Rough average for English text. Only used to reject requests that clearly cannot fit;
# the provider's own context-length error stays the authority for borderline cases.
_CHARS_PER_TOKEN = 4

# Generation policy: stop reasons that mean the output is not a usable, complete result.
_UNUSABLE_STOP_REASONS: dict[str, type[GenerationError]] = {
    "max_tokens": OutputTruncatedError,
    "context_window_exceeded": ContextWindowExhaustedError,
    "refusal": ContentRefusedError,
    "tool_use": IncompleteResponseError,  # no tool support yet
    "pause_turn": IncompleteResponseError,
}


def _credential(agent: AgentSnapshot) -> Credential | None:
    """The credential the run's owner chose for the agent's provider."""
    if agent.provider == "anthropic":
        return agent.anthropic_auth
    if agent.provider == "openai":
        return agent.openai_auth
    return None


def _estimate_tokens(*texts: str | None) -> int:
    return sum(math.ceil(len(text) / _CHARS_PER_TOKEN) for text in texts if text)


class DefaultHarness(BaseHarness):
    def __init__(
        self,
        provider_registry: ProviderRegistry,
        model_catalog: Mapping[tuple[int, str, str, str], ModelInfo] | None = None,
    ) -> None:
        self.provider_registry = provider_registry
        # None: no catalog loaded, so requests are sent unvalidated. A mapping (even an empty
        # one) is authoritative: a model missing from it is rejected before any network call.
        self.model_catalog = model_catalog
        self.config_validator = ModelConfigValidator()

    def model_request_constructor(
        self, prompt: str, agent: AgentSnapshot
    ) -> ModelRequest:
        runtime_config = AgentConfig.model_validate(agent.config)
        model_info: ModelInfo | None = None
        if self.model_catalog is not None:
            # Each user's catalog is their own: a run is validated against its owner's.
            model_info = self.model_catalog.get(
                (agent.owner_id, agent.provider, agent.model, agent.access)
            )
            if model_info is None:
                raise ModelNotInCatalogError(agent.provider, agent.model)
        if model_info is not None:
            runtime_config = self.config_validator.validate(runtime_config, model_info)
        default_max_tokens = (
            min(model_info.max_output_tokens, _DEFAULT_MAX_TOKENS)
            if model_info and model_info.max_output_tokens is not None
            else _DEFAULT_MAX_TOKENS
        )
        max_tokens = (
            runtime_config.max_tokens
            if runtime_config.max_tokens is not None
            else default_max_tokens
        )
        if model_info is not None and model_info.context_window is not None:
            estimated_input = _estimate_tokens(agent.system_prompt, prompt)
            if estimated_input + max_tokens > model_info.context_window:
                raise ContextBudgetExceededError(
                    model_name=agent.model,
                    estimated_input_tokens=estimated_input,
                    max_tokens=max_tokens,
                    context_window=model_info.context_window,
                )
        return ModelRequest(
            provider_name=agent.provider,
            model_name=agent.model,
            system_prompt=agent.system_prompt,
            task_prompt=prompt,
            max_tokens=max_tokens,
            parameters=request_parameters(runtime_config, model_info),
            credential=_credential(agent),
            access_token=agent.access_token,
        )

    async def model_invoke(
        self,
        request: ModelRequest,
    ) -> ModelResponse:
        adapter = self.provider_registry.get_provider(request.provider_name)
        response = await adapter.generate_response(request)
        return self.response_check(request, response)

    def response_check(self, request: ModelRequest, response: ModelResponse) -> ModelResponse:
        """Raise a GenerationError unless the response is a usable, complete result."""
        error_class = _UNUSABLE_STOP_REASONS.get(response.stop_reason or "")
        if error_class is not None:
            raise error_class(
                request.provider_name,
                request.model_name,
                stop_reason=response.stop_reason,
                partial_output=response.task_output,
                provider_request_id=response.provider_request_id,
                response=response,
            )
        return response

    def context_update(
        self,
        context: ExecutionContext,
        request: ModelRequest,
        response: ModelResponse,
    ) -> ExecutionContext:
        updated_context = context.model_copy(deep=True)
        updated_context.conversation_history.append(
            Conversation(
                input_prompt=request.task_prompt,
                output_prompt=response.task_output,
            )
        )
        return updated_context

    async def execute(
        self,
        prompt: str,
        context: ExecutionContext,
        agent: AgentSnapshot,
    ) -> tuple[ModelResponse, ExecutionContext]:
        request = self.model_request_constructor(prompt, agent)
        response = await self.model_invoke(request)
        context = self.context_update(context, request, response)
        return response, context
