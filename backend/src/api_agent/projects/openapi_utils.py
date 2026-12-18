"""Safe, dependency-light helpers for parsing OpenAPI and Swagger documents."""

from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

import yaml


def safe_server_hint(value: Any) -> str | None:
    """Accept absolute HTTP(S) base URLs as form hints, without contacting them."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) > 2000 or any(
        char.isspace() or ord(char) < 32 or char in "?#\\{}" for char in value
    ):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"http", "https"}
            and url.hostname
            and url.username is None
            and url.password is None
            and url.port != 0
        ):
            return value
    except ValueError:
        pass
    return None


def document_server(root):
    """Pick the first usable root OpenAPI server or Swagger host and explicit scheme."""
    if root.get("openapi"):
        for server in root.get("servers") or []:
            if not isinstance(server, dict) or not isinstance(server.get("url"), str):
                continue
            url = server["url"]
            for name, variable in (server.get("variables") or {}).items():
                if isinstance(variable, dict) and isinstance(variable.get("default"), str):
                    url = url.replace("{" + name + "}", variable["default"])
            if (hint := safe_server_hint(url)) is not None:
                return hint
    elif isinstance(root.get("host"), str):
        for scheme in root.get("schemes") or []:
            # Swagger basePath already forms part of each case path.
            if (hint := safe_server_hint(f"{scheme}://{root['host']}")) is not None:
                return hint
    return None


class DocumentLoader(yaml.SafeLoader):
    """Reject YAML aliases to avoid recursive or exponentially expanded documents."""

    def compose_node(self, parent, index):
        """Keep YAML parsing bounded by source size and forbid alias graphs."""
        if self.check_event(yaml.AliasEvent):
            raise ValueError("yaml_alias_not_supported")
        return super().compose_node(parent, index)


# OpenAPI/JSON Schema has no native date type. Keep unquoted ISO dates as strings
# so json.dumps does not reject datetime.date during local document recognition.
DocumentLoader.add_constructor(
    "tag:yaml.org,2002:timestamp",
    lambda loader, node: loader.construct_scalar(node),
)


def sample(schema, root, depth=0):
    """Build a bounded example from local schema references; never fetch external references."""
    if not isinstance(schema, dict) or depth > 12:
        return None
    if "$ref" in schema:
        return sample(resolve(schema, root), root, depth + 1)
    for key in ("example", "default", "const"):
        if key in schema:
            return deepcopy(schema[key])
    if schema.get("enum"):
        return schema["enum"][0]
    if schema.get("type") == "object" or "properties" in schema:
        return {
            key: sample(value, root, depth + 1)
            for key, value in schema.get("properties", {}).items()
        }
    if schema.get("type") == "array":
        return [sample(schema.get("items", {}), root, depth + 1)]
    if schema.get("type") in {"integer", "number"}:
        return schema.get("minimum", 1)
    if schema.get("type") == "boolean":
        return True
    return "example"


def resolve(node, root):
    """Resolve only local JSON pointers with a cycle guard and explicit unsupported-ref errors."""
    visited = set()
    while isinstance(node, dict) and "$ref" in node:
        reference = node["$ref"]
        if reference in visited or not reference.startswith("#/"):
            raise ValueError("unsupported_or_cyclic_reference")
        visited.add(reference)
        node = root
        try:
            for part in reference[2:].split("/"):
                node = node[part.replace("~1", "/").replace("~0", "~")]
        except (KeyError, TypeError):
            raise ValueError("unresolved_document_reference") from None
    return node
