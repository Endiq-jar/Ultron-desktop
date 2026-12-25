---
id: skill-20261225-192757-validate-json-xml
name: Validate JSON/XML
description: Validate the syntax of JSON or XML files.
trigger: check json syntax, validate xml, is this json valid, fix json errors
created: 2026-12-25T19:27:57
updated: 2026-12-25T19:27:57
version: 2
uses: 0
successes: 0
tags: data, json, xml, validation
---

## Steps
1. Read the target file.
2. Use 'code_run' to attempt parsing the file as JSON or XML.
3. Report any syntax errors with line numbers.
4. Confirm if the file is valid.

