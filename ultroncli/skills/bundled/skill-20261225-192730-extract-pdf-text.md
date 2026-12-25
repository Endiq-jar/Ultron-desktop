---
id: skill-20261225-192730-extract-pdf-text
name: Extract PDF Text
description: Extract all text content from a PDF or a folder of PDFs into text files.
trigger: read pdfs, extract text from pdf, convert pdf to text, pdf content
created: 2026-12-25T19:27:30
updated: 2026-12-25T19:27:30
version: 2
uses: 0
successes: 0
tags: pdf, text, extraction, documents
---

## Steps
1. Identify PDF files using 'pc_file op=search query=*.pdf'.
2. Use 'read_document' on each PDF to extract structured text.
3. Save the extracted text to 'UData/research/' using 'pc_file op=create'.
4. Provide a summary of the extracted content.

