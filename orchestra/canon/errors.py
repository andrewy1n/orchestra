from orchestra.tools.command_kit import CommandError
from orchestra.tools.errors import OrchestraError


class StoreError(OrchestraError):
    pass


class RecordNotFoundError(StoreError):
    pass


class UnmigratedStoreError(StoreError):
    """A read-only open found a store that has not installed ``record_refs``."""


class StaleWriteError(StoreError):
    pass


class StoreNotInitializedError(StoreError):
    pass


class PartialStoreError(StoreError):
    pass


class StoreLockError(StoreError):
    pass


class ReadOnlyStoreError(StoreError):
    pass


class JobWriteError(ReadOnlyStoreError, CommandError):
    pass


class RecordShapeError(StoreError):
    def __init__(self, record_id: str, field: str, message: str) -> None:
        super().__init__(f"record {record_id}: field {field}: {message}")
        self.record_id = record_id
        self.field = field
        self.message = message
