# Design System: Director Virtual — Studio Workstation

## 1. Visual Theme & Atmosphere
A calibrated, cinema-grading-suite workstation inspired by DaVinci Resolve, Linear, and machined analog film hardware. The atmosphere is quiet, tactile, and focused — dark obsidian surfaces that let storyboard frames, reference sheets, and shot prompts take visual priority without eye strain during long directing sessions.

- **Density:** Daily App Balanced → Cockpit Controlled (6/10) — dense enough to review beats, shots, and MiniMax H3 prompts at a glance, with generous inner padding so data never feels cramped.
- **Variance:** Offset Asymmetric (5/10) — fixed control rail + wide studio canvas on desktop, collapsing cleanly to single-column mobile flow below `768px`.
- **Motion:** Fluid CSS Spring (5/10) — weighted `cubic-bezier(0.32, 0.72, 0, 1)` transitions, tactile button press feedback, and GPU-safe `transform`/`opacity` reveals.

## 2. Color Palette & Roles
One cohesive neutral zinc/obsidian family (no warm/cool gray drift) paired with a **single calibrated Cinema Amber accent** (saturation < 80%, zero AI purple/neon gradients, never pure `#000000`).

### Dark Mode (Default)
- **Obsidian Canvas** (`#09090B`) — Primary viewport background; deep Zinc-950 base with a fixed 2.5% film-grain overlay.
- **Machined Shell** (`#111216`) — Outer bezel surface, sidebar rail, and floating header glass base (`rgba(17, 18, 22, 0.78)`).
- **Elevated Core** (`#16181F`) — Primary card and shot-card inner surfaces, topped with a `1px` specular inner highlight (`rgba(255, 255, 255, 0.06)`).
- **Recessed Well** (`#0D0F14`) — Form inputs, readonly MiniMax H3 prompt inspector, and log terminals.
- **Hairline Structural Border** (`rgba(255, 255, 255, 0.08)`) — Concentric card rims, dividers, and control outlines.
- **Alabaster Ink** (`#F4F4F6`) — Primary headings and active body text.
- **Muted Slate** (`#8B92A0`) — Metadata, labels, timestamps, and secondary descriptions.
- **Cinema Amber (Single Accent)** (`#D99B26`, hover `#E5AB3B`, soft tint `rgba(217, 155, 38, 0.14)`) — Primary CTAs, active project highlight, focus rings, and progress bar.
- **Semantic Status Tokens (restrained, low-glare):**
  - Approved / Ready: `#34D399` on `rgba(16, 185, 129, 0.12)`
  - Stale / Raccord Warning: `#F59E0B` on `rgba(245, 158, 11, 0.12)`
  - Error / Stop Action: `#F87171` on `rgba(239, 68, 68, 0.14)`

### Light Mode (Optional Toggle)
- **Studio Paper** (`#F6F6F4`) — Canvas background.
- **Pure Matte Surface** (`#FFFFFF`) — Elevated inner core.
- **Charcoal Ink** (`#141518`) — Primary typography.
- **Cinema Amber Deep** (`#B47B14`) — Single accessible accent on light surfaces.

## 3. Typography Rules
- **Display & UI:** `Plus Jakarta Sans` (fallback: `-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`) — tight tracking (`-0.025em`) on titles, weight-driven hierarchy (`600`/`700` for headings, `400`/`500` for body), `min 14px` body copy.
- **Monospace:** `JetBrains Mono` (fallback: `ui-monospace, SFMono-Regular, Consolas, monospace`) — mandatory for all shot IDs (`S01-SH001`), durations (`tabular-nums`), frame counts, seeds, MiniMax H3 compiled prompts, and status timers.
- **Eyebrow Labels:** `10px`, uppercase, `letter-spacing: 0.14em`, `Muted Slate` — used above section titles and workflow steps.
- **Banned:** `Inter`, `Roboto`, `Arial`, `Open Sans`, `Helvetica`, and all serif fonts in the studio UI.

## 4. Component Stylings
- **Floating Glass Island Header:** Detached rounded bar (`border-radius: 16px`, `margin: 10px 14px 0`) with `backdrop-filter: blur(18px)` and `1px` specular hairline border. Never glued edge-to-edge without breathing room.
- **Double-Bezel Cards (`.card`, `.shot-card`):** Concentric enclosure look — outer hairline ring (`rgba(255, 255, 255, 0.08)`), subtle recessed outer rim, inner core fill (`#16181F`) with `inset 0 1px 0 rgba(255, 255, 255, 0.06)` top edge light, and `16px` rounded corners.
- **Primary CTAs:** Fully rounded pills (`border-radius: 999px`), Cinema Amber fill (`#D99B26`), dark obsidian ink (`#09090B`) for crisp AAA contrast, tactile `scale(0.98)` on `:active`, and button-in-button circular trailing icon on flagship actions.
- **Secondary / Compact Controls:** Hairline bordered pills/rounded controls (`10px` radius), `40px` minimum height (`44px` on mobile), smooth border brighten on hover.
- **Inputs & Textareas:** Recessed well (`#0D0F14`), label above, clear Cinema Amber focus ring (`0 0 0 3px rgba(217, 155, 38, 0.22)`), `16px` font on mobile to prevent iOS Safari zoom.
- **Fixed Bottom Status Dock:** Persistent floating glass bar anchored at the bottom (`backdrop-filter: blur(18px)`), collapsed by default, with live elapsed monospace timer, progress bar, expandable log drawer, and dedicated high-contrast Stop button during active jobs.
- **Toast Notifications:** Single fixed `popover="manual"` top-layer region positioned directly above the bottom dock so errors and confirmations are visible from any scroll position and over open `<dialog>` modals.
- **Icons:** Ultra-light inline SVGs (`stroke-width="1.5"`, `stroke-linecap="round"`). Zero emojis in UI chrome.

## 5. Layout Principles
- **Desktop (`> 860px`):** Asymmetric 2-column studio shell — `320px` left project/creation rail + `1fr` centered workspace (`max-width: 1120px`) with generous breathing room (`20px–24px` padding).
- **Mobile (`<= 860px`):** Strict single-column collapse (`100%` width, zero horizontal overflow), swipeable `popover="manual"` project drawer with native `scroll-snap`, `44px` minimum touch targets, `min-height: 100dvh` (never `100vh`).
- **Spatial Separation:** Zero overlapping text or controls; every card, prompt block, and media thumbnail occupies its own clean spatial zone.

## 6. Motion & Interaction
- **Spring Curve:** `cubic-bezier(0.32, 0.72, 0, 1)` for all transitions (`240ms`–`500ms`). Never `linear` or generic `ease-in-out`.
- **GPU-Safe Only:** Animate exclusively `transform` and `opacity`. Never animate `top`, `left`, `width`, or `height`.
- **Blur Discipline:** `backdrop-filter` restricted strictly to the fixed/sticky header, bottom dock, and modal backdrops — never applied to scrolling content.
- **Reduced Motion:** Full `@media (prefers-reduced-motion: reduce)` override disabling transitions and entry animations.

## 7. Anti-Patterns (Banned)
- No emojis anywhere in UI chrome or buttons.
- No `Inter`, `Roboto`, `Arial`, or generic serif fonts.
- No pure black (`#000000`) backgrounds.
- No AI purple/blue neon glows or saturated gradient text.
- No harsh opaque drop shadows (`rgba(0,0,0,0.4)` on light backgrounds).
- No `linear` transitions or instant jarring mounts.
- No `100vh` (always `100dvh`) and no horizontal overflow on mobile.
