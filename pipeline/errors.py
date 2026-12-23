"""Exceptions with a clear meaning, so callers can react to each one differently."""


class PipelineError(Exception):
    """Base class for every expected pipeline problem."""


class IngestionError(PipelineError):
    """A file cannot be accepted (missing, wrong format, too large, wrong columns)."""


class DuplicateFileError(IngestionError):
    """The same content was already ingested for this dataset."""


class ExtractionError(PipelineError):
    """A source could not be read."""


class QualityGateError(PipelineError):
    """Data is too poor to load. Raised before anything is written to the warehouse."""

    def __init__(self, message: str, dataset: str) -> None:
        super().__init__(message)
        self.dataset = dataset


class LoadError(PipelineError):
    """The database refused the load. The transaction was rolled back."""


class PipelineBusyError(PipelineError):
    """Another run is still in progress."""
