# TalentFlow prototype

The shared screening and sharing core of the TalentFlow ATS, built on synthetic data only.

```sh
just sync && just ci
```

`uv run talentflow` serves the API on port 8090. The domain terms are in [GLOSSARY.md](GLOSSARY.md).

## Who reviews what

`main` takes squash merges only, after three checks pass: `quality` (`just ci`), `squash-message`
(the title and commit messages that become the squash commit) and `owner-review`.

`owner-review` waits for every [code owner](.github/CODEOWNERS) of a changed path except the
author. A module's owner merges changes inside it alone: its `core` or `lib` package and every
folder named after it in `adapters/` and `tests/`. A change that reaches into the other owner's
module, or into joint files (the shared kernel, migrations, CI, `pyproject.toml`, the glossary),
waits for the other owner's approval. Keep a module's adapters and tests in folders named after it;
`tests/test_conventions.py` fails when a file that imports a module sits elsewhere.

While the foundation is built, owner review can be switched off: the repository variable
`OWNER_REVIEW` set to `off` (Settings, Secrets and variables, Actions, Variables) makes the check
pass with a notice; deleting it enforces review again. An open pull request is checked again only
at its next push or review.
