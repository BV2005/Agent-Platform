from app.engine.providers.base import BaseAdapter
from app.engine.exceptions import ProviderCleanupError, ProviderNotRegisteredError
class ProviderRegistry:
    def __init__(self) -> None:
        self.providers:dict[str,BaseAdapter] = dict()
    def register_provider(self , provider_name:str,adapter:BaseAdapter) -> None:
        if provider_name in self.providers:
            raise ValueError(f"Provider '{provider_name}' is already registered")
        self.providers[provider_name] = adapter
    async def unregister_provider(self , provider_name:str) -> None:
        if provider_name not in self.providers:
            raise ProviderNotRegisteredError(provider_name)
        await self.providers[provider_name].close()
        del self.providers[provider_name]
    def get_provider(self, provider_name: str) -> BaseAdapter:
        try:
            return self.providers[provider_name]
        except KeyError as exc:
            raise ProviderNotRegisteredError(provider_name) from exc

    async def close_all(self) -> None:
        failures: list[tuple[str, BaseException]] = []
        for provider_name,adapter in list(self.providers.items()):
            try:
                await adapter.close()
            except Exception as exc:
                failures.append((provider_name, exc))
            else:
                del self.providers[provider_name]
        if failures:
            raise ProviderCleanupError(failures)
