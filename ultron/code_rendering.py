"""Pure helpers shared by the code-block UI and its tests."""
from __future__ import annotations

import ast
import json
import re
from xml.parsers import expat

_CODE_TOKEN_RE = re.compile(
    r"(?P<string>'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\"|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")|"
    r"(?P<comment>#.*$|//.*$|/\*.*?\*/)|"
    r"(?P<number>\b(?:0[xX][\da-fA-F]+|\d+(?:\.\d+)?)\b)|"
    r"(?P<identifier>[A-Za-z_$][\w$]*)|(?P<operator>[{}\[\]().,:;=+*/<>!&|%-])",
    re.MULTILINE,
)

_KEYWORDS = {
    "python": {"and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del", "elif", "else", "except", "False", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "True", "try", "while", "with", "yield", "None", "match", "case"},
    "javascript": {"async", "await", "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else", "export", "extends", "finally", "for", "from", "function", "if", "import", "in", "instanceof", "let", "new", "return", "static", "super", "switch", "this", "throw", "try", "typeof", "var", "void", "while", "with", "yield", "true", "false", "null", "undefined"},
    "typescript": {"abstract", "any", "as", "async", "await", "boolean", "break", "case", "catch", "class", "const", "continue", "declare", "default", "delete", "do", "else", "enum", "export", "extends", "finally", "for", "from", "function", "if", "implements", "import", "in", "interface", "let", "namespace", "new", "number", "private", "protected", "public", "readonly", "return", "static", "string", "super", "switch", "this", "throw", "try", "type", "typeof", "var", "void", "while", "with", "yield", "true", "false", "null", "undefined"},
    "json": {"true", "false", "null"},
    "bash": {"if", "then", "else", "elif", "fi", "for", "while", "do", "done", "case", "esac", "function", "in", "export", "local", "echo", "read", "test"},
    "sql": {"select", "from", "where", "insert", "into", "values", "update", "set", "delete", "create", "table", "alter", "drop", "join", "left", "right", "inner", "outer", "on", "as", "group", "by", "order", "limit", "and", "or", "not", "null", "primary", "key", "foreign", "references"},
}


def detect_language(language: str, code: str = "") -> str:
    """Normalize a fenced language label or infer a common language from its content."""
    label = (language or "").strip().lower().lstrip(".")
    aliases = {"py": "python", "js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "typescript", "sh": "bash", "shell": "bash", "zsh": "bash", "yml": "yaml", "htm": "html", "md": "markdown", "c++": "cpp", "c#": "csharp"}
    label = aliases.get(label, label)
    if label and label not in {"text", "plain", "plaintext", "code"}:
        return label
    sample = code.lstrip()
    if not sample:
        return "text"
    if sample.startswith(("{", "[")):
        try:
            json.loads(sample)
            return "json"
        except (json.JSONDecodeError, TypeError):
            pass
    if sample.startswith("<") and re.search(r"</?[A-Za-z][^>]*>", sample):
        return "html" if re.search(r"<!doctype|<html|<body", sample, re.IGNORECASE) else "xml"
    if re.search(r"^\s*(def|class|from|import)\s+", sample, re.MULTILINE):
        return "python"
    if re.search(r"^\s*(const|let|function|export)\s+", sample, re.MULTILINE):
        return "javascript"
    if re.search(r"^\s*(SELECT|INSERT|UPDATE|DELETE)\b", sample, re.IGNORECASE):
        return "sql"
    if re.search(r"^\s*[%$#]\s+", sample, re.MULTILINE):
        return "bash"
    return "text"


def syntax_spans(code: str, language: str) -> list[tuple[int, int, str]]:
    """Return lexical highlight ranges; this tokenizer never executes input."""
    lang = detect_language(language, code)
    spans: list[tuple[int, int, str]] = []
    for match in _CODE_TOKEN_RE.finditer(code):
        group = match.lastgroup or ""
        token = match.group(0)
        if group == "identifier":
            if token in _KEYWORDS.get(lang, set()):
                tag = "md_code_keyword"
            elif re.match(r"\s*\(", code[match.end():]):
                tag = "md_code_function"
            else:
                tag = "md_code_identifier"
        else:
            tag = {"string": "md_code_string", "comment": "md_code_comment", "number": "md_code_number", "operator": "md_code_operator"}.get(group, "md_code_block")
        spans.append((match.start(), match.end(), tag))
    return spans


def validate_code(code: str, language: str) -> tuple[bool, str]:
    """Perform non-executing syntax checks for Python and structured data blocks."""
    lang = detect_language(language, code)
    try:
        if lang == "python":
            ast.parse(code or "\n")
        elif lang == "json":
            json.loads(code)
        elif lang == "yaml":
            try:
                import yaml  # type: ignore[import-not-found]
            except ImportError:
                return False, "YAML validation needs the optional PyYAML package."
            try:
                yaml.safe_load(code)
            except yaml.YAMLError as exc:
                return False, str(exc)
        elif lang == "xml":
            parser = expat.ParserCreate()

            def reject_doctype(*_args: object) -> None:
                raise ValueError("DOCTYPE declarations are not accepted by the XML validator.")

            def reject_external_entity(*_args: object) -> int:
                return 0

            parser.StartDoctypeDeclHandler = reject_doctype
            parser.ExternalEntityRefHandler = reject_external_entity
            parser.Parse(code, True)
        else:
            return False, f"No local syntax validator is configured for {lang}."
    except (SyntaxError, json.JSONDecodeError, ValueError, expat.ExpatError) as exc:
        return False, str(exc)
    return True, f"{lang.title()} syntax is valid."
