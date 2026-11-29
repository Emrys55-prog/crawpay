"""Per-request context shared by logging, middleware and error handlers."""
from contextvars import ContextVar

# "-" means "no request in progress" (startup, CLI, tests).
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
