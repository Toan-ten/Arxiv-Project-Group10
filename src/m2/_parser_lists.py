"""Scoped list projection and top-level item hierarchy."""
from __future__ import annotations

from .latex import ParseError
from .latex import command
from .latex import environment
from .latex import group
from .latex import literal_length_target
from .latex import mask_literals
from .latex import mask_root_inline_verbatim
from .latex import skip_space
import re


class ListContent:
    """Behavior only: instance state remains owned and initialized by Tree."""

    def list_item_projection(self, text, depth=0):
        """Lộ item trong group/font wrapper literal; không thực thi macro tùy ý."""
        if depth > 60:
            raise ParseError("List formatting projection exceeds 60")
        out, cursor = [], 0
        def has_item(value):
            return bool(re.search(r"\\item(?![A-Za-z@])", mask_root_inline_verbatim(mask_literals(value))))
        def safe_group(value):
            probe = mask_root_inline_verbatim(mask_literals(value))
            if re.search(r"\\(?:if[A-Za-z]*|else|fi|def|gdef|edef|xdef|let|newcommand|renewcommand|providecommand|newenvironment|renewenvironment|setcounter|addtocounter|lstset|SetKw[A-Za-z]*|begingroup|endgroup)(?![A-Za-z@])", probe):
                raise ParseError("List item group requires scoped TeX semantics")
            return self.list_item_projection(value, depth + 1)
        def transparent(value, chain=()):
            """Prove identity/font/color wrappers, never arbitrary macro effects."""
            if len(chain) > 16:
                return False
            value = value.strip()
            if value.startswith("{"):
                inner, end = group(value, 0)
                if end == len(value):
                    return transparent(inner, chain)
            if value == "#1":
                return True
            if not value.startswith("\\"):
                return False
            token, end = command(value, 0)
            if token in self.gatherer.macros:
                definition = self.gatherer.macros[token]
                evidence = self.gatherer.caption_macro_declarations.get(token, [])
                stable = (len(evidence) == 1 and evidence[0]["unscoped"]
                          and evidence[0]["definition"] == definition
                          and evidence[0]["ordinal"] < self.gatherer.caption_first_uses.get(token, -1))
                if not stable or token in chain or definition[:2] != (1, None):
                    return False
                if value[skip_space(value, end):skip_space(value, end) + 1] != "{":
                    return False
                inner, stop = group(value, end)
                return (stop == len(value) and transparent(inner, chain)
                        and transparent(definition[2], (*chain, token)))
            fonts = {"textbf", "textit", "emph", "textrm", "textsf", "texttt",
                     "textnormal", "textsc", "textup", "textsl", "underline", "mbox"}
            if token in {"color", "textcolor"}:
                if not self.gatherer.packages & {"color", "xcolor"}:
                    return False
                if value[skip_space(value, end):skip_space(value, end) + 1] != "{":
                    return False
                color, end = group(value, end)
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9!._:-]*", color):
                    return False
                if token == "color":
                    return transparent(value[end:], chain)
            elif token not in fonts:
                return False
            if value[skip_space(value, end):skip_space(value, end) + 1] != "{":
                return False
            inner, stop = group(value, end)
            return stop == len(value) and transparent(inner, chain)
        while cursor < len(text):
            if text[cursor] == "{":
                value, end = group(text, cursor)
                if has_item(value):
                    # Chỉ group literal ở vị trí được thực thi, không argument
                    # của command chưa hiểu. Giữ mọi nội dung trong group.
                    out.append(safe_group(value))
                    self.gatherer.math_aliases_used.add("Literal list item formatting group exposed")
                else:
                    out.append(text[cursor:end])
                cursor = end
                continue
            if text[cursor] != "\\":
                out.append(text[cursor]);cursor += 1;continue
            name, end = command(text, cursor)
            if name == "begin":
                env, start = group(text, end)
                _, end = environment(text, start, env)
            elif name == "verb":
                start = end + int(text[end:end+1] == "*")
                delimiter = text[start:start+1]
                stop = text.find(delimiter, start+1) if delimiter else -1
                if stop < 0:raise ParseError("Unclosed list verbatim")
                end = stop + 1
            elif name in self.gatherer.macros:
                argc, default, replacement = self.gatherer.macros[name]
                normalized = replacement.strip()
                if normalized.startswith("{"):
                    body, stop = group(normalized, 0)
                    if stop == len(normalized):normalized = body.strip()
                formatting = re.fullmatch(r"\\color\s*\{([A-Za-z][A-Za-z0-9!._:-]*)\}\s*#1", normalized)
                evidence = self.gatherer.caption_macro_declarations.get(name, [])
                stable = (len(evidence) == 1 and evidence[0]["unscoped"]
                          and evidence[0]["definition"] == self.gatherer.macros[name]
                          and evidence[0]["ordinal"] < self.gatherer.caption_first_uses.get(name, -1))
                if (argc == 1 and default is None
                        and (formatting and "color" not in self.gatherer.macros
                             or stable and transparent(normalized, (name,)))):
                    argument, stop = group(text, end)
                    if has_item(argument):
                        out.append(safe_group(argument));cursor = stop
                        self.layout_metadata.append(dict(command="list_item_color_wrapper", macro=name, color=formatting[1] if formatting else None))
                        continue
            # Các argument của command vẫn opaque. Riêng color/font là declaration
            # không lấy body; scanner sẽ gặp item theo sau nó như bình thường.
            stop = end
            while (start := skip_space(text, stop)) < len(text) and text[start] == "{":
                _, stop = group(text, start)
            out.append(text[cursor:stop]);cursor = stop
        return "".join(out)

    def items(self, text, parent, depth, *, allow_prefix=False):
        text = self.list_item_projection(text)
        # A paragraph layout scope can wrap an actual list item. Expose it
        # before splitting items; otherwise that item would be silently merged
        # into its predecessor or rejected as prose. Keep balanced contents.
        cursor = 0
        while cursor < len(text):
            if text[cursor] != "\\":
                cursor += 1
                continue
            name, end = command(text, cursor)
            if name == "verb":
                start = end + int(text[end:end + 1] == "*")
                delimiter = text[start:start + 1]
                stop = text.find(delimiter, start + 1) if delimiter else -1
                if stop < 0:
                    raise ParseError("Unclosed list verbatim")
                cursor = stop + 1
                continue
            if name == "begin":
                env, start = group(text, end)
                if env == "sloppypar":
                    if env in self.gatherer.local_environments:
                        raise ParseError("Locally redefined sloppypar requires environment semantics")
                    raw, end = environment(text, start, env)
                    text = text[:cursor] + raw + text[end:]
                    continue
            cursor = end
        # Find top-level items only, ignoring commands nested in environments/braces.
        positions, pos, nesting, braces = [], 0, 0, 0
        while pos < len(text):
            if text[pos] == "\\":
                name, end = command(text, pos)
                if name in {"begin", "end"}:
                    _, end = group(text, end)
                    nesting += 1 if name == "begin" else -1
                elif name == "item" and nesting == 0 and braces == 0:
                    positions.append((pos, end))
                pos = end
            else:
                braces += int(text[pos] == "{") - int(text[pos] == "}")
                pos += 1
        if not positions:
            if allow_prefix:
                self.parse(text, parent, depth)
                return
            raise ParseError("List without explicit items")
        prefix = text[:positions[0][0]]
        if prefix.strip() and allow_prefix:
            parent = self.parse(prefix, parent, depth)
        elif prefix.strip():
            # These literal list layout assignments precede the first item in
            # real sources. Validate their boundaries, then reuse normal layout
            # parsing; arbitrary text/macros are not silently discarded.
            cursor = 0
            while (cursor := skip_space(prefix, cursor)) < len(prefix):
                if prefix[cursor] == "{":
                    value, stop = group(prefix, cursor)
                    if re.fullmatch(r"[{}\s]*", value):
                        cursor = stop
                        continue
                    raise ParseError("Unsupported nonempty group before first list item")
                if prefix[cursor] != "\\":
                    raise ParseError("Unsupported text before first list item")
                name, cursor = command(prefix, cursor)
                if name in self.gatherer.macros:
                    raise ParseError("Locally redefined list prefix command: " + name)
                if name == "label":
                    label, cursor = group(prefix, cursor)
                    self.layout_metadata.append(dict(command="list_label", label=label, element_id=parent))
                elif name == "vspace":
                    cursor = skip_space(prefix, cursor)
                    cursor += int(prefix[cursor:cursor + 1] == "*")
                    value, cursor = group(prefix, cursor)
                    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)", value.strip()):
                        raise ParseError("Unsupported text before first list item: nonliteral vertical spacing")
                elif name == "setlength":
                    target, cursor = literal_length_target(prefix, cursor)
                    if target.strip() not in {r"\itemsep", r"\leftskip", r"\parskip", r"\parsep", r"\partopsep", r"\topsep"}:
                        raise ParseError("Unsupported text before first list item: layout target " + target)
                    _, cursor = group(prefix, cursor)
                elif name in {"itemsep", "leftskip"}:
                    match = re.match(r"\s*=?\s*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)(?![A-Za-z0-9.])", prefix[cursor:])
                    if not match:
                        raise ParseError("Unsupported text before first list item: nonliteral layout")
                    cursor += match.end()
                else:
                    raise ParseError("Unsupported text before first list item: \\" + name)
            self.parse(prefix, parent, depth)
        for idx, (_, start) in enumerate(positions):
            stop = positions[idx + 1][0] if idx + 1 < len(positions) else len(text)
            start = skip_space(text, start)
            label = f"item {idx + 1}"
            if text[start:start + 1] == "[":
                label, start = group(text, start, "[", "]")
            item = self.add("item", label, parent)
            self.parse(text[start:stop], item, depth)
