"""pdfcore -- layout-aware PDF structure extraction.

Public entry point: :func:`pdfcore.pipeline.parse`.
"""

from .pipeline import parse, parse_to_files  # noqa: F401

__all__ = ["parse", "parse_to_files"]
__version__ = "1.1.0"
