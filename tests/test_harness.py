from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.engine.exceptions import ModelNotInCatalogError
from app.engine.model_config import ModelConfigValidationError
from app.engine.providers.base import BaseAdapter
from app.engine.providers.registry import ProviderRegistry
from app.harness.default_harness import DefaultHarness
from app.models.agent import Agent
from app.schemas.execution import AgentSnapshot, ExecutionContext
from app.schemas.providers import ModelInfo, ModelResponse, ParameterRule


def _make_agent() -> Agent:
    return Agent(
        id=1,
        user_id=1,
        name="Researcher",
        description="Finds facts",
        provider="openai",
        model="gpt-4o",
        system_prompt="Be concise.",
        config={"temperature": 0.2, "max_tokens": 512},
    )


def _snapshot(agent: Agent, **runtime) -> AgentSnapshot:
    """The snapshot as a run sees it: with its owner (and their credential) attached."""
    return AgentSnapshot.from_agent(agent).model_copy(update={"owner_id": 1, **runtime})


_TEMPERATURE = {"temperature": ParameterRule(type="number", min=0, max=2)}


def test_default_harness_constructs_request_from_snapshot():
    agent = _make_agent()
    harness = DefaultHarness(provider_registry=ProviderRegistry())
    snapshot = AgentSnapshot.from_agent(agent)

    request = harness.model_request_constructor(
        "Summarize this.", snapshot
    )

    assert request.provider_name == "openai"
    assert request.model_name == "gpt-4o"
    assert request.system_prompt == "Be concise."
    assert request.task_prompt == "Summarize this."
    assert request.parameters == {"temperature": 0.2}
    assert request.max_tokens == 512
    assert request.credential is None  # not an Anthropic model


def test_default_harness_uses_catalog_limit_when_config_omits_max_tokens():
    agent = _make_agent()
    agent.config = {"temperature": 0.2}
    harness = DefaultHarness(
        provider_registry=ProviderRegistry(),
        model_catalog={
            (1, "openai", "gpt-4o", "api"): ModelInfo(
                provider_name="openai", model_name="gpt-4o", max_output_tokens=2048,
                parameters=_TEMPERATURE,
            )
        },
    )

    request = harness.model_request_constructor("Summarize this.", _snapshot(agent))

    assert request.max_tokens == 2048


@pytest.mark.parametrize(("catalog_limit", "expected"), [(64_000, 8_192), (None, 8_192)])
def test_default_max_tokens_is_capped_for_large_or_unknown_output_limits(catalog_limit, expected):
    agent = _make_agent()
    agent.config = {"temperature": 0.2}
    harness = DefaultHarness(
        provider_registry=ProviderRegistry(),
        model_catalog={
            (1, "openai", "gpt-4o", "api"): ModelInfo(
                provider_name="openai", model_name="gpt-4o", max_output_tokens=catalog_limit,
                parameters=_TEMPERATURE,
            )
        },
    )

    request = harness.model_request_constructor("Summarize this.", _snapshot(agent))

    assert request.max_tokens == expected


def test_default_harness_revalidates_runtime_config_against_catalog():
    agent = _make_agent()
    harness = DefaultHarness(
        provider_registry=ProviderRegistry(),
        model_catalog={
            (1, "openai", "gpt-4o", "api"): ModelInfo(provider_name="openai", model_name="gpt-4o")
        },
    )

    with pytest.raises(ModelConfigValidationError):  # temperature has no rule
        harness.model_request_constructor("Summarize this.", _snapshot(agent))


@pytest.mark.parametrize(
    "catalog",
    [
        {},
        {(1, "anthropic", "gpt-4o", "api"): ModelInfo(provider_name="anthropic", model_name="gpt-4o")},
        # The same model in another user's catalog does not count.
        {(2, "openai", "gpt-4o"): ModelInfo(provider_name="openai", model_name="gpt-4o")},
    ],
)
def test_default_harness_rejects_model_missing_from_catalog(catalog):
    harness = DefaultHarness(provider_registry=ProviderRegistry(), model_catalog=catalog)

    with pytest.raises(ModelNotInCatalogError) as excinfo:
        harness.model_request_constructor("Summarize this.", _snapshot(_make_agent()))

    assert (excinfo.value.provider_name, excinfo.value.model_name) == ("openai", "gpt-4o")


