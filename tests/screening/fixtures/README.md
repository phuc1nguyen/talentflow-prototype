# Synthetic Stage 04 PDF fixtures

The four-page CVs use the fictional bilingual paragraphs in the [demo seed](../../../src/talentflow/adapters/postgres/shortlists/seed_input.py). The changed, mid and low variants replace or move individual lines. The separate overlap PDF exercises model redaction refusal. The [replay tests](../test_pdf_replay.py) check every text line after extracting the actual PDFs.

The PDFs embed subsets of Liberation Sans 2.1.5 with Unicode mapping for the Vietnamese text. Font data copyright © 2010 Google Corporation and © 2012 Red Hat, Inc. The font is licensed under the SIL Open Font License 1.1. See the [SIL guidance on document embedding, §1.12](https://openfontlicense.org/ofl-faq/).
