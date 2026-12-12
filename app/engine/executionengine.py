from app.engine.baseengine import BaseEngine
from app.harness.base import BaseHarness
from app.schemas.execution import AgentSnapshot, ExecutionContext
from app.schemas.providers import ModelResponse


class ExecutionEngine(BaseEngine):
    def __init__(self, harness: BaseHarness):
        self.harness = harness
    async def execute(
        self, context: ExecutionContext, agent: AgentSnapshot, execution_input: str
    ) -> tuple[ModelResponse, ExecutionContext]:
        return await self.harness.execute(
                context=context,
                agent=agent,
                prompt=execution_input,
            )
