"""State belonging to one recursive scanner invocation, never shared across parses."""
from __future__ import annotations

from .latex import ParseError, formatting_snapshot, normalize, sentences


class ParseFrame:
    """Cursor, prose and heading scope; publication/version state stays on Tree.

    Handlers may splice text without losing this frame's headings or formatting
    scopes. Recursive Tree.parse calls always allocate a separate frame.
    """

    def __init__(self, tree, text, parent, depth):
        self.tree = tree
        self.scope_end = "\ufdd0"
        if self.scope_end in text:
            raise ParseError("Reserved formatting scope boundary in source")
        self.formatting_scopes = []
        if depth > 60:
            raise ParseError("Hierarchy recursion exceeds 60")
        self.text, self.parent, self.depth = text, parent or tree.root, depth
        self.headings, self.buffer, self.pos = [], [], 0
        self.reference_section, self.reference_rank = False, None
        self.front_matter = depth == 0 and self.parent == tree.root

    def current(self):
        return self.headings[-1][1] if self.headings else self.parent

    def flush(self):
        if self.buffer and not self.reference_section:
            # Normalize source keys once; Tree.add owns the canonical boundary.
            cleaned = normalize("".join(self.buffer))
            if cleaned:
                self.front_matter = False
            for sentence in sentences(cleaned):
                self.tree.add("sentence", sentence, self.current())
        self.buffer.clear()

    def scoped(self, value):
        self.formatting_scopes.append(("brace", formatting_snapshot(self.tree.gatherer.macros)))
        return value + self.scope_end
