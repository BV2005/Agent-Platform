from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.engine.exceptions import (
    ProviderAuthenticationError,
    ProviderNotRegisteredError,
    RateLimitError,
)
from app.engine.model_config import ModelConfigValidationError, ModelConfigValidator
from app.engine.providers.adapters.anthropic import AnthropicAdapter
from app.engine.providers.factory import ProviderFactory
from app.engine.providers.registry import ProviderRegistry
from app.repositories.exceptions import ModelNotFoundError
from app.repositories.modelcatalog import ModelCatalogRepository
from app.schemas.agent import AgentConfig
from app.schemas.providers import ModelInfo, ModelRequest, ParameterRule
from tests.conftest import openai_adapter_with_user_key


def catalog_model() -> ModelInfo:
    return ModelInfo(provider_name="openai", model_name="catalog-test")


def test_unknown_provider_is_typed_error():
    with pytest.raises(ProviderNotRegisteredError):
        ProviderRegistry().get_provider("missing")


def test_model_config_validation_respects_capabilities_and_limits():
    model = ModelInfo(
        provider_name="openai", model_name="test-model",
        parameters={"temperature": ParameterRule(type="number", min=0, max=1)},
        max_output_tokens=100,
    )
    validator = ModelConfigValidator()
    assert validator.validate(AgentConfig(temperature=0.2, max_tokens=20), model)
    with pytest.raises(ModelConfigValidationError):  # no rule for it
        validator.validate({"stop_sequences": ["END"]}, model)
    with pytest.raises(ModelConfigValidationError):  # above the model's output limit
        validator.validate({"max_tokens": 101}, model)
    with pytest.raises(ModelConfigValidationError):  # above the rule's max
        validator.validate({"temperature": 1.5}, model)


def test_model_without_rules_accepts_only_max_tokens():
    model = ModelInfo(provider_name="anthropic", model_name="claude-test")
    validator = ModelConfigValidator()
    assert validator.validate({"max_tokens": 20}, model)
    with pytest.raises(ModelConfigValidationError):
        validator.validate({"temperature": 0.2}, model)


@pytest.mark.asyncio
async def test_openai_adapter_normalizes_response():
    adapter = openai_adapter_with_user_key()
    adapter.client.chat.completions.create = AsyncMock(return_value=SimpleNamespace(
        model="test-model",
        choices=[SimpleNamespace(message=SimpleNamespace(content="hello"), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=2, completion_tokens=1),
    ))
    response = await adapter.generate_response(
        ModelRequest(
            provider_name="openai", model_name="test-model", task_prompt="hi", max_tokens=10,
            access_token="user-key",
        )
    )
    assert response.task_output == "hello"
    assert response.input_tokens == 2
    await adapter.close()


@pytest.mark.asyncio
async def test_anthropic_adapter_normalizes_response():
    adapter = AnthropicAdapter("test-key")
    adapter.client.messages.create = AsyncMock(return_value=SimpleNamespace(
        model="claude-test", content=[SimpleNamespace(type="text", text="hello")],
        usage=SimpleNamespace(input_tokens=3, output_tokens=2), stop_reason="end_turn",
    ))
    response = await adapter.generate_response(
        ModelRequest(
            provider_name="anthropic", model_name="claude-test", task_prompt="hi", max_tokens=10
        )
    )
    assert response.task_output == "hello"
    await adapter.close()


def test_factory_registers_configured_providers(monkeypatch):
    factory = ProviderFactory(ProviderRegistry())
    # OpenAI needs only the encryption key: users bring their own API keys.
    monkeypatch.setattr("app.engine.providers.factory.get_token_cipher", lambda: object())
    monkeypatch.setattr(factory.settings, "anthropic_api_key", "anthropic-test")
    monkeypatch.setattr(factory.settings, "anthropic_console_profile", None)
    registry = factory.initialize_providers()
    assert set(registry.providers) == {"openai", "anthropic"}
    assert registry.providers["anthropic"].credentials == {"api_key"}


def test_factory_skips_a_missing_console_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))  # an empty config directory
    factory = ProviderFactory(ProviderRegistry())
    monkeypatch.setattr("app.engine.providers.factory.get_token_cipher", lambda: None)
    monkeypatch.setattr(factory.settings, "anthropic_api_key", None)
    monkeypatch.setattr(factory.settings, "anthropic_console_profile", "default")
    assert factory.initialize_providers().providers == {}

    monkeypatch.setattr(factory.settings, "anthropic_api_key", "anthropic-test")
    registry = factory.initialize_providers()
    assert registry.providers["anthropic"].credentials == {"api_key"}


async def _user_id(db_session, email: str = "owner@example.com") -> int:
    from app.models.user import User

    user = User(email=email, hashed_password="x")
    db_session.add(user)
    await db_session.flush()
    return user.id


@pytest.mark.asyncio
async def test_catalog_is_per_owner_and_missing_model_is_typed(db_session):
    repository = ModelCatalogRepository(db_session)
    owner = await _user_id(db_session)
    other = await _user_id(db_session, "other@example.com")
    await repository.create(owner, catalog_model(), source="manual")
    await db_session.commit()

    assert (await repository.get_model(owner, "openai", "catalog-test")).model_name == "catalog-test"
    with pytest.raises(ModelNotFoundError):  # someone else's catalog does not have it
        await repository.get_model(other, "openai", "catalog-test")
    with pytest.raises(ModelNotFoundError):
        await repository.get_model(owner, "openai", "missing")


@pytest.mark.asyncio
async def test_rediscovery_refreshes_limits_but_keeps_parameter_rules(db_session):
    from datetime import UTC, datetime

    repository = ModelCatalogRepository(db_session)
    owner = await _user_id(db_session)
    first = ModelInfo(provider_name="anthropic", model_name="claude-x", max_output_tokens=10)
    await repository.apply_discovered(owner, first, synced_at=datetime.now(UTC))
    entry = await repository.get_entry(owner, "anthropic", "claude-x")
    entry.parameters = {"effort": {"type": "choice", "choices": ["low"]}}  # the user's edit
    await db_session.commit()

    again = first.model_copy(update={"max_output_tokens": 20, "parameters": {}})
    _, created = await repository.apply_discovered(owner, again, synced_at=datetime.now(UTC))
    await db_session.commit()

    model = await repository.get_model(owner, "anthropic", "claude-x")
    assert created is False
    assert model.max_output_tokens == 20
    assert set(model.parameters) == {"effort"}


@pytest.mark.asyncio
async def test_get_all_models_is_keyed_by_owner_for_the_harness(db_session):
    repository = ModelCatalogRepository(db_session)
    owner = await _user_id(db_session)
    await repository.create(owner, catalog_model(), source="manual")
    await db_session.commit()

    catalog = await repository.get_all_models()

    assert set(catalog) == {(owner, "openai", "catalog-test", "api")}


@pytest.mark.asyncio
async def test_provider_errors_and_cleanup():
    adapter = openai_adapter_with_user_key()
    adapter.client.chat.completions.create = AsyncMock(
        side_effect=ProviderAuthenticationError("openai")
    )
    with pytest.raises(ProviderAuthenticationError):
        await adapter.generate_response(
            ModelRequest(
                provider_name="openai", model_name="x", task_prompt="x", max_tokens=1,
                access_token="user-key",
            )
        )
    adapter.client.chat.completions.create = AsyncMock(side_effect=RateLimitError("openai"))
    with pytest.raises(RateLimitError):
        await adapter.generate_response(
            ModelRequest(
                provider_name="openai", model_name="x", task_prompt="x", max_tokens=1,
                access_token="user-key",
            )
        )
    await adapter.close()
