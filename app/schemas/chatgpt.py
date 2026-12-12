from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SignInAttempt(BaseModel):
    state: Literal["idle", "pending", "failed"]
    message: str | None = Field(default=None, description="Why the last attempt failed.")


class ChatGPTStatus(BaseModel):
    available: bool = Field(description="Whether this server allows Sign in with ChatGPT.")
    connected: bool = Field(description="Whether you have a working ChatGPT sign-in.")
    needs_sign_in: bool = Field(
        description="You signed in before, but that sign-in stopped working: sign in again."
    )
    account_email: str | None = None
    sign_in: SignInAttempt


class SignInStart(BaseModel):
    authorize_url: str = Field(description="Open this in the browser to sign in with ChatGPT.")
