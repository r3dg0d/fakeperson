"""Read a fal.ai model's input parameters from its OpenAPI 3.0 schema.

Schemas come from the official model search API (``expand=openapi-3.0``), so
parameters, defaults, enums and ranges are never hard-coded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# fal's documented image_size presets (width, height).
SIZE_PRESETS: dict[str, tuple[int, int]] = {
    "square_hd": (1024, 1024),
    "square": (512, 512),
    "portrait_4_3": (768, 1024),
    "portrait_16_9": (576, 1024),
    "landscape_4_3": (1024, 768),
    "landscape_16_9": (1024, 576),
}


@dataclass
class Param:
    name: str
    types: list[str]
    required: bool = False
    default: Any = None
    enum: list[Any] = field(default_factory=list)
    minimum: float | None = None
    maximum: float | None = None
    description: str = ""
    # image_size-style parameter that also accepts {"width", "height"}
    accepts_size_object: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in self.__dict__.items()
            if v not in (None, [], "", False) or k == "required"
        }


@dataclass
class ModelSchema:
    endpoint_id: str
    params: dict[str, Param]
    output_has_images: bool

    @property
    def size_param(self) -> str | None:
        for name in ("image_size", "aspect_ratio"):
            if name in self.params:
                return name
        return None

    @property
    def accepts_reference_image(self) -> bool:
        return any(n in self.params for n in ("image_url", "image_urls", "reference_image_url"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint_id": self.endpoint_id,
            "size_param": self.size_param,
            "accepts_reference_image": self.accepts_reference_image,
            "output_has_images": self.output_has_images,
            "params": [p.to_dict() for p in self.params.values()],
        }


class SchemaError(ValueError):
    pass


def _resolve(node: Any, components: dict[str, Any], depth: int = 0) -> Any:
    if depth > 20:
        raise SchemaError("schema $ref nesting too deep")
    if isinstance(node, dict) and "$ref" in node:
        ref = str(node["$ref"])
        prefix = "#/components/schemas/"
        if not ref.startswith(prefix):
            raise SchemaError(f"unsupported $ref {ref}")
        return _resolve(components.get(ref[len(prefix) :], {}), components, depth + 1)
    return node


def _param(name: str, spec: dict[str, Any], required: bool, components: dict[str, Any]) -> Param:
    variants = [spec]
    if "anyOf" in spec or "oneOf" in spec:
        variants = [_resolve(v, components) for v in spec.get("anyOf", spec.get("oneOf", []))]
    else:
        variants = [_resolve(spec, components)]
    types: list[str] = []
    enum: list[Any] = []
    size_obj = False
    lo = hi = None
    for v in variants:
        if not isinstance(v, dict):
            continue
        t = v.get("type")
        if isinstance(t, str) and t not in types:
            types.append(t)
        enum.extend(x for x in v.get("enum", []) if x not in enum)
        props = v.get("properties", {})
        if t == "object" or ("width" in props and "height" in props):
            size_obj = size_obj or ("width" in props and "height" in props)
            if "object" not in types:
                types.append("object")
        lo = v.get("minimum", v.get("exclusiveMinimum", lo))
        hi = v.get("maximum", v.get("exclusiveMaximum", hi))
    if enum and not types:
        types.append("string")
    return Param(
        name=name,
        types=types,
        required=required,
        default=spec.get("default"),
        enum=enum,
        minimum=lo,
        maximum=hi,
        description=" ".join(str(spec.get("description", "")).split()),
        accepts_size_object=size_obj,
    )


def _submit_operation(endpoint_id: str, paths: dict[str, Any]) -> dict[str, Any] | None:
    """The POST that submits a job.

    Usually its path is the endpoint id. Some models are published under an
    alias (``openai/gpt-image-2`` documents ``/fal-ai/gpt-image-2``); then take
    the only submit path there is, and nothing when that would be a guess.
    """
    exact = (paths.get(f"/{endpoint_id}") or {}).get("post")
    if exact:
        return dict(exact)
    posts = [
        ops["post"]
        for path, ops in paths.items()
        if "{" not in path and isinstance(ops, dict) and ops.get("post")
    ]
    return dict(posts[0]) if len(posts) == 1 else None


def parse_model_schema(endpoint_id: str, openapi: dict[str, Any]) -> ModelSchema:
    components = openapi.get("components", {}).get("schemas", {})
    paths = openapi.get("paths", {})
    post = _submit_operation(endpoint_id, paths)
    if not post:
        raise SchemaError(f"{endpoint_id}: no submit operation in schema")
    body = (
        post.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
    )
    inp = _resolve(body, components)
    if not isinstance(inp, dict) or "properties" not in inp:
        raise SchemaError(f"{endpoint_id}: input schema has no properties")
    required = set(inp.get("required", []))
    params = {
        name: _param(name, spec, name in required, components)
        for name, spec in inp["properties"].items()
        if isinstance(spec, dict)
    }
    out_name = next((k for k in components if k.endswith("Output")), None)
    out_props = components.get(out_name, {}).get("properties", {}) if out_name else {}
    return ModelSchema(endpoint_id, params, output_has_images="images" in out_props)


def validate_input(schema: ModelSchema, values: dict[str, Any]) -> list[str]:
    """Return problems with ``values`` against the schema (empty list = ok)."""
    problems = []
    for name in values:
        if name not in schema.params:
            problems.append(f"{name}: not a parameter of {schema.endpoint_id}")
    for name, p in schema.params.items():
        if p.required and name not in values:
            problems.append(f"{name}: required")
        if name not in values:
            continue
        v = values[name]
        if isinstance(v, dict):
            if not p.accepts_size_object:
                problems.append(f"{name}: does not accept width/height")
            continue
        if p.enum and v not in p.enum and not (p.accepts_size_object and isinstance(v, dict)):
            problems.append(f"{name}: must be one of {', '.join(map(str, p.enum))}")
        if isinstance(v, int | float) and not isinstance(v, bool):
            if p.minimum is not None and v < p.minimum:
                problems.append(f"{name}: must be >= {p.minimum}")
            if p.maximum is not None and v > p.maximum:
                problems.append(f"{name}: must be <= {p.maximum}")
    return problems
