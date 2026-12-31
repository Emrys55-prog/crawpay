---
version: alpha
name: CrawPay Dashboard
description: Calm, table-first M-Pesa payments dashboard. Light and dark.
colors:
  primary: "#77571C"
  primary-hover: "#624614"
  on-primary: "#FFFFFF"
  navy: "#0B1220"
  slate: "#15263A"
  gold: "#C9A96A"
  light-gold: "#F5E6B8"
  light:
    background: "#F6F4EF"
    surface: "#FFFFFF"
    surface-alt: "#F8F6F0"
    on-surface: "#17243A"
    muted: "#526074"
    line: "#DED9CC"
    success: "#166534"
    warning: "#92400E"
    danger: "#B42318"
  dark:
    background: "#0B1220"
    surface: "#111E30"
    surface-alt: "#18283B"
    on-surface: "#E6EBF2"
    muted: "#A2AFC1"
    line: "#2B3B50"
    primary: "#E3CB8E"
    on-primary: "#0B1220"
    success: "#4ADE80"
    warning: "#FBBF24"
    danger: "#F87171"
typography:
  money-lg: { fontFamily: Inter, fontSize: 36px, fontWeight: 700, lineHeight: 1.15, fontFeature: '"tnum"' }
  headline: { fontFamily: Inter, fontSize: 24px, fontWeight: 700, lineHeight: 1.3 }
  title: { fontFamily: Inter, fontSize: 17px, fontWeight: 600, lineHeight: 1.4 }
  body: { fontFamily: Inter, fontSize: 15px, fontWeight: 400, lineHeight: 1.55 }
  label: { fontFamily: Inter, fontSize: 13px, fontWeight: 600, lineHeight: 1.4 }
rounded: { sm: 6px, md: 8px, lg: 10px, xl: 14px, full: 999px }
spacing: { xs: 4px, sm: 8px, md: 16px, lg: 24px, xl: 40px, sidebar: 240px, content-max: 1152px }
motion:
  state-change: { duration: 150ms, timingFunction: ease-out }
  panel-enter: { duration: 220ms, timingFunction: "cubic-bezier(0.2, 0, 0, 1)" }
components:
  button-primary: { backgroundColor: "{colors.primary}", textColor: "{colors.on-primary}", rounded: "{rounded.md}" }
  button-primary-hover: { backgroundColor: "{colors.primary-hover}" }
  card: { backgroundColor: "{colors.light.surface}", textColor: "{colors.light.on-surface}", rounded: "{rounded.lg}", padding: "{spacing.lg}" }
  input: { backgroundColor: "{colors.light.surface}", textColor: "{colors.light.on-surface}", rounded: "{rounded.md}" }
---

# CrawPay Dashboard

## Overview

For Kenyan merchants and their staff, who come to find a payment, check it and act. Calm and precise, never flashy. Tables first, charts as summaries. Colour means state. Decisions behind this are in the Phase 9 design doc.

## Colors

Navy and gold are the brand colours. Dark gold is used for actions and links on light surfaces, with light gold on dark surfaces. Success, warning and danger are only for state. Every status shows a word, a symbol and a colour:

| Status | Label | Symbol | Colour |
| --- | --- | --- | --- |
| SUCCESS | Paid | ✓ | success |
| PENDING | Pending | … | warning |
| FAILED | Failed | ✕ | danger |
| CANCELLED | Cancelled | ⊘ | muted |
| TIMEOUT | Timed out | ◷ | muted |

Unknown outcome is shown as "Unknown: do not resend", with warning colour.

## Typography

Inter, stored in the project (needs `font-src 'self'`), falling back to system fonts. Numbers use tabular figures. Amounts are right-aligned in tables.

## Layout

The top-right environment indicator sends out fading green rings for LIVE and orange rings for SANDBOX. The rings respond to hover and stop for reduced motion. Use locally hosted Lucide icons alongside navigation labels. Sign-in uses a split layout with a softly lit, textured pillar and a prominent gold Y. A small CrawPay wordmark sits above the artwork. The checkerboard background fades toward the form and artwork. On phones the artwork sits above the form.

Side menu 240px on desktop, sliding drawer below 800px. Content up to 1152px. Spacing steps of 4, 8, 16, 24 and 40px. Payment detail opens in a side panel, full screen on phones, with its own address. Wide tables scroll inside their own box.

## Elevation & Depth

Borders separate things. A soft shadow is used only for cards, the drawer, the side panel and dialogs.

## Shapes

6px menu items, 8px buttons and inputs, 10px cards, 14px sign-in card and dialogs.

## Motion & Micro-interaction

Short and quiet. Only hover, focus, drawer and panel move. Honour `prefers-reduced-motion`.

## Voice & Content Strategy

Plain, direct English in sentence case. Buttons name the action: "Send prompt", "Export CSV". Say "payment", "client", "organization". Money is `KSh 1,500`. Times are East Africa Time, `30 Dec 2026, 14:05`. Errors say what happened and what to do next. Empty lists say what belongs there and offer the next action.

## Components

- Buttons: one primary per view, others outlined. Destructive actions are outlined in danger and ask first.
- Status label: symbol and word in a pill.
- Figure card: label, amount, change against the period before in words and numbers.
- Table: header row, row links to detail, filters above, page controls below.
- Filters: status and date buttons, the rest under "More".
- Chart: daily bars in your own SVG, with the values also available as a table.
- Every screen has loading, empty, error and no-access states.

## Do's and Don'ts

- Do keep styles in `public/assets/app.css` and scripts in `public/assets`.
- Don't use inline styles or scripts, `innerHTML`, or anything from a CDN.
- Do meet WCAG AA contrast and keep a visible keyboard focus.
- Don't show a control the role or account type can't use.
- Don't show full phone numbers, or any organization data to Super Admin.
- Do check light, dark, phone, admin and view-only before calling a screen done.
