"""deltaview: incrementally maintained aggregate join views over SQLite."""
from .changes import Change, ChangeError, parse_lines, read_changes
from .engine import STRATEGIES, Engine, EngineError
from .spec import Spec, SpecError, load_spec, parse_spec

__all__ = ["Change", "ChangeError", "Engine", "EngineError", "STRATEGIES", "Spec", "SpecError",
           "load_spec", "parse_lines", "parse_spec", "read_changes"]
__version__ = "0.1.0"
