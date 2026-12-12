# ADR 0005 - Ownership returns 404; one error envelope

**Status:** accepted

**Decision.**
* Another user's resource is reported as **404 Not Found**, identical to a non-existent one, so IDs cannot be probed. Missing/invalid credentials are **401**.
* Request bodies use `extra="forbid"`: a client-supplied `user_id` is rejected (422) rather than silently ignored; ownership always derives from the verified token.
* Every error uses `{"error": {"code", "message", "details", "request_id"}}` (validation, HTTP, domain, DB and unhandled errors). Unhandled errors never leak internals; the full traceback is logged with the same `request_id`.
* Clients may supply `X-Request-ID` (validated against a safe pattern); otherwise one is generated. It is echoed in the response header, the error body and every log line.
