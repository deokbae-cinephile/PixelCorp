#!/usr/bin/env python3
"""
FastAPI OpenAPI schema -> TypeScript type auto-generation

Usage:
    python scripts/generate-api-types.py [--output src/types/api.d.ts]

The backend server must be running to fetch the schema from /openapi.json.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict
from urllib.request import urlopen
from urllib.error import URLError


def fetch_openapi_schema(base_url: str = "http://localhost:8000") -> Dict[str, Any]:
    """Fetch OpenAPI schema from backend"""
    url = f"{base_url}/openapi.json"
    try:
        with urlopen(url, timeout=5) as response:
            return json.loads(response.read().decode())
    except URLError as e:
        print(f"Failed to fetch OpenAPI schema: {e}", file=sys.stderr)
        print("Make sure the backend server is running (localhost:8000)", file=sys.stderr)
        sys.exit(1)


def json_schema_to_ts(schema: Dict[str, Any]) -> str:
    """JSON Schema -> TypeScript type (string)"""
    if "enum" in schema:
        values = " | ".join(f"'{v}'" for v in schema["enum"])
        return values
    elif "anyOf" in schema:
        types = []
        for sub in schema["anyOf"]:
            if "type" in sub:
                types.append(json_schema_to_ts(sub))
            elif "$ref" in sub:
                ref_name = sub["$ref"].split("/")[-1]
                types.append(ref_name)
            else:
                types.append("unknown")
        return " | ".join(types)
    elif "object" in schema.get("type", ""):
        # Object type
        props = schema.get("properties", {})
        if not props:
            return "Record<string, unknown>"
        required = set(schema.get("required", []))
        props_str = []
        for name, prop in props.items():
            ts_type = json_schema_to_ts(prop)
            if name not in required:
                ts_type += " | null"
            props_str.append(f"{name}: {ts_type}")
        # Join properties with semicolons for inline object types
        return "{ " + "; ".join(props_str) + " }"
    elif "array" in schema.get("type", ""):
        items = schema.get("items", {})
        item_type = json_schema_to_ts(items) if items else "any"
        return f"{item_type}[]"
    else:
        # Basic types
        ts_type = {
            "string": "string",
            "number": "number",
            "integer": "number",
            "boolean": "boolean"
        }.get(schema.get("type", ""), "unknown")
        return ts_type


def generate_type_name(schema: Dict[str, Any], name: str) -> str:
    """Generate TypeScript type name from schema"""
    # PascalCase conversion
    return "".join(word.capitalize() for word in name.replace("_", " ").split())


def generate_type_definition(schema: Dict[str, Any], type_name: str, indent: int = 0) -> str:
    """JSON Schema -> TypeScript type definition"""
    lines = []
    indent_str = "  " * indent

    if "$ref" in schema:
        # Reference type
        ref_name = schema["$ref"].split("/")[-1]
        lines.append(f"{indent_str}export type {type_name} = {ref_name};")
    elif "enum" in schema:
        # Enum type
        values = " | ".join(f"'{v}'" for v in schema["enum"])
        lines.append(f"{indent_str}export type {type_name} = {values};")
    elif "anyOf" in schema:
        # anyOf (union type)
        types = []
        for sub in schema["anyOf"]:
            if "type" in sub:
                types.append(json_schema_to_ts(sub))
            elif "$ref" in sub:
                ref_name = sub["$ref"].split("/")[-1]
                types.append(ref_name)
            else:
                types.append("unknown")
        union = " | ".join(types)
        lines.append(f"{indent_str}export type {type_name} = {union};")
    elif "allOf" in schema:
        # allOf (intersection type)
        types = []
        for sub in schema["allOf"]:
            if "$ref" in sub:
                ref_name = sub["$ref"].split("/")[-1]
                types.append(ref_name)
            else:
                types.append(json_schema_to_ts(sub))
        intersection = " & ".join(types)
        lines.append(f"{indent_str}export type {type_name} = {intersection};")
    elif "object" in schema.get("type", ""):
        # Object type (properties)
        props = schema.get("properties", {})
        required = set(schema.get("required", []))

        lines.append(f"{indent_str}export interface {type_name} {{")
        for prop_name, prop_schema in props.items():
            # Optional property
            is_required = prop_name in required
            optional = "?" if not is_required else ""

            prop_type = json_schema_to_ts(prop_schema)
            # Union with null if not required
            if not is_required:
                prop_type = f"{prop_type} | null"

            lines.append(f"{indent_str}  {prop_name}{optional}: {prop_type};")
        lines.append(f"{indent_str}}}")
    elif "array" in schema.get("type", ""):
        # Array type
        items = schema.get("items", {})
        item_type = json_schema_to_ts(items) if items else "any"
        lines.append(f"{indent_str}export type {type_name} = {item_type}[];")
    else:
        # Basic type (string, number, boolean, integer)
        ts_type = {
            "string": "string",
            "number": "number",
            "integer": "number",
            "boolean": "boolean"
        }.get(schema.get("type", ""), "unknown")
        lines.append(f"{indent_str}export type {type_name} = {ts_type};")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="OpenAPI schema -> TypeScript type generator")
    parser.add_argument(
        "--output",
        "-o",
        default="src/types/api.d.ts",
        help="Output file path (default: src/types/api.d.ts)"
    )
    parser.add_argument(
        "--base-url",
        "-u",
        default="http://localhost:8000",
        help="Backend server URL (default: http://localhost:8000)"
    )
    parser.add_argument(
        "--schema-path",
        "-s",
        default="/openapi.json",
        help="OpenAPI schema path (server-relative, default: /openapi.json)"
    )

    args = parser.parse_args()

    # Fetch OpenAPI schema
    print(f"Fetching OpenAPI schema: {args.base_url}{args.schema_path}")
    schema = fetch_openapi_schema(args.base_url)

    components = schema.get("components", {}).get("schemas", {})
    paths = schema.get("paths", {})

    # Generate type definitions
    type_lines = []
    type_lines.append("/**")
    type_lines.append(" * Auto-generated TypeScript type definitions")
    type_lines.append(" * Derived from backend OpenAPI schema.")
    type_lines.append(" * Do not edit manually; run the generator to update.")
    type_lines.append(" */")
    type_lines.append("")

    # Convert component schemas to types
    for schema_name, sch in components.items():
        type_name = generate_type_name(sch, schema_name)
        type_def = generate_type_definition(sch, type_name, indent=0)
        type_lines.append(type_def)
        type_lines.append("")

    # Generate request/ response types for each endpoint
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue

        for method in ['get', 'post', 'put', 'delete', 'patch']:
            if method not in path_item:
                continue

            operation = path_item[method]
            operation_id = operation.get('operationId', '')

            # Request body schema
            request_body = operation.get('requestBody')
            response_schema = (
                operation.get('responses', {})
                .get('200', {})
                .get('content', {})
                .get('application/json', {})
                .get('schema', {})
            )

            if request_body:
                req_schema = (
                    request_body.get('content', {})
                    .get('application/json', {})
                    .get('schema', {})
                )
                if req_schema:
                    type_name = f"{operation_id.capitalize().replace('_', '')}Request"
                    req_type = generate_type_definition(req_schema, type_name, indent=0)
                    type_lines.append(req_type)
                    type_lines.append("")

            if response_schema and isinstance(response_schema, dict):
                type_name = f"{operation_id.capitalize().replace('_', '')}Response"
                resp_type = generate_type_definition(response_schema, type_name, indent=0)
                type_lines.append(resp_type)
                type_lines.append("")

    # Write output file
    output_path = args.output
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write("\n".join(type_lines))

    print(f"Type definitions generated: {output_path}")
    print(f"  - Component schemas: {len(components)}")
    print(f"  - API endpoints: {len(paths)} paths")


if __name__ == "__main__":
    main()
