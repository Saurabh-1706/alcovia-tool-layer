class ToolError(Exception):
    """Raised anywhere in a tool; turned into {ok: false, error: {code, message}}."""

    CODES = {"forbidden", "not_found", "invalid_request", "needs_clarification"}

    def __init__(self, code, message):
        assert code in self.CODES, code
        super().__init__(message)
        self.code = code
        self.message = message


def forbidden(msg):
    return ToolError("forbidden", msg)


def not_found(msg):
    return ToolError("not_found", msg)


def invalid(msg):
    return ToolError("invalid_request", msg)


def clarify(msg):
    return ToolError("needs_clarification", msg)
