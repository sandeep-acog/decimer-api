"""Domain errors. Each carries the HTTP status and machine-readable code the API returns."""


class DecimerError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class UnsupportedFile(DecimerError):
    status_code = 400
    code = "unsupported_file_type"


class InvalidDocument(DecimerError):
    status_code = 400
    code = "invalid_document"


class InvalidSmiles(DecimerError):
    status_code = 400
    code = "invalid_smiles"


class JobNotFound(DecimerError):
    status_code = 404
    code = "job_not_found"


class FileTooLarge(DecimerError):
    status_code = 413
    code = "file_too_large"


class ServiceBusy(DecimerError):
    status_code = 429
    code = "busy"


class ModelUnavailable(DecimerError):
    status_code = 503
    code = "model_unavailable"


class DeadlineExceeded(DecimerError):
    status_code = 504
    code = "timeout"
