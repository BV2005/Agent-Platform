"""Service-layer behaviour exercised directly (no HTTP)."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import AuthenticationError, ConflictError, NotFoundError
from app.core.security import decode_access_token
from app.models import Agent, Task, User
from app.models.enums import ExecutionStatus
from app.schemas.agent import AgentCreate, AgentUpdate
from app.schemas.auth import LoginRequest, RegisterRequest
from app.schemas.common import PaginationParams
from app.schemas.task import TaskCreate, TaskUpdate
from app.schemas.user import UserUpdate
from app.services.agent import AgentService
from app.services.auth import AuthService
from app.services.task import TaskService
from app.services.user import UserService

PW = "Sup3rSecret!"


async def _register(session: AsyncSession, email: str) -> User:
    """A new user whose catalog holds the permissive test model p / m."""
    from app.repositories.modelcatalog import ModelCatalogRepository
    from app.schemas.providers import ModelInfo

    user = await AuthService(session).register(RegisterRequest(email=email, password=PW))
    await ModelCatalogRepository(session).create(
        user.id, ModelInfo(provider_name="p", model_name="m"), source="manual"
    )
    await session.commit()
    return user


async def test_auth_service_register_login_authenticate_logout(db_session: AsyncSession):
    auth = AuthService(db_session)
    user = await _register(db_session, "a@example.com")
    with pytest.raises(ConflictError):
        await _register(db_session, "a@example.com")

    token = (await auth.login(LoginRequest(email="a@example.com", password=PW))).access_token
    ctx = await auth.authenticate(token)
    assert ctx.user.id == user.id

    await auth.logout(ctx.claims)
    with pytest.raises(AuthenticationError):
        await auth.authenticate(token)
    with pytest.raises(AuthenticationError):
        await auth.login(LoginRequest(email="a@example.com", password="wrong-Pass1"))


async def test_token_for_deleted_user_is_rejected(db_session: AsyncSession):
    auth = AuthService(db_session)
    user = await _register(db_session, "a@example.com")
    token = (await auth.login(LoginRequest(email="a@example.com", password=PW))).access_token
    await UserService(db_session).delete_account(user)
    with pytest.raises(AuthenticationError):
        await auth.authenticate(token)
    assert decode_access_token(token).user_id == user.id  # token itself is still well-formed


async def test_user_service_email_conflict(db_session: AsyncSession):
    await _register(db_session, "a@example.com")
    bob = await _register(db_session, "b@example.com")
    with pytest.raises(ConflictError):
        await UserService(db_session).update_profile(bob, UserUpdate(email="a@example.com"))
    same = await UserService(db_session).update_profile(bob, UserUpdate(email="b@example.com"))
    assert same.email == "b@example.com"


async def test_agent_service_enforces_ownership(db_session: AsyncSession):
    alice, bob = (
        await _register(db_session, "a@example.com"),
        await _register(db_session, "b@example.com"),
    )
    service = AgentService(db_session)
    agent = await service.create(alice, AgentCreate(name="x", provider="P", model="m"))
    assert agent.provider == "p"

    assert (await service.get_owned(alice, agent.id)).id == agent.id
    for call in (
        service.get_owned(bob, agent.id),
        service.update(bob, agent.id, AgentUpdate(name="y")),
        service.delete(bob, agent.id),
        service.get_status(bob, agent.id),
        service.get_output(bob, agent.id),
        service.list_tasks(bob, agent.id, PaginationParams()),
    ):
        with pytest.raises(NotFoundError):
            await call


async def test_task_service_rules(db_session: AsyncSession):
    alice, bob = (
        await _register(db_session, "a@example.com"),
        await _register(db_session, "b@example.com"),
    )
    agents, tasks = AgentService(db_session), TaskService(db_session)
    agent = await agents.create(alice, AgentCreate(name="x", provider="p", model="m"))

    with pytest.raises(NotFoundError):
        await tasks.create(bob, TaskCreate(name="t", agent_id=agent.id))
    task = await tasks.create(alice, TaskCreate(name="t", agent_id=agent.id))
    updated = await tasks.update(alice, task.id, TaskUpdate(name="renamed"))
    assert updated.name == "renamed" and updated.agent_id == agent.id
    # Status is moved only by executions, through TaskService.
    await tasks.record_execution_status(task.id, ExecutionStatus.RUNNING)
    await db_session.commit()
    with pytest.raises(NotFoundError):
        await tasks.update(bob, task.id, TaskUpdate(name="mine now"))
    items, total = await tasks.list(
        alice, PaginationParams(limit=10, offset=0), status="in_progress"
    )
    assert total == 1 and items[0].id == task.id
    await tasks.delete(alice, task.id)
    with pytest.raises(NotFoundError):
        await tasks.get_owned(alice, task.id)


async def test_null_runtime_is_truthful(db_session: AsyncSession):
    user = await _register(db_session, "a@example.com")
    service = AgentService(db_session)
    agent = await service.create(user, AgentCreate(name="x", provider="p", model="m"))
    status, output = (
        await service.get_status(user, agent.id),
        await service.get_output(user, agent.id),
    )
    assert status.execution_enabled is False and status.status.value == "unavailable"
    assert output.available is False and output.output is None


# ---------------------------------------------------------------- transactions / failures
async def test_failed_commit_leaves_nothing_behind(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
):
    async with session_factory() as session:
        service = AuthService(session)

        async def boom() -> None:
            raise RuntimeError("commit failed")

        monkeypatch.setattr(session, "commit", boom)
        with pytest.raises(RuntimeError):
            await service.register(RegisterRequest(email="ghost@example.com", password=PW))
        await session.rollback()  # what get_session() does on error

    async with session_factory() as fresh:
        assert (await fresh.execute(select(func.count()).select_from(User))).scalar_one() == 0


async def test_uncommitted_work_is_not_visible_to_other_sessions(
    session_factory: async_sessionmaker[AsyncSession],
):
    async with session_factory() as writer, session_factory() as reader:
        writer.add(User(email="pending@example.com", hashed_password="x"))
        await writer.flush()  # flushed, not committed
        assert (await reader.execute(select(func.count()).select_from(User))).scalar_one() == 0
        await writer.rollback()


async def test_rollback_after_integrity_error_keeps_session_usable(db_session: AsyncSession):
    await _register(db_session, "a@example.com")
    with pytest.raises(ConflictError):
        await _register(db_session, "a@example.com")
    again = await _register(db_session, "other@example.com")
    assert again.id is not None
    assert (await db_session.execute(select(func.count()).select_from(User))).scalar_one() == 2
    assert (await db_session.execute(select(func.count()).select_from(Agent))).scalar_one() == 0
    assert (await db_session.execute(select(func.count()).select_from(Task))).scalar_one() == 0
