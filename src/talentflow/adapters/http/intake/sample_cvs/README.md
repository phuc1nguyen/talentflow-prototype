# Sample CVs

The synthetic CVs the Intake page lists and serves, and the screening tests replay. [`samples.py`](../samples.py) is the catalog: each file's label, what it demonstrates, its page count, the Requisition it fits, the outcome the deterministic mock gives under policy `bp02-criteria-v1`, and the name parts Redaction needs. The app serves only the file names in that catalog.

The four-page CVs use the fictional bilingual paragraphs in the [demo seed](../../../postgres/shortlists/seed_input.py). The changed, mid and low variants replace or move individual lines. The one-page refused CV runs the Candidate's name into an email address, so model Redaction refuses it. The [replay tests](../../../../../../tests/screening/test_pdf_replay.py) check every text line after extracting the actual PDFs.

The PDFs embed subsets of Liberation Sans 2.1.5 with Unicode mapping for the Vietnamese text. Font data copyright © 2010 Google Corporation and © 2012 Red Hat, Inc. The font is licensed under the SIL Open Font License 1.1. See the [SIL guidance on document embedding, §1.12](https://openfontlicense.org/ofl-faq/).
