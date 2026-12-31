# TGUpSend — UI/UX, Visual Design & Motion Refinement

> Design audit, moodboard, token architecture, and motion specification for TGUpSend's PySide6 desktop interface.

---

## 1. Initial GUI Audit (Baseline `e97de92`)

Before modifying any UI code, all primary screens and dialogs were captured across **Dark**, **Dark OLED**, and **Light** themes (`/tmp/tgupsend-qa/before/`):
- `main_{dark,dark_oled,light}_{queue,folders,health,recovery}.png`
- `settings_{dark,dark_oled,light}.png`

### Concrete Findings from Visual & Code Audit
1. **Vertical Real-Estate Waste on Main Workspace:**
   - The `Delivery` bar and `File readiness` strip are two separate full-width bordered cards stacked vertically above the tabs, consuming ~115 px of height and pushing the `Job Details` inspector below the fold at 1280×860.
   - Inside the Queue tab, 5 single-line plain text rows (`Encoding`, `Upload`, `sent/failed/paused`, `Volume`, `Estimated time`) stack vertically with flat visual weight instead of a compact, scannable telemetry strip.
2. **Inconsistent Iconography:**
   - Header controls mix raster Fusion `QStyle.SP_*` icons (such as the bright blue `SP_BrowserReload` on `Recheck folders`) with TGUpSend's crisp vector `_StudioIcon` set (`send`, `upload`, `movie`, `folder`, `queue`, `logs`, `settings`, `history`, `info`, `check`).
3. **Unpolished Native Control Chrome:**
   - `QComboBox` displays a dated beveled Fusion drop-down button that clashes with the flat 1 px bordered inputs.
   - `QCheckBox` (e.g., `Include history` in Error Center) has a nearly invisible dark-on-dark unchecked indicator in Dark and Dark OLED themes.
4. **Error Center Hierarchy & Action Clarity:**
   - Table headers are center-aligned instead of left-aligned, reducing scanability.
   - All 6 recovery actions (`Retry`, `Re-encode`, `Reprocess`, `Ignore`, `Verify delivery`, `Copy details`) are rendered as identical full-width equal-weight buttons in a 3×2 grid, giving no visual distinction between primary recovery (`Retry`), secondary/destructive (`Ignore`), and utility (`Copy details`).
5. **Folders Recheck Feedback Gap:**
   - Clicking `Recheck folders` (`btn_rescan` or `btn_folders_rescan`) gives no animated active state on the button, no inline feedback in the Folders workspace indicating whether **new folders were discovered** or **no new folders were found**, and no subtle visual highlight on newly discovered folders.
6. **Theme Refinement Opportunities:**
   - **Light:** `#a2b0bd` dividers look heavy against pure white cards; softening structural borders while keeping text contrast ≥ 7:1 yields a cleaner, calmer native desktop look.
   - **Dark OLED:** Canvas is already `#000000`; refining surface step elevation (`#000000 → #0b0c0e → #141619 → #1e2126`) and crisp 1 px dividers (`#262b30`) eliminates flat black-on-black ambiguity on inputs, checkboxes, and cards.
7. **Absence of Motion Language & Reduced-Motion Support:**
   - Progress bars jump abruptly, banners snap without transition, recheck has no smooth icon rotation, and there is no OS/env `prefers-reduced-motion` gate.

---

## 2. Synthesis of the 10 Design & Motion References

All 10 reference frameworks were inspected and unified into a single coherent direction tailored for a **PySide6 desktop media transfer & encoding utility**:

