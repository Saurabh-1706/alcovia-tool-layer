"""One entry point for every tool call: validate envelope -> authenticate -> run tool -> wrap result."""
from .access import authenticate
from .errors import ToolError
from .schemas import ALLOWED_ARGS, TOOL_SPECS
from .store import Store
from .tools import TOOLS


class Service:
    def __init__(self):
        self.store = Store()

    def list_tools(self):
        return {"tools": TOOL_SPECS}

    def reset(self):
        self.store.reset()
        return {"ok": True, "data": {"reset": True}}

    def call(self, tool_name, body):
        try:
            if tool_name not in TOOLS:
                raise ToolError("not_found", f"Unknown tool '{tool_name}'. See GET /tools.")
            if not isinstance(body, dict):
                raise ToolError("invalid_request", "Body must be a JSON object with caller_id, role and args.")
            args = body.get("args", {})
            if args is None:
                args = {}
            if not isinstance(args, dict):
                raise ToolError("invalid_request", "'args' must be a JSON object.")
            unknown = set(args) - ALLOWED_ARGS[tool_name]
            if unknown:
                raise ToolError("invalid_request", f"Unknown argument(s) {sorted(unknown)} for {tool_name}. "
                                f"Allowed: {sorted(ALLOWED_ARGS[tool_name]) or 'none'}.")
            with self.store.lock:
                caller = authenticate(self.store.db, body.get("caller_id"), body.get("role"))
                data = TOOLS[tool_name](self.store, caller, args)
            return {"ok": True, "data": data}
        except ToolError as e:
            return {"ok": False, "error": {"code": e.code, "message": e.message}}
