"""output-compression: a compact edit format (CF), a streaming decoder, and Claude Code / Codex integrations."""
from .apply import ApplyError, Change, Plan, Workspace, looks_like_cf, unified_diff
from .decoder import CFError, Decoder, Result, decode
from .encoder import encode_change, encode_edit, encode_new, macroize
from .macros import MACROS, dictionary_text

__version__ = "0.1.0"

__all__ = [
    "ApplyError",
    "CFError",
    "Change",
    "Decoder",
    "MACROS",
    "Plan",
    "Result",
    "Workspace",
    "decode",
    "dictionary_text",
    "encode_change",
    "encode_edit",
    "encode_new",
    "looks_like_cf",
    "macroize",
    "unified_diff",
]