def test_request_places_parameters_at_send_as_paths_and_carries_credential():
    agent = _make_agent()
    agent.provider, agent.model = "anthropic", "claude-x"
    agent.config = {"effort": "high", "thinking": "adaptive", "stop_sequences": ["END"]}
    rules = {
        "effort": ParameterRule(type="choice", choices=["low", "high"], send_as="output_config.effort"),
        "thinking": ParameterRule(type="choice", choices=["adaptive"], send_as="thinking.type"),
        "stop_sequences": ParameterRule(type="string_list", max_items=8),
    }
    harness = DefaultHarness(
        provider_registry=ProviderRegistry(),
        model_catalog={
            (1, "anthropic", "claude-x", "api"): ModelInfo(
                provider_name="anthropic", model_name="claude-x", parameters=rules
            )
        },
    )

    request = harness.model_request_constructor(
        "Hi", _snapshot(agent, anthropic_auth="console")
    )

    assert request.parameters == {
        "output_config": {"effort": "high"},
        "thinking": {"type": "adaptive"},
        "stop_sequences": ["END"],
    }
    assert request.credential == "console"


def test_runtime_owner_fields_are_never_stored_with_the_snapshot():
    snapshot = _snapshot(_make_agent(), anthropic_auth="console")
    assert "owner_id" not in snapshot.model_dump()
    assert "anthropic_auth" not in snapshot.model_dump()


@pytest.mark.asyncio
async def test_default_harness_execute_updates_context_and_supports_snapshot_replay():
    agent = _make_agent()
    snapshot_dict = AgentSnapshot.from_agent(agent).model_dump(mode="json")
    snapshot = AgentSnapshot.model_validate(snapshot_dict)

    adapter = AsyncMock(spec=BaseAdapter)
    adapter.generate_response = AsyncMock(
        return_value=ModelResponse(model_name="gpt-4o", task_output="Done.")
    )
    registry = ProviderRegistry()
    registry.register_provider("openai", adapter)

    harness = DefaultHarness(provider_registry=registry)
    response, updated_context = await harness.execute(
        "Run task",
        ExecutionContext(execution_id=7),
        snapshot,
    )

    assert response.task_output == "Done."
    assert len(updated_context.conversation_history) == 1
    assert updated_context.conversation_history[0].input_prompt == "Run task"
    assert updated_context.conversation_history[0].output_prompt == "Done."
    adapter.generate_response.assert_awaited_once()


@pytest.mark.asyncio
async def test_default_harness_supports_independent_concurrent_executions():
    agent = AgentSnapshot.from_agent(_make_agent())
    responses = {
        "first": ModelResponse(model_name="gpt-4o", task_output="First result"),
        "second": ModelResponse(model_name="gpt-4o", task_output="Second result"),
    }

    async def generate(request):
        await asyncio.sleep(0)
        return responses[request.task_prompt]

    adapter = AsyncMock(spec=BaseAdapter)
    adapter.generate_response.side_effect = generate
    registry = ProviderRegistry()
    registry.register_provider("openai", adapter)
    harness = DefaultHarness(provider_registry=registry)

    first_context = ExecutionContext(execution_id=1)
    second_context = ExecutionContext(execution_id=2)
    first_result, second_result = await asyncio.gather(
        harness.execute("first", first_context, agent),
        harness.execute("second", second_context, agent),
    )

    first_response, first_updated = first_result
    second_response, second_updated = second_result
    assert first_response.task_output == "First result"
    assert second_response.task_output == "Second result"
    assert first_updated.execution_id == 1
    assert second_updated.execution_id == 2
    assert [item.input_prompt for item in first_updated.conversation_history] == ["first"]
    assert [item.input_prompt for item in second_updated.conversation_history] == ["second"]
    assert adapter.generate_response.await_count == 2
