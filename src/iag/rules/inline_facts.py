"""Bounded literal inline expansion for fact extraction, never script execution."""
import re
from dataclasses import replace


def expand_definition(index, root, source):
    origins = {}
    budget = [10000]

    def expand(node, file, chain=(), parameters=None, stack=()):
        budget[0] -= 1
        if budget[0] < 0:
            raise ValueError("inline fact expansion budget exhausted")
        parameters = parameters or {}

        def substitute(text):
            if not parameters or not isinstance(text, str) or "$" not in text:
                return text
            return re.sub(r"\$([A-Za-z0-9_]+)\$", lambda m: parameters.get(m[1], m[0]), text)

        # Each expansion has its own evidence chain, even for literal inline nodes.
        if chain:
            node = replace(node, key=substitute(node.key), value=substitute(node.value))
        if node.key == "inline_script" and len(stack) < 8:
            args = node.children or ()
            script = substitute(node.scalar("script")) if args else node.value
            loaded = index.inline_nodes(script)
            if loaded and script not in stack:
                values = {}
                dependencies = list(chain) + [(file, node)]
                for arg in args:
                    if arg.key == "script":
                        continue
                    if arg.children is not None or arg.key in values or arg.operator != "=":
                        return [remember(node, file, chain)]
                    value = substitute(arg.value)
                    if isinstance(value, str) and value.startswith("@"):
                        declarations = index.variable_declarations(file, value)
                        if len(declarations) == 1:
                            vf, vn = declarations[0]
                            if vn.children is None and vn.operator == "=":
                                value = vn.value
                                dependencies.append((vf, vn))
                            else:
                                value = "$UNRESOLVED_PARAMETER$"
                        else:
                            value = "$UNRESOLVED_PARAMETER$"
                    values[arg.key] = value or ""
                inline_file, nodes = loaded
                return [result for child in nodes for result in expand(
                    child, inline_file, tuple(dependencies), values, (*stack, script))]
        if node.children is not None:
            children = tuple(result for child in node.children
                             for result in expand(child, file, chain, parameters, stack))
            if len(children) != len(node.children) or any(a is not b for a, b in zip(children, node.children)):
                node = replace(node, children=children)
        return [remember(node, file, chain)]

    def remember(node, file, chain):
        origins[id(node)] = (file, chain)
        return node

    try:
        return expand(root, source)[0], origins
    except ValueError:
        # Preserve the entire unexpanded definition if the bounded expansion failed.
        return root, {}
