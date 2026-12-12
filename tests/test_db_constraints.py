"""Relationships, constraints and deletion policies enforced by PostgreSQL itself."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Agent, Execution, ExecutionStatus, Task, User


def make_user(email: str = "u@example.com") -> User:
    return User(email=email, hashed_password="x")


def make_agent(user_id: int, name: str = "agent") -> Agent:
    return Agent(user_id=user_id, name=name, provider="anthropic", model="m")


async def test_unique_email(db_session: AsyncSession):
    db_session.add(make_user())
    await db_session.flush()
    db_session.add(make_user())
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_foreign_keys_are_enforced(db_session: AsyncSession):
    db_session.add(make_agent(user_id=424242))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()

    user = make_user()
    db_session.add(user)
    await db_session.flush()
    db_session.add(Task(user_id=user.id, agent_id=999, name="t"))
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_task_status_check_constraint(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    db_session.add(Task(user_id=user.id, name="t", status="exploded"))
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_not_null_constraints(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    db_session.add(Agent(user_id=user.id, name="no-model", provider="p"))
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_defaults_and_timestamps(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    task = Task(user_id=user.id, name="t")
    agent = make_agent(user.id)
    db_session.add_all([task, agent])
    await db_session.flush()
    assert task.status == "pending" and task.agent_id is None
    assert agent.config == {}
    assert user.token_version == 0
    assert task.created_at is not None and task.updated_at is not None

    before = task.updated_at
    task.name = "renamed"
    await db_session.flush()
    assert task.updated_at > before


async def test_server_side_defaults_work_for_raw_sql(db_session: AsyncSession):
    await db_session.execute(
        text("INSERT INTO users (email, hashed_password) VALUES ('raw@example.com', 'x')")
    )
    row = (
        await db_session.execute(text("SELECT created_at, updated_at, token_version FROM users"))
    ).one()
    assert row.created_at is not None and row.updated_at is not None and row.token_version == 0


async def test_bidirectional_relationships(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    agent = make_agent(user.id)
    db_session.add(agent)
    await db_session.flush()
    task = Task(user_id=user.id, agent_id=agent.id, name="t")
    db_session.add(task)
    await db_session.commit()
    db_session.expunge_all()

    loaded = (
        await db_session.execute(
            select(User)
            .where(User.id == user.id)
            .options(selectinload(User.agents).selectinload(Agent.tasks), selectinload(User.tasks))
        )
    ).scalar_one()
    assert [a.name for a in loaded.agents] == ["agent"]
    assert [t.name for t in loaded.agents[0].tasks] == ["t"]
    assert loaded.tasks[0].user_id == loaded.id

    task_row = (
        await db_session.execute(
            select(Task)
            .where(Task.id == task.id)
            .options(selectinload(Task.agent), selectinload(Task.owner))
        )
    ).scalar_one()
    assert task_row.agent.id == agent.id and task_row.owner.email == "u@example.com"


async def test_lazy_loading_fails_loudly_in_async(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.commit()
    from sqlalchemy.exc import InvalidRequestError

    with pytest.raises(InvalidRequestError):
        _ = user.agents


async def test_deleting_agent_sets_task_agent_to_null(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    agent = make_agent(user.id)
    db_session.add(agent)
    await db_session.flush()
    task = Task(user_id=user.id, agent_id=agent.id, name="survivor")
    db_session.add(task)
    await db_session.commit()

    await db_session.delete(agent)
    await db_session.commit()
    db_session.expire_all()
    survivor = (await db_session.execute(select(Task))).scalar_one()
    assert survivor.agent_id is None


async def test_deleting_user_cascades_to_agents_and_tasks(db_session: AsyncSession):
    user, other = make_user("a@example.com"), make_user("b@example.com")
    db_session.add_all([user, other])
    await db_session.flush()
    agent = make_agent(user.id)
    db_session.add(agent)
    await db_session.flush()
    db_session.add_all(
        [
            Task(user_id=user.id, agent_id=agent.id, name="t1"),
            Task(user_id=user.id, name="t2"),
            Task(user_id=other.id, name="keep"),
        ]
    )
    await db_session.commit()

    await db_session.delete(user)
    await db_session.commit()
    assert (await db_session.execute(select(Agent))).scalars().all() == []
    assert [t.name for t in (await db_session.execute(select(Task))).scalars()] == ["keep"]


async def test_execution_constraints_and_deletion_policies(db_session: AsyncSession):
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    agent = make_agent(user.id)
    db_session.add(agent)
    await db_session.flush()
    task = Task(user_id=user.id, agent_id=agent.id, name="t")
    db_session.add(task)
    await db_session.flush()

    bad = Execution(
        task_id=task.id, agent_id=agent.id, agent_config={}, input_prompt="hi", status="bogus"
    )
    db_session.add(bad)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()

    # Re-create user/agent/task after rollback and verify defaults & cascades.
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    agent = make_agent(user.id)
    db_session.add(agent)
    await db_session.flush()
    task = Task(user_id=user.id, agent_id=agent.id, name="t")
    db_session.add(task)
    await db_session.flush()

    execution = Execution(
        task_id=task.id, agent_id=agent.id, agent_config={"max_tokens": 100}, input_prompt="hi"
    )
    db_session.add(execution)
    await db_session.commit()
    assert execution.status == ExecutionStatus.CREATED

    # Deleting the agent deletes its executions (ON DELETE CASCADE, migration 0008); the task
    # is kept, with agent_id set to NULL. (The API refuses while one is active; the database
    # rule itself applies regardless.)
    task_id = task.id
    await db_session.delete(agent)
    await db_session.commit()
    db_session.expire_all()
    assert (await db_session.execute(select(Execution))).scalars().all() == []
    kept_task = await db_session.get(Task, task_id)
    assert kept_task is not None and kept_task.agent_id is None

    # Deleting the task cascades to its executions.
    db_session.add(Execution(task_id=task_id, agent_id=None, agent_config={}, input_prompt="hi"))
    await db_session.commit()
    await db_session.delete(kept_task)
    await db_session.commit()
    assert (await db_session.execute(select(Execution))).scalars().all() == []
