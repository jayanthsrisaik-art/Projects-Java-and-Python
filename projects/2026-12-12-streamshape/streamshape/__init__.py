"""streamshape: validate streamed LLM tool-call JSON while it is still streaming."""
from .parser import (IncompleteJSON, IncrementalParser, JSONStreamError, JSONSyntaxError, Listener,
                     format_path, parse)
from .schema import CompiledSchema, StreamValidator, UnsupportedSchema, Violation
from .guard import (FieldEvent, GuardResult, StreamGuard, ToolCallOutcome, check_text, run_tool_call)

__all__ = ["IncrementalParser", "JSONSyntaxError", "IncompleteJSON", "JSONStreamError", "Listener",
           "format_path", "parse", "CompiledSchema", "StreamValidator", "UnsupportedSchema", "Violation",
           "StreamGuard", "GuardResult", "FieldEvent", "check_text", "run_tool_call", "ToolCallOutcome"]
__version__ = "0.1.0"
