import logging
from typing import Any

from app.core.config import get_settings
from app.core.token_crypto import get_token_cipher
from app.engine.providers.adapters.anthropic import AnthropicAdapter
from app.engine.providers.adapters.openai import OpenAIAdapter
from app.engine.providers.registry import ProviderRegistry

logger = logging.getLogger(__name__)


class ProviderFactory:

    def __init__(self, registry: ProviderRegistry | None = None) -> None:
        self.registry = registry or ProviderRegistry()
        self.settings = get_settings()

    def initialize_providers(self) -> ProviderRegistry:
        # The SDK clients retry transient failures (connection errors, 408/409/429/5xx) with
        # backoff, honouring retry-after / x-should-retry; nothing above them retries again.
        client_options = {
            "max_retries": self.settings.provider_max_retries,
            "timeout": self.settings.provider_timeout_seconds,
        }
        # OpenAI is available with an API key, with Sign in with ChatGPT (which needs a key to
        # encrypt users' tokens), or both.
        chatgpt = get_token_cipher() is not None
        if (self.settings.openai_api_key or chatgpt) and "openai" not in self.registry.providers:
            self.registry.register_provider(
                "openai",
                OpenAIAdapter(
                    api_key=self.settings.openai_api_key or None, chatgpt=chatgpt, **client_options
                ),
            )
        if "anthropic" not in self.registry.providers:
            adapter = self._anthropic_adapter(client_options)
            if adapter is not None:
                self.registry.register_provider("anthropic", adapter)
        return self.registry

    def _anthropic_adapter(self, client_options: dict[str, Any]) -> AnthropicAdapter | None:
        """An adapter with every Anthropic credential this server has, or None without any.

        The Console profile (`ant auth login`) is optional: when it is missing or unreadable
        the adapter is built with the API key alone.
        """
        api_key = self.settings.anthropic_api_key or None
        profile = (self.settings.anthropic_console_profile or "").strip() or None
        if profile is not None:
            try:
                return AnthropicAdapter(api_key=api_key, console_profile=profile, **client_options)
            except Exception as exc:  # noqa: BLE001 - a missing profile means "not available"
                logger.info(
                    "anthropic console sign-in not available",
                    extra={"profile": profile, "reason": type(exc).__name__},
                )
        if api_key:
            return AnthropicAdapter(api_key=api_key, **client_options)
        return None

    def instantiate_all_models(self) -> ProviderRegistry:
        """Compatibility entry point used by the application lifespan."""
        return self.initialize_providers()
