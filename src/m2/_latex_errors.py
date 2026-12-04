"""Shared LaTeX parse errors; public aliases remain in latex."""
from __future__ import annotations



class ParseError(ValueError):
    """Input cannot be interpreted safely by this parser."""


class MissingResourceError(ParseError):
    """A literal, safe resource path was checked but no file exists."""


class BblIntegrityError(ParseError):
    """External bibliography evidence failed validation; never optional fallback."""
