"""Tests for language detection, syntax spans, and non-executing validation."""
from __future__ import annotations

from itertools import pairwise

from ultron.code_rendering import detect_language, syntax_spans, validate_code


def test_language_detection_respects_labels_and_common_content() -> None:
    assert detect_language("py") == "python"
    assert detect_language("", "def greet():\n    return 'hello'") == "python"
    assert detect_language("", '{"ok": true}') == "json"
    assert detect_language("", "<root />") == "xml"


def test_syntax_spans_highlight_python_without_changing_source() -> None:
    source = 'def hello(name): return "hello", 42 # comment'
    spans = syntax_spans(source, "python")
    tagged = [(source[start:end], tag) for start, end, tag in spans]
    assert ("def", "md_code_keyword") in tagged
    assert ("hello", "md_code_function") in tagged
    assert ('"hello"', "md_code_string") in tagged
    assert ("42", "md_code_number") in tagged
    assert ("# comment", "md_code_comment") in tagged
    assert all(source[start:end] for start, end, _ in spans)
    assert all(left[1] <= right[0] for left, right in pairwise(spans))


def test_code_validation_is_static_and_reports_invalid_code() -> None:
    assert validate_code("print('safe')", "python")[0]
    valid_json, _ = validate_code('{"x": 1}', "json")
    invalid_json, error = validate_code('{bad}', "json")
    invalid_python, _ = validate_code("def f(:", "python")
    assert valid_json and not invalid_json and "line" in error.lower()
    assert not invalid_python


def test_xml_validation_rejects_dtds_and_external_entities() -> None:
    assert validate_code("<root><ok /></root>", "xml")[0]
    valid, message = validate_code("<!DOCTYPE root [<!ENTITY x SYSTEM 'file:///etc/passwd'>]><root>&x;</root>", "xml")
    assert not valid and "DOCTYPE" in message
