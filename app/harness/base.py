from __future__ import annotations

from abc import ABC, abstractmethod

from app.schemas.execution import AgentSnapshot, ExecutionContext
from app.schemas.providers import ModelRequest, ModelResponse


class BaseHarness(ABC):

    @abstractmethod
    def model_request_constructor(
        self, prompt: str, agent: AgentSnapshot
    ) -> ModelRequest:
        raise NotImplementedError

    @abstractmethod
    async def model_invoke(self, request: ModelRequest) -> ModelResponse:
        raise NotImplementedError

    @abstractmethod
    def context_update(
        self, context: ExecutionContext, request: ModelRequest, response: ModelResponse
    ) -> ExecutionContext:
        raise NotImplementedError

    @abstractmethod
    async def execute(
        self,
        prompt: str,
        context: ExecutionContext,
        agent: AgentSnapshot,
    ) -> tuple[ModelResponse, ExecutionContext]:
        raise NotImplementedError
