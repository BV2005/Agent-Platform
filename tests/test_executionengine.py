from unittest.mock import AsyncMock

import pytest

from app.engine.executionengine import ExecutionEngine
from app.schemas.execution import AgentSnapshot, ExecutionContext
from app.schemas.providers import ModelResponse


def _snapshot() -> AgentSnapshot:
    return AgentSnapshot(
        name="Researcher",
        provider="openai",
        model="gpt-4o",
        config={"max_tokens": 10},
    )


@pytest.mark.asyncio
async def test_execution_engine_delegates_to_harness():
    result = (
        ModelResponse(model_name="gpt-4o", task_output="done"),
        ExecutionContext(execution_id=1),
    )
    harness = AsyncMock()
    harness.execute.return_value = result
    engine = ExecutionEngine(harness)

    assert await engine.execute(
        ExecutionContext(execution_id=1), _snapshot(), "run"
    ) == result
    harness.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_execution_engine_propagates_harness_errors():
    harness = AsyncMock()
    harness.execute.side_effect = RuntimeError("provider failed")
    engine = ExecutionEngine(harness)

    with pytest.raises(RuntimeError, match="provider failed"):
        await engine.execute(
            ExecutionContext(execution_id=1), _snapshot(), "run"
        )
