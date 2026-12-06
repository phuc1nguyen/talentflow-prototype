---
title: Pages
date: 2026-12-05
tags: [agents, adapters, http]
status: active
---

# Pages

Pages are server-rendered Jinja2 templates with autoescape on. There is no frontend framework and
no JavaScript build step; partial updates use htmx, vendored at `adapters/http/static/htmx.min.js`
(`just vendor-htmx` re-downloads it and checks its hash). The layouts, the stylesheet and
`adapters/http/pages.py` are joint; a module's pages live in `adapters/http/<module>/`, which the
module's owner reviews alone.

## A recruiter page

Declare the module's pages object in `adapters/http/<module>/__init__.py`. Nothing else
registers it: `create_app()` walks `adapters/http`, mounts the router at `/<module>` and adds the
label to the navigation.

```python
pages = RecruiterPages(__name__, label="Intake")


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  return pages.render(request, "home.html")
```

The template sits in `<module>/templates/home.html` and starts with
`{% extends "recruiter.html" %}`, filling the `title` and `content` blocks. Each module has its own
template folder, so two modules' `home.html` never collide. Every module serves its home at
`/<module>/`, since the navigation links there.

## An htmx partial

A partial is a template that extends nothing, rendered by its own handler and fetched with
`hx-get`. Render it with `pages.render(request, "requisition_rows.html", requisitions=rows)`.

## A guest page

A Reviewer opening a Guest Review Link sees guest pages only. Declare `guest = GuestPages(__name__)`
beside `pages`; its router mounts at `/guest/<module>` and its templates sit in
`<module>/templates/guest/`, extending `guest.html`. Guest responses send
`Referrer-Policy: no-referrer` and `Cache-Control: no-store`, because the URL carries the link's
token. Never echo the token into the page.

## What the guest layout guarantees, and what it does not

A guest template's environment gets no layout data: no navigation, and no Tenant once tenancy
lands. A guest template that extends `recruiter.html` fails to render, and
`tests/test_pages.py` pins that. The handler still decides what it passes, so resolving a token to
exactly one Shortlist, and passing nothing beyond it, is the sharing module's job.

## Rules CI enforces

- Every page sends a Content-Security-Policy that allows same-origin assets only. Write no inline
  `<script>`, `<style>` or `style` attribute, no `hx-on` (htmx's eval is off), and no external
  URL. Styles go in `static/app.css`.
- Nothing turns autoescape off: no `|safe`, `{% autoescape false %}` or `Markup()`. Render the
  value escaped.
- Every template compiles, and every template it extends, includes or imports exists, even when no
  route renders it.

## Tests

`tests/test_pages.py` derives its cases from the same walk: every navigation link must open a page
in the recruiter layout, every environment must escape, and the Guest Review page must render
without navigation. A new module's home is covered the moment its pages object exists.

## Local course forms

The course app installs sign-in and logout on the exact configured loopback origin. Browser POSTs
require both the exact Origin and a short-lived nonce matched against a host-only cookie. A
protected actor form binds its nonce to the verified course session ID. The separately purposed
guest check can accept browser-supplied `Origin: null` with `Sec-Fetch-Site: same-origin` and the
matching guest nonce and cookie.
See [the local browser guards](../../src/talentflow/adapters/http/course_security.py).

Course cookies are HttpOnly and SameSite Strict. HTTPS uses Secure cookies. The HTTP demo binds
to `127.0.0.1`, requires a loopback peer and exact request Host, and runs without proxy-header
processing or access logs. Default module shells stay available without a database.
