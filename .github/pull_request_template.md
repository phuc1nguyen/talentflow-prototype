<!--
Title: `type(scope): subject`, where scope is the module the change is in (screening, sharing,
redaction, ...) or `repo`. The title becomes the squash commit's subject on main and the
branch's commits are listed as its body, so each commit is one line with no body. Context and
detail go in this description.
Branch: `<scope>/<issue>-<slug>`, for example `screening/10-intake-upload`.
-->

## Intent

<!-- What result does this change create, and for whom? -->

## What changes

Closes #

## Blast radius

<!-- What outside this diff could break: the other owner's module, the shared kernel, ports,
import contracts, migrations, the mock services, CI. Write None if nothing. -->

## Review guide

<!-- The order to read the diff in, and the seams worth checking closely. -->

## Checklist

- [ ] `just ci` passes
