# Synthetic screening fixtures

The four-page CVs use the fictional bilingual paragraphs in the [demo seed](../../../src/talentflow/adapters/postgres/shortlists/seed_input.py). The changed, mid and low variants replace or move individual lines. The separate overlap PDF exercises model redaction refusal. The [replay tests](../test_pdf_replay.py) check every text line after extracting the actual PDFs.

The [duplicate-board fixture](duplicate-board-entries.json) contains two synthetic sourcing rows, one from ITviec and one from TopDev. The source references and their association with one fictional Candidate are **assumed**. Both rows point to the existing [high-fit CV](fixture-s04-si-high-cv.pdf) and the seeded Carbon Bank reconciliation analyst Requisition. The [fixture check](../test_duplicate_board_entries.py) checks the pair and its shared PDF.

The two Stage 05 live variants use the same bilingual CV. The positive CV adds a unique technical line on page 4. The refusal CV has a labeled employer whose name overlaps an email on page 3. Model redaction can complete and preserves the evaluation evidence. Guest redaction refuses the same PDF. The [joint handoff tests](../../test_shortlist_handoff.py) upload both files, run the worker, and exercise human approval and its publication boundary.

The PDFs embed subsets of Liberation Sans 2.1.5 with Unicode mapping for the Vietnamese text. Font data copyright © 2010 Google Corporation and © 2012 Red Hat, Inc. The font is licensed under the SIL Open Font License 1.1. See the [SIL guidance on document embedding, §1.12](https://openfontlicense.org/ofl-faq/).
