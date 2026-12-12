"""Validation of agent configuration against a catalog model's parameter rules."""

from __future__ import annotations

import math
from typing import Any

from app.engine.exceptions import UnsupportedParameterError
from app.schemas.agent import AgentConfig
from app.schemas.providers import ModelInfo, ParameterRule

# Backwards-compatible name: existing callers catch ModelConfigValidationError.
ModelConfigValidationError = UnsupportedParameterError

# Always accepted (every run sends an output limit); bounded by the model's max_output_tokens.
BUILTIN_PARAMETERS = frozenset({"max_tokens"})


def _check(name: str, value: Any, rule: ParameterRule, model_name: str) -> None:
    def fail(reason: str) -> UnsupportedParameterError:
        return UnsupportedParameterError(f"'{name}' for '{model_name}' {reason}")

    if rule.type == "boolean":
        if not isinstance(value, bool):
            raise fail("must be true or false.")
        return
    if rule.type in ("integer", "number"):
        # bool is an int in Python; it is never a valid number here.
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise fail("must be a number.")
        if rule.type == "integer" and not (isinstance(value, int) or float(value).is_integer()):
            raise fail("must be a whole number.")
        if isinstance(value, float) and not math.isfinite(value):
            raise fail("must be a finite number.")
        if rule.min is not None and value < rule.min:
            raise fail(f"must be at least {rule.min:g}.")
        if rule.max is not None and value > rule.max:
            raise fail(f"must be at most {rule.max:g}.")
        return
    if rule.type in ("string", "choice"):
        if not isinstance(value, str):
            raise fail("must be text.")
        if rule.type == "choice" and value not in (rule.choices or ()):
            raise fail(f"must be one of: {', '.join(rule.choices or ())}.")
        return
    # string_list
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise fail("must be a list of text values.")
    if rule.max_items is not None and len(value) > rule.max_items:
        raise fail(f"can have at most {rule.max_items} items.")


class ModelConfigValidator:
    def validate(self, config: AgentConfig | dict[str, Any], model: ModelInfo) -> AgentConfig:
        """Check every config key against the model's rules; return the parsed config.

        A key is accepted only if the model has a rule for it (``max_tokens`` always is, up to
        the model's output limit). Unknown keys are refused rather than silently dropped, so
        what an agent saves is what its runs send.
        """
        validated = config if isinstance(config, AgentConfig) else AgentConfig.model_validate(config)
        values = validated.model_dump(exclude_none=True)

        for name, value in values.items():
            if name in BUILTIN_PARAMETERS:
                if model.access == "chatgpt":
                    # Sign in with ChatGPT rejects an output limit (max_output_tokens).
                    raise UnsupportedParameterError(
                        f"'{model.model_name}' runs on a ChatGPT plan, which does not accept "
                        f"'{name}'. Leave it empty."
                    )
                continue
            rule = model.parameters.get(name)
            if rule is None:
                raise UnsupportedParameterError(
                    f"Model '{model.model_name}' does not support parameter '{name}'."
                )
            _check(name, value, rule, model.model_name)

        if (
            model.max_output_tokens is not None
            and validated.max_tokens is not None
            and validated.max_tokens > model.max_output_tokens
        ):
            raise UnsupportedParameterError(
                f"max_tokens cannot exceed {model.max_output_tokens} for '{model.model_name}'."
            )
        return validated


def request_parameters(config: AgentConfig, model: ModelInfo | None) -> dict[str, Any]:
    """The validated parameters as a request-body fragment, each at its ``send_as`` path.

    ``max_tokens`` is left out: the harness sends it separately. Without a catalog entry
    (no catalog loaded) parameters go under their own names.
    """
    body: dict[str, Any] = {}
    for name, value in config.model_dump(exclude_none=True).items():
        if name in BUILTIN_PARAMETERS:
            continue
        rule = model.parameters.get(name) if model is not None else None
        path = (rule.send_as if rule is not None and rule.send_as else name).split(".")
        target = body
        for part in path[:-1]:
            nested = target.setdefault(part, {})
            if not isinstance(nested, dict):
                raise UnsupportedParameterError(
                    f"Parameter '{name}' is sent as '{'.'.join(path)}', which clashes with "
                    "another parameter's path."
                )
            target = nested
        if path[-1] in target:
            raise UnsupportedParameterError(
                f"Two parameters are sent as '{'.'.join(path)}'; change one rule's send_as."
            )
        target[path[-1]] = value
    return body
