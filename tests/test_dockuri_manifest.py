from __future__ import annotations

import importlib
import json
import re
import sys
import unittest
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
PKG_DIR = SRC_DIR / "diagit"
MANIFEST_PATH = SRC_DIR / "dockuri.json"

EXPECTED_OPERATION_IDS = {
    "parse_diagit_process_uri",
    "parse_diagit_dsl",
    "read_diagit_dsl_grammar",
    "read_diagit_diagnostics_catalog",
    "read_diagit_responsibility_boundary",
    "compute_diagit_action_id",
}
ALLOWED_EFFECTS = {"pure", "read"}


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_manifest() -> dict[str, Any]:
    raw = MANIFEST_PATH.read_text(encoding="utf-8")
    data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    if not isinstance(data, dict):
        raise TypeError("Manifest root must be a JSON object")
    return data


def _resolve_runtime_ref(runtime_ref: str) -> Callable[..., Any]:
    rel_path, attr_name = runtime_ref.split(":", 1)
    target = (ROOT / rel_path).resolve()
    pkg_root = PKG_DIR.resolve()
    if not target.is_relative_to(pkg_root) or not target.is_file():
        raise AssertionError(f"runtimeRef outside src/diagit/ or missing: {runtime_ref}")
    module = importlib.import_module(f"diagit.{target.stem}")
    fn = getattr(module, attr_name)
    if not callable(fn):
        raise TypeError(f"runtimeRef target is not callable: {runtime_ref}")
    return cast(Callable[..., Any], fn)


