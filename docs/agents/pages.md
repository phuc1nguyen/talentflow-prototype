---
title: Pages
date: 2026-12-16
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
label to the navigation. Pass `in_nav=False` to keep the routes mounted but out of the navigation
while a module is under development.

```python
pages = RecruiterPages(__name__, label="Intake")


@pages.router.get("/")
def home(request: Request) -> HTMLResponse:
  return pages.render(request, "home.html")
```

The template sits in `<module>/templates/home.html` and starts with
`{% extends "recruiter.html" %}`, filling the `title` and `content` blocks. The breadcrumb shows
the module's label and, when it differs, the `title`. Each module has its own
template folder, so two modules' `home.html` never collide. Every module serves its home at
`/<module>/`, since the navigation links there.

## The frame

`layouts/recruiter.html` is the one frame for both Tenants, and for Recruiters and Admins: a left rail with the navigation, and a
workspace with a top bar above `main`. The top bar holds the breadcrumb, the Scope chip (Tenant,
Client Pods and Clearance from the verified token) and the account menu with sign-out, which shows
the demo account's name, or the actor id for a token outside the catalog. `frame()` in `pages.py` builds what the layout
shows from the Recruiter a handler's `RecruiterAuth` or `SignedInRecruiter` recorded.

The signed-in Recruiter's Tenant sets `data-tenant` on `<html>` from `TENANTS` in `pages.py`, which
switches colors and density only. Signed-out pages keep the default theme. The sign-in page is outside the frame: a picker of demo
account cards whose Tenant sections set `data-tenant`, so each card carries its Tenant's brand.

Below 760px wide the rail leaves the grid and becomes a drawer: the top bar shows a menu button,
`static/nav.js` opens the drawer and closes it on Escape, the backdrop or a link, and the Scope chip
moves from the top bar into the drawer. Wrap every table in `<div class="table-scroll">`, so a
table too wide for a phone scrolls sideways inside its box instead of the page.

- `static/tokens.css` holds the design tokens (`--tf-*`): the default theme (Carbon Bank) on
  `:root`, the Silico override on `[data-tenant="silico"]`, and the four Band colors, which no
  Tenant overrides. Light mode only. Style with these names, never a literal color or size.
- `static/app.css` styles elements and the frame from the tokens. Its top comment lists the layout
  rules.
- `static/fonts/` self-hosts Inter, Be Vietnam Pro and JetBrains Mono (Latin, Latin Extended and
  Vietnamese subsets), each beside its OFL license. `just vendor-fonts` downloads them again.

`tests/test_frame_layout.py` checks the layout rules in headless Chromium at 1366x768 and
1920x1080, for a Silico and a Carbon Bank Recruiter, on a Screening list long enough to scroll, the
list filtered by job state, a screened job, a job whose Evidence quotes are long, and Intake. After scrolling to the bottom it asserts no horizontal scroll, the rail and
top bar unmoved, `html` and `body` painting the canvas at least the viewport tall, no space outside
the frame, and the last focusable element in `main` visible and uncovered. At 390x844 and 360x740
it asserts nothing but a table box sticks out past the screen, the rail is hidden until the menu
button opens it, and Escape closes it. Add a new page there.

## Times

Show a time with `{% from "_time.html" import when %}` and `{{ when(moment) }}`. It renders
`DD Mon YYYY, HH:mm ICT` on the Asia/Ho_Chi_Minh clock, with the ISO-8601 UTC instant in the
`datetime` and `title` attributes. The `ict` and `utc_iso` filters behind it are registered on
every page environment in `pages.py`.

## An htmx partial

A partial is a template that extends nothing, rendered by its own handler and fetched with
`hx-get`. Render it with `pages.render(request, "requisition_rows.html", requisitions=rows)`.

## An Admin page

A Tenant's Admin sees Admin pages only. Declare `admin_pages = AdminPages(__name__, label="...")`
in the module's `adapters/http/<module>/__init__.py`; its router mounts at `/admin/<module>` and
its templates sit in `<module>/templates/admin/`, extending `admin.html`, which is the same frame.
An Admin template may include the module's own partials from `<module>/templates/`, such as
`_badges.html` or the Events console's `_live.html`; a template in `admin/` wins over one of the
same name.
Every Admin route declares `AdminAuth`, so a recruiter token gets 401. `/admin/` redirects to the
first Admin page.

`AdminPages.render` builds the frame from `admin_frame()`: the Admin navigation (one entry per
module with Admin pages), the Tenant's theme, the Scope chip (Tenant and "Admin") and the account
menu, whose sign-out posts to `/admin/sign-out`. `RecruiterPages.render` builds it from `frame()`
with the recruiter navigation. One page never shows both navigations.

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
  URL. Styles go in `static/app.css`, from the tokens in `static/tokens.css`.
- Nothing turns autoescape off: no `|safe`, `{% autoescape false %}` or `Markup()`. Render the
  value escaped.
- Every template compiles, and every template it extends, includes or imports exists, even when no
  route renders it.

## Tests

`tests/test_pages.py` derives its cases from the same walk: every navigation link must open a page
in the recruiter layout, every environment must escape, and the Guest Review page must render
without navigation. A new module's home is covered the moment its pages object exists, unless it
sets `in_nav=False`: its own tests then cover its home.

## Signed-in pages

A module's home declares `SignedInRecruiter` and renders for a visitor who has not signed in;
every other recruiter route declares `RecruiterAuth`. Either one records the Recruiter on the
request, and `RecruiterPages.render` then themes the page and shows the Scope chip and the account
menu with sign-out in the frame. Recruiter pages
send `Cache-Control: no-store` and `Referrer-Policy: same-origin`. Forms carry no hidden nonce: the
sign-in cookie is SameSite=Strict, and `RecruiterAuth` refuses a cookie write from another origin.
See [the identity guide](identity.md#signing-in-from-a-browser).
