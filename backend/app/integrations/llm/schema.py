"""Pydantic -> the strict JSON-schema subset accepted by structured-output APIs."""

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from app.integrations.llm.base import LlmInvalidOutput

_DROP = {"default", "title", "minLength", "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
         "exclusiveMaximum", "minItems", "maxItems", "format", "multipleOf", "uniqueItems"}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Every property required, no extras, no constraints. Pydantic still enforces the constraints."""

    def clean(node: Any, is_properties: bool = False) -> Any:
        if isinstance(node, list):
            return [clean(n) for n in node]
        if not isinstance(node, dict):
            return node
        out = {k: clean(v, k in ("properties", "$defs")) for k, v in node.items() if is_properties or k not in _DROP}
        if not is_properties and out.get("type") == "object" and "properties" in out:
            out["required"] = list(out["properties"])
            out["additionalProperties"] = False
        if not is_properties and "$ref" in out:
            return {"$ref": out["$ref"]}
        return out

    return clean(model.model_json_schema())


def parse_output[T: BaseModel](text: str, model: type[T]) -> T:
    try:
        return model.model_validate(extract_json(text))
    except ValidationError as exc:
        errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:12])
        raise LlmInvalidOutput(f"Output does not match {model.__name__}: {errors}") from None


def extract_json(text: str) -> Any:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL)
    for candidate in (cleaned, fenced.group(1) if fenced else "", cleaned[cleaned.find("{"): cleaned.rfind("}") + 1]):
        try:
            value = json.loads(candidate)
            if isinstance(value, dict):
                return value
        except ValueError:
            continue
    raise LlmInvalidOutput("The model did not return a JSON object.")
