"""Deterministic element IDs and hierarchy edges on the owning Tree."""
from __future__ import annotations

from ._parser_specs import LEVELS
from .latex import group
from .latex import normalize
from .latex import options
import hashlib
import re


class HierarchyContent:
    """Behavior only: instance state remains owned and initialized by Tree."""

    def add(self, kind, content, parent, root=False, literal=False, *, acronym_float=False):
        if not literal and kind != "sentence":
            content = self.formatting_projection(content)
        if not literal and kind in {"figure", "heading", "block_formula"}:
            content = self.acronym_usage.raw(content, in_float=acronym_float)
        if kind == "figure" and not literal:
            content = self.normalize_caption_leaf(content)
        content = content if literal else normalize(content, self.aliases)
        if not content and not root and kind != "item":
            return parent
        signature = kind + "\0" + content
        self.occurrences[signature] += 1
        suffix = (f"root{self.version}" if root else
                  hashlib.sha256(signature.encode()).hexdigest()[:24] + f"-{self.occurrences[signature]}")
        eid = self.aid.replace(".", "-").replace("/", "-") + "#" + suffix
        self.nodes.append(dict(element_id=eid, arxiv_id=self.aid, kind=kind, content=content))
        if parent is not None:
            self.edges.append(dict(arxiv_id=self.aid, version=self.version, element_id=eid, parent_id=parent))
        return eid

    def _command_heading(self, frame):
        frame.front_matter = False
        frame.flush()
        if frame.text[frame.end:frame.end + 1] == "*":
            frame.end += 1
        frame.end = options(frame.text, frame.end)
        title, frame.end = group(frame.text, frame.end)
        if self.credits_depth:
            labels = {"ackname": "Acknowledgments", "discintname": "Disclosure of Interests"}
            for label, value in labels.items():
                if title.strip() == "\\" + label and label not in self.gatherer.macros:
                    title = value
        # Springer back-matter headings are unnumbered peers of
        # sections, not prose to discard or children of Conclusions.
        rank = LEVELS.get(frame.name, LEVELS["section"])
        while frame.headings and frame.headings[-1][0] >= rank:
            frame.headings.pop()
        nested_reference = frame.reference_section and frame.reference_rank is not None and rank > frame.reference_rank
        is_reference_heading = bool(re.fullmatch(r"(?:references|bibliography|references and notes)", normalize(self.formatting_projection(title)), re.I))
        frame.reference_section = nested_reference or is_reference_heading
        if is_reference_heading:
            frame.reference_rank = rank
        elif not frame.reference_section:
            frame.reference_rank = None
        if not frame.reference_section:
            eid = self.add("heading", title, frame.current())
            frame.headings.append((rank, eid))
