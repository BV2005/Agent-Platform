from __future__ import annotations


class ModelNotFoundError(Exception):
    def __init__(self, provider_name: str, model_name: str):
        self.provider_name = provider_name
        self.model_name = model_name
        super().__init__(
            f"Model '{model_name}' ({provider_name}) is not in your model catalog. "
            "Add it on the Models page."
        )


class ExecutionAlreadyFinishedError(Exception):
    """An execution that is completed, failed or cancelled cannot change status again."""

    def __init__(self, execution_id: int | None, status: object):
        self.execution_id = execution_id
        self.status = status
        super().__init__(f"Execution {execution_id} has already finished ({status}).")


class DuplicateModelError(Exception):
    def __init__(self, provider_name: str, model_name: str):
        self.provider_name = provider_name
        self.model_name = model_name
        super().__init__(
            f"Model '{model_name}' is already registered for provider '{provider_name}'."
        )
