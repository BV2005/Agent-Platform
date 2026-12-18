"""Import every model so ``Base.metadata`` is complete (Alembic and tests rely on this)."""

from app.models.agent import Agent
from app.models.chatgpt import AppSetting, ChatGPTConnection
from app.models.enums import ExecutionStatus, TaskStatus
from app.models.execution import Execution
from app.models.modelcatalog import ModelCatalog
from app.models.provider_credential import ProviderCredential
from app.models.revoked_token import RevokedToken
from app.models.task import Task
from app.models.user import User

__all__ = [
    "Agent",
    "AppSetting",
    "ChatGPTConnection",
    "Execution",
    "ExecutionStatus",
    "ModelCatalog",
    "ProviderCredential",
    "RevokedToken",
    "Task",
    "TaskStatus",
    "User",
]
