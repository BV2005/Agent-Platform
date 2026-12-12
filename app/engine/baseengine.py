from abc import ABC, abstractmethod

from app.schemas.execution import AgentSnapshot, ExecutionContext
from app.schemas.providers import ModelResponse

class BaseEngine(ABC):
    @abstractmethod
    async def execute(
        self,
        context: ExecutionContext,
        agent: AgentSnapshot,
        execution_input: str,
    ) -> tuple[ModelResponse, ExecutionContext]:
        raise NotImplementedError