def _assert_matches_schema(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    if "anyOf" in schema:
        branches = schema["anyOf"]
        if isinstance(branches, list):
            for branch in branches:
                if not isinstance(branch, dict):
                    continue
                try:
                    _assert_matches_schema(value, branch, path)
                except AssertionError:
                    continue
                return
            raise AssertionError(f"{path}: value {value!r} matched no anyOf branch")
    if "const" in schema and value != schema["const"]:
        raise AssertionError(f"{path}: expected const {schema['const']!r}, got {value!r}")
    if "enum" in schema and value not in schema["enum"]:
        raise AssertionError(f"{path}: expected one of {schema['enum']!r}, got {value!r}")
    expected_type = schema.get("type")
    if expected_type is not None:
        allowed = [expected_type] if isinstance(expected_type, str) else list(expected_type)
        matches = (
            ("object" in allowed and isinstance(value, dict))
            or ("array" in allowed and isinstance(value, list))
            or ("string" in allowed and isinstance(value, str))
            or ("integer" in allowed and type(value) is int)
            or ("boolean" in allowed and isinstance(value, bool))
            or ("null" in allowed and value is None)
        )
        if not matches:
            raise AssertionError(f"{path}: expected type {allowed!r}, got {type(value).__name__}")
    if isinstance(value, str):
        min_len = schema.get("minLength")
        if isinstance(min_len, int) and len(value) < min_len:
            raise AssertionError(f"{path}: string shorter than {min_len}")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.fullmatch(pattern, value) is None:
            raise AssertionError(f"{path}: string {value!r} does not match {pattern!r}")
    if isinstance(value, list):
        min_items = schema.get("minItems")
        if isinstance(min_items, int) and len(value) < min_items:
            raise AssertionError(f"{path}: array shorter than {min_items}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                _assert_matches_schema(item, item_schema, f"{path}[{idx}]")
    if isinstance(value, dict):
        props = schema.get("properties")
        for req in schema.get("required", ()):
            if req not in value:
                raise AssertionError(f"{path}: missing required key {req!r}")
        if schema.get("additionalProperties") is False and isinstance(props, dict):
            extra = sorted(set(value) - set(props))
            if extra:
                raise AssertionError(f"{path}: unexpected keys {extra!r}")
        if isinstance(props, dict):
            for key, sub_schema in props.items():
                if key in value and isinstance(sub_schema, dict):
                    _assert_matches_schema(value[key], sub_schema, f"{path}.{key}")


class TestDockuriManifest(unittest.TestCase):
    def test_manifest_is_closed_pure_and_non_authoritative(self) -> None:
        manifest = _load_manifest()
        self.assertEqual(manifest.get("schema"), "wellmanifest.dockuri/manifest/v1")
        self.assertEqual(manifest.get("app"), "semcod-diagit")
        self.assertEqual(manifest.get("repository"), "https://github.com/semcod/diagit")
        self.assertEqual(manifest.get("authority"), "catalog_only_no_execution_grant")
        self.assertIs(manifest.get("grants_execution_authority"), False)

        operations = manifest.get("operations")
        self.assertIsInstance(operations, list)
        assert isinstance(operations, list)
        self.assertEqual(len(operations), 6)

        seen_ids: set[str] = set()
        seen_uris: set[str] = set()
        for op in operations:
            self.assertIsInstance(op, dict)
            assert isinstance(op, dict)
            op_id = op.get("id")
            uri = op.get("uri")
            effects = op.get("effects")
            schema = op.get("inputSchema")

            self.assertIsInstance(op_id, str)
            assert isinstance(op_id, str)
            self.assertNotIn(op_id, seen_ids)
            seen_ids.add(op_id)

            self.assertIsInstance(uri, str)
            assert isinstance(uri, str)
            self.assertTrue(uri.startswith("proc://semcod-diagit/"))
            self.assertTrue(uri.endswith("/v1"))
            self.assertNotIn(uri, seen_uris)
            seen_uris.add(uri)

            self.assertIsInstance(effects, list)
            assert isinstance(effects, list)
            self.assertTrue(effects)
            self.assertTrue(set(effects).issubset(ALLOWED_EFFECTS))

            self.assertIsInstance(schema, dict)
            assert isinstance(schema, dict)
            self.assertEqual(schema.get("type"), "object")
            self.assertIs(schema.get("additionalProperties"), False)

            output_schema = op.get("outputSchema")
            self.assertIsInstance(output_schema, dict)
            assert isinstance(output_schema, dict)
            self.assertIn("type", output_schema)
            self.assertNotEqual(output_schema, {"type": "object"})

        self.assertEqual(seen_ids, EXPECTED_OPERATION_IDS)

    def test_runtime_refs_resolve_and_invoke_all_six_operations(self) -> None:
        if str(SRC_DIR) not in sys.path:
            sys.path.insert(0, str(SRC_DIR))

        from diagit.dsl import DslError
        from diagit.messages import FleetSummary
        from diagit.uri import InvalidProcessUri

        manifest = _load_manifest()
        operations = manifest["operations"]
        callables: dict[str, Callable[..., Any]] = {
            str(op["id"]): _resolve_runtime_ref(str(op["runtimeRef"])) for op in operations
        }
        self.assertEqual(set(callables.keys()), EXPECTED_OPERATION_IDS)

        schemas: dict[str, dict[str, Any]] = {
            str(op["id"]): cast(dict[str, Any], op["outputSchema"]) for op in operations
        }
        def _msg_payload(msg: Any) -> dict[str, Any]:
            return cast(dict[str, Any], json.loads(json.dumps(asdict(msg), default=str)))

        parse_process_uri = callables["parse_diagit_process_uri"]
        parsed_uri = parse_process_uri("diagit://fleet/query/summary")
        self.assertIsInstance(parsed_uri, FleetSummary)
        _assert_matches_schema(_msg_payload(parsed_uri), schemas["parse_diagit_process_uri"])
        _assert_matches_schema(
            _msg_payload(parse_process_uri("diagit://repository/semcod/diagit/query/report")),
            schemas["parse_diagit_process_uri"],
        )
        _assert_matches_schema(
            _msg_payload(parse_process_uri("diagit://fleet/query/findings?limit=10")),
            schemas["parse_diagit_process_uri"],
        )
        with self.assertRaises(InvalidProcessUri):
            parse_process_uri("https://example.com")

        parse_dsl = callables["parse_diagit_dsl"]
        parsed_dsl = parse_dsl("```diagitdsl\nQUERY SUMMARY\n```")
        self.assertIsInstance(parsed_dsl, FleetSummary)
        _assert_matches_schema(_msg_payload(parsed_dsl), schemas["parse_diagit_dsl"])
        _assert_matches_schema(
            _msg_payload(parse_dsl("```diagitdsl\nQUERY REPOSITORY ID semcod/diagit\n```")),
            schemas["parse_diagit_dsl"],
        )
        with self.assertRaises(DslError):
            parse_dsl("QUERY SUMMARY")

        grammar_text = callables["read_diagit_dsl_grammar"]
        grammar = grammar_text()
        self.assertIsInstance(grammar, str)
        self.assertIn("QUERY", grammar)
        self.assertIn("SUMMARY", grammar)
        _assert_matches_schema(grammar, schemas["read_diagit_dsl_grammar"])

        diagnostics_catalog = callables["read_diagit_diagnostics_catalog"]
        catalog = diagnostics_catalog()
        self.assertIsInstance(catalog, list)
        self.assertTrue(catalog)
        first = catalog[0]
        self.assertIsInstance(first, dict)
        self.assertTrue({"code", "id", "severity"}.issubset(first.keys()))
        _assert_matches_schema(catalog, schemas["read_diagit_diagnostics_catalog"])

        responsibility_boundary = callables["read_diagit_responsibility_boundary"]
        boundary = responsibility_boundary()
        self.assertIsInstance(boundary, dict)
        self.assertEqual(boundary.get("owner"), "diagit")
        self.assertTrue(boundary.get("owns"))
        self.assertTrue(boundary.get("excludes"))
        _assert_matches_schema(boundary, schemas["read_diagit_responsibility_boundary"])

        action_id = callables["compute_diagit_action_id"]
        digest_a = action_id("delete_branch", "semcod/diagit", {"branch": "ticket/1"})
        digest_b = action_id("delete_branch", "semcod/diagit", {"branch": "ticket/1"})
        digest_c = action_id("delete_branch", "semcod/diagit", {"branch": "ticket/2"})
        self.assertEqual(len(digest_a), 64)
        self.assertEqual(digest_a, digest_b)
        self.assertNotEqual(digest_a, digest_c)
        self.assertTrue(all(ch in "0123456789abcdef" for ch in digest_a))
        _assert_matches_schema(digest_a, schemas["compute_diagit_action_id"])