| Reference | Core Principle Applied in TGUpSend |
| --- | --- |
| **No Slop Design** (`agshinrajabov/no-slop-design`) | Moodboard-first workflow: audit → direction → centralized tokens → component refinement → visual verification. |
| **Design Anti-Slop** (`prathameshagrawal/design-anti-slop`) | Eliminate generic AI SaaS clichés (no neon purple/blue gradients, no glassmorphism, no bloated hero headers, no nested card-in-card fluff). |
| **No Slop UI** (`LeoStehlik/no-slop-ui`) | Operational dashboard discipline: high-contrast scannable tables, 1 px solid borders instead of heavy shadows, compact 4/8/12/16 px spacing rhythm, dense yet breathable telemetry. |
| **Impeccable** (`pbakaus/impeccable`) | Explicit design vocabulary and mandatory visual self-critique pass inspecting real rendered screenshots across themes and states. |
| **UI UX Pro Max** (`nextlevelbuilder/ui-ux-pro-max-skill`) | Accessibility-first UX: keyboard focus rings, clear empty/loading/success/warning/error states, contextual tooltips, safe destructive confirmations, and full `pt_BR`/`en` i18n. |
| **Taste Skill** (`Leonxlnx/taste-skill`) | Intentional art direction: restrained precision-tool aesthetic inspired by mature broadcast/transfer utilities (Transmission, HandBrake, Linear-grade desktop density). |
| **Hallmark** (`Nutlope/hallmark`) | Consistent visual identity across every surface, dialog, and control—one unified icon stroke weight (1.5 px round-cap vector), one radius scale, one color grammar. |
| **AffectUI** (`flohoeller/affectui`) | Crisp, self-contained status/activity feedback components (inline status pills, live activity banners, clear state badges) without external dependencies. |
| **Anthropic Skills** (`anthropics/skills`) | Clean semantic separation between design tokens (`studio.py`), motion primitives (`motion.py`), and business logic (`worker.py`, `engine.py`). |
| **Emil Kowalski Skills** (`emilkowalski/skills`) | Purposeful, fast motion (< 300 ms, typically 140–220 ms), `ease-out` (`QEasingCurve.OutCubic`) for entrances/progress, linear only for continuous spinner loops, non-blocking animations, and strict `prefers-reduced-motion` compliance. |

---

## 3. Moodboard & Visual Direction

### Product Personality
**Precision Desktop Media Utility** — calm, technical, trustworthy, and immediately legible under long-running transfer and FFmpeg encoding workloads.

### Typography
- **Font Family:** Native System UI stack via `QApplication.font()`, preserving OS rendering and HiDPI hinting; monospace fallback (`ui_mono_font`) for technical identifiers/logs/metrics where helpful, and tabular-style clarity for rates, sizes, and ETAs.
- **Scale (relative to 13 pt system body):**
  - Brand (`studioBrand`): 15 pt, weight 600
  - Dialog Heading (`studioHeading`): 20 pt, weight 600
  - Section Title (`studioTitle`): 13.5 pt, weight 600
  - Body: 13 pt, weight 400/500
  - Muted / Secondary (`studioMuted`): 12 pt
  - Micro / Table Headers / Labels (`studioLabel`): 11 pt, weight 600, subtle letter-spacing

### Color Grammar & Three Intentional Themes
- **Semantic Accents:**
  - `primary` / `accent`: Telegram Sky Blue (active upload, focus ring, primary CTA, selected tab)
  - `green` / `encode`: Emerald (FFmpeg encoding progress, healthy/connected, new folders found)
  - `amber`: Warm Amber (paused, retrying, recoverable failure, warning)
  - `coral` / `danger`: Controlled Coral/Crimson (stop, permanent failure, destructive cancel/ignore)
- **Surfaces:**
  - **Dark:** Slate-charcoal canvas (`#111316`), elevated card surface (`#181b20`), inset wells (`#0d0f12`), subtle 1 px borders (`#2c333b`).
  - **Dark OLED:** Pure `#000000` canvas, `#0b0c0e` surface, `#060708` inset, `#141619` raised, `#1e2126` control, crisp `#262b30` dividers — true OLED black with unmistakable depth and high text legibility (`#eef0f3`).
  - **Light:** Cool alabaster canvas (`#f3f5f8`), crisp `#ffffff` cards, `#f7f9fb` inset wells, soft `#d0d8e0` borders, deep ink text (`#16202a`) with high contrast.

### Spacing, Radius & Borders
- **Spacing scale:** `4 / 8 / 12 / 16 / 20 px`.
- **Radii:** `6 px` cards/inputs/buttons, `4 px` badges/progress bars, `999 px` / `10 px` compact status pills.
- **Borders:** Crisp `1 px solid` structural dividers—zero heavy drop shadows, zero glowing outlines, zero decorative gradients.

### Iconography
- 100% unified vector `_StudioIcon` engine (1.5 px round-cap/join strokes, 2× HiDPI pixmaps, theme-reactive), adding `"refresh"`, `"play"`, `"pause"`, `"stop"`, `"alert"`, `"spark"` (or `"plus_folder"`) so every toolbar button, tab, and status pill shares the exact same visual weight.

