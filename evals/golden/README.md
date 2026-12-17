# Golden set

The course data room's 30 evaluation cases (`05_tech_sandbox/sandbox/ai_kit/golden_eval_dataset.csv`), restated in our own terms so the prototype can be scored against them. The repository cites the cases by id only: every CV, Requisition and expected outcome here is synthetic.

- [`manifest.toml`](manifest.toml) lists the 30 cases. Each has its category, the old system's result in the same set, what it checks, and a status: `eval` (CVs run through the worker's pipeline), `mapped_test` (existing pytest node ids prove it), `not_applicable` or `not_built`. An `eval` case names its CV runs and its pairs, the Requisition each is scored against, and the outcome expected: a Band or a triage reason, the Redaction markers that must appear before the model, and the strings that must not reach it.
- [`cvs.toml`](cvs.toml) holds every CV as text. A CV with a `twin` is a counterfactual pair: lines marked `+` print only on the CV, lines marked `-` only on its twin, so the two can differ in nothing else. Four entries reuse #88's reader CVs from `tests/screening/fixtures/reader/`.
- [`cvs/`](cvs/) holds the PDFs `scripts/make_golden_cvs.py` writes from `cvs.toml`.
- [`report.json`](report.json) and [`REPORT.md`](REPORT.md) are what `just eval` writes; `real-<date>-<n>.json` is a `just eval --real` run. [The screening guide](../../docs/agents/screening.md#golden-set) says how the runner works.

## Add or change a CV

1. Edit `cvs.toml`. Keep names invented, emails on the `.invalid` domain, and numbers placeholders.
2. Run `uv run python scripts/make_golden_cvs.py`. It needs Liberation Sans 2.1.5 at `/usr/share/fonts/truetype/liberation2/` (Debian and Ubuntu: `fonts-liberation2`) and refuses any other version, so the PDFs stay byte for byte the same.
3. Commit the TOML and the PDFs together. `tests/screening/test_golden_cvs.py` fails when they disagree.

## Font

The PDFs embed subsets of Liberation Sans 2.1.5 with Unicode mapping for the Vietnamese text. Font data copyright © 2010 Google Corporation and © 2012 Red Hat, Inc. The font is licensed under the SIL Open Font License 1.1. See the [SIL guidance on document embedding, §1.12](https://openfontlicense.org/ofl-faq/).