---

## 4. Motion Language (`tgupsend/gui/motion.py`)

Guided directly by Emil Kowalski's motion principles:
1. **Durations:**
   - `FAST_MS = 140` (micro-feedback, banner reveal/hide, subtle highlight fade)
   - `STANDARD_MS = 200` (progress bar smoothing, panel transitions)
   - `SPINNER_STEP_MS = 33` (~30 FPS smooth 15° rotation increments for recheck icon — light on CPU, silky to the eye)
2. **Curves:**
   - `QEasingCurve.Type.OutCubic` for progress bar interpolation and opacity reveals (fast start, gentle settle).
   - Linear rotation exclusively for the continuous recheck spinner loop.
3. **Reduced Motion (`prefers_reduced_motion()`):**
   - Checks `TGUPSEND_REDUCED_MOTION` env var, Qt `QStyleHints` / desktop settings (`org.gnome.desktop.interface enable-animations`, KDE `AnimationDurationFactor`, Windows/macOS equivalents safely guarded), and optional override.
   - When active: progress bars snap immediately to target value, opacity transitions complete immediately, and the recheck button displays a static clear active indicator/state without continuous spinning.
4. **Lifecycle Safety:**
   - Every `QTimer` and `QPropertyAnimation` is parented to its widget and cleanly stopped on completion, error, reset, and `closeEvent`—zero leaked timers in headless (`QT_QPA_PLATFORM=offscreen`) tests.

---

## 5. Recheck of Folders UX Flow (Integrated)

Transitions are explicit, inline, and never spam system tray toasts:
1. **Idle:** `Recheck folders` (`btn_rescan` + `btn_folders_rescan`) enabled with crisp vector refresh icon.
2. **Rechecking (Active):**
   - Both buttons disable to prevent concurrent clicks, switch label to `Rechecking…` / `Reverificando…`, and animate the rotating vector refresh icon (or static active indicator under reduced motion).
   - An inline banner in the Folders tab transitions cleanly to the `rechecking` state.
3. **Result (Resolved):**
   - Animation stops and resets immediately (angle 0, original icon & label restored, buttons re-enabled) across **all** exit paths (stopped mode, live mode + scan finished, worker error, stop/reset, window close).
   - **New folders found:** Inline banner highlights the exact count (e.g. `Folders rechecked: 2 new folder(s) found` + optional removed/new files summary) in `green` tone, and newly discovered folder cards receive a clear `New` / `Nova` badge + subtle accent border highlight.
   - **No new folders found:** Inline banner states clearly `Folders rechecked: no new folders found` (plus removed count if any) in calm `muted`/`primary` tone.
   - **Error:** Inline banner shows the clear localized error message in `coral` tone and resets cleanly.

---

## 6. Phased Implementation Plan

1. **Commit 1 (this doc):** Audit, moodboard, and design/motion specification (`docs/design-refinement.md`).
2. **Commit 2 (Design System & Motion Foundation):** Refine `tgupsend/gui/studio.py` tokens, themes (Light/Dark/Dark OLED), unified vector icons, styled combobox/checkbox/badge/banner rules; add `tgupsend/gui/motion.py` (`prefers_reduced_motion`, `SmoothProgressBar` / progress smoother, `RotatingIconController`, `fade_in_widget`).
3. **Commit 3 (Recheck Animation & New Folders Feedback):** Complete `engine.py`, `worker.py`, `i18n.py`, and `main_window.py` integration for animated recheck, new-folder discovery in both stopped & live modes, inline folders feedback banner, and new-folder card highlight.
4. **Commit 4 (Main Workspace, Queue & Dialogs Refinement):** Compact telemetry & combined operational strip in `main_window.py`, cleaner queue summary metrics, refined Error Center hierarchy & prominent recovery actions (`recovery.py`), and consistent control/dialog polish across `settings_dialog.py`, `preview.py`, `history.py`, `health.py`.
5. **Commit 5 (Automated Tests):** Comprehensive tests for themes/tokens (including `#000000` OLED), reduced motion, recheck animation lifecycle + new/no-new/error folder states, and UI regressions; full `unittest` suite green.
6. **QA & Impeccable Visual Self-Review:** Capture "after" screenshots across all themes/tabs/dialogs, inspect side-by-side against "before", fix any visual/layout polish issues, and report to 👑 Maestro.
