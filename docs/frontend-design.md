# Frontend design language

[中文](frontend-design.zh-CN.md) · [Documentation index](README.md)

The frontend uses a dense professional terminal language. `/design-preview` is the interactive reference, directly accessible but absent from business navigation. It uses shared controls, fixed sample data and memory-only interactions; refresh resets it. It does not request business APIs or mount the market viewer.

## Foundations

`frontend/src/styles/terminal.css`, loaded once by `pages/_app.tsx`, owns presentation variables for both pages and Portal content. CSS Modules own local layout. All business workspaces and their portals share these colors. Do not add a second styling system, copy token values into pages, or override the palette in a workspace; research retains only its reading density and shape settings.

| Purpose | Variable / value |
|---|---|
| Page / panel / raised surface | `--canvas` #0B1016 / `--panel` #111923 / `--raised` #182330 |
| Decorative border | `--line` #293646 |
| Required control boundary | `--control-line` #63758B |
| Primary / secondary text | `--ink` #E6EDF5 / `--muted` #9AAABD |
| Action / selected emphasis | `--accent` #22D3EE; primary buttons use canvas-colored text |
| Feedback | `--danger`, `--warning`, `--success`, each with its background token |
| Typography | `--font-ui`: system sans; `--font-mono`: technical IDs; tabular numerals |
| Title / section / data / help | Desktop (≥768px): 24 / 16 / 14 / 13px; mobile: 22 / 15 / 13 / 12px |
| Reading | Reports, chat and forms: 15px on desktop, 14px on mobile; reports and chat use line-height 1.7 |
| Controls | 32px data; at least 36px form; at least 44px on mobile |
| Spacing | 4 / 8 / 12 / 16 / 24px |
| Radius | 4px controls; 6px panels and dialogs |
| Motion | 120ms feedback; no card lift, scale or staggered page entrance |

Ordinary text must reach 4.5:1 contrast, focus and necessary control boundaries 3:1. Decorative panel separators may remain subtle. Use text with every status; color is supplementary. Honor reduced motion. Use shadows only for floating surfaces.

## Shared controls

```tsx
import Link from 'next/link';
import { Button, buttonClassName } from '@/components/workspace/Button';
import Badge from '@/components/Badge';

<Button variant="primary" size="form" type="submit" disabled={saving}>Save</Button>
<Button variant="danger" onClick={requestDelete}>Delete</Button>
<Link href="/research" className={buttonClassName('ghost')}>Research</Link>
<Badge tone="neutral">Completed</Badge>
```

Localize labels through the existing i18n structure. Button variants are `primary`, `secondary`, `ghost`, `danger`; sizes are `compact`, `form`. Native attributes and `ref` pass through. Specify `type="submit"` for form submission; the shared default is `button`. Links remain links. `Badge` accepts `neutral`, `info`, `success`, `warning`, `danger`; business modules explicitly choose their mapping.

Use `SelectControl` for short enumerations, `SearchableSelect` for entities, `WorkspaceDialog` for forms/details, and `WorkspaceConfirmDialog` or `useWorkspaceConfirm` for confirmation. Empty select values are internally represented for Radix and returned unchanged to callers. Dialogs trap focus, close on Escape, restore trigger focus and page scrolling, and become full-screen on phones. `initialFocusRef` can target the first form field. Keep existing validation messages, cancel paths and submit boundaries.

Strategy entity selectors use the category accent from `getStrategyCategoryPresentation()`: active options and the selected field retain that color through their border and subtle background. Labels, descriptions and version numbers wrap within the available width, including long identifiers on phones. Chevron and selection marks keep their own space; color supplements the visible name and check mark.

The application root provides Radix `TooltipProvider` for shared metric hints, including the backtest page. Keep that provider when changing global wrappers.

`MetricCard`, `DenseDataTable`, `WorkspacePrimitives`, and `Terminal.module.css` cover metrics, tables, tabs, filters and feedback. Do not add pagination on top of a server-paginated result. Do not imply global sorting when only one server page can be sorted. Preserve the existing 200-row virtualization threshold and server/client pagination contracts.

## Status and density

Running/queued and enabled states use informational emphasis; completed runs and closed lifecycles are neutral. Failure and destructive actions use danger. Missing/partial evidence uses warning; available evidence is a factual label, not a performance endorsement. Success is for successful operation feedback. Strategy categories retain their existing colors as small dots or labels, never full-card backgrounds. Strategy-library name cells additionally use a subtle radial gradient from the upper-left corner, starting at 28% category-color opacity and fading to transparent within that cell; hover keeps the gradient, and other columns retain their ordinary background.

Use compact rows for research projects/topics, strategy and backtest tables, signal choices and portfolio lists. Preserve full descriptions in previews/details. Reports and AI discussion use reading density; forms retain input space and explanatory text. Keep independent research stage, execution status, lifecycle and evidence labels.

## Pages, overlays and charts

Arrange pages as heading/actions, context or filters, main content, pagination. Keep navigation groups and saved collapse preferences. The sidebar defaults to 188px on wide screens, 72px at medium widths (768–1279px), with a mobile drawer below 768px. An expanded research conversation sidebar uses 200px at 768–959px and restores the saved width from 960px. Long names wrap; tables scroll only inside their own focusable container. Avoid nested decorative panels and a second page-wide horizontal scrollbar.

Strategy overview and paper trading stack below 880px of available content width. Below 720px, strategy events and payloads also stack. Mobile pages reserve space at the bottom for the market button. At heights up to 600px the mobile header scrolls away while workspace tabs stay accessible. Research conversations can scroll to the composer. At viewport heights up to 480px, dialogs scroll as a single panel.

Manual collapse on wide screens uses the same 72px icon rail as medium screens, and the main content follows its actual width. Hide navigation labels and center icons while preserving accessible link names and group separators. Navigation links and the collapse control use inline hover/focus feedback without floating tooltip cards, while retaining accessible names. Expanded navigation shows two language choices; the icon rail shows one language toggle. Medium screens hide the desktop collapse control without changing the saved preference; returning to a wide screen restores it. Short windows scroll the navigation separately, keeping language and market controls accessible. The mobile drawer retains full navigation labels regardless of the desktop preference.

On wide screens (≥1280px), drag the expanded sidebar’s right edge to resize it from 188–360px. The main content and market window follow the width. Changes persist locally across reloads and navigation; collapsing or switching to a smaller screen preserves the expanded width. Double-click the edge to reset to 188px. Focus the separator with Tab and use Left/Right to adjust by 8px, or Home/End for the minimum/maximum. The handle is hidden while collapsed and on smaller screens.

Layer tokens order navigation, floating tools, research drawers, dialogs, confirmation and popups/notices. Portal content inherits root tokens. Do not put a widget above a modal. Keep modal focus away from the background.

`charts/chartTheme.ts` resolves root CSS variables from the chart container before passing colors to Canvas. Layout, grid, axes and crosshair labels share UI tokens; overlay text uses chart layout options. Charts and their legends share the semantic palette below across Backtests, Paper Trading, signals and stock candles. SVG charts use the same CSS variables. Strategy categories retain their identities in `getStrategyCategoryPresentation()`; category accents are separate from trading direction. Dynamic coordinates, widths, progress and semantic color parameters may use inline styles. Preserve zoom, hover, markers, resize, drag and instance cleanup; a style change must not refetch data or change financial calculations.

| Chart meaning | Root variable / value |
|---|---|
| Strategy equity | `--chart-equity` #2DD4BF |
| First / second benchmark | `--chart-benchmark-1` #60A5FA / `--chart-benchmark-2` #FB923C |
| Buy / sell fill and up / down candle | `--chart-buy` #34D399 / `--chart-sell` #FB7185 |
| Buy / sell signal | `--chart-buy-signal` #38BDF8 / `--chart-sell-signal` #FBBF24 |
| Flat candle | `--chart-flat` #FBBF24 |
| Stop / target | `--chart-stop` #E879F9 / `--chart-target` #A78BFA |

The backtest equity curve and candlestick charts in trade lifecycles, signal reports and the floating Stock Candles window start in page-scroll mode. With the pointer over a chart, use the wheel, scroll the trackpad vertically or swipe up or down with one finger to scroll the enclosing page or panel. Click or tap the plot to highlight its border and enable wheel zoom, drag to pan and pinch to zoom. In candlestick charts, a first click on a trade marker or support/resistance zone also opens its details. The equity curve’s explicit zoom and reset buttons remain available before selection.

Only one chart is selected at a time. To select it with the keyboard, press Tab to focus the chart, then Enter or Space. Click or tap outside the chart, move keyboard focus outside it, press Esc, or let the browser window lose focus to resume page scrolling. The chart keeps its visible time range. Selecting another chart transfers the highlight to it.

Changing a lifecycle chart’s pre-entry or post-exit range, selecting 60, 120 or 250 trading days in a signal report, or loading a new date range in Stock Candles fits both axes to the new candles once they are ready. Updates within the same range, including loading earlier bars in a signal report, preserve your manual zoom.

The homepage and allocation entry retain redirects. `/404` shares the application shell. The market viewer, notifications, tooltips and back-to-top control share the same language.

## Workspace tabs and available space

Business pages show an application tab strip to the right of the sidebar: 36px on desktop and at least 44px on mobile. Overflow scrolls horizontally on one line, keeping the active tab visible. Click a tab to activate it or × to close it. With a tab focused, use Left/Right, Home/End to switch and Delete to close. Ctrl/Cmd-click, middle-click and the browser's open-in-new-tab action retain their native behavior.

Navigation and detail links open the matching tab or activate an existing one. Strategy viewing and editing are separate; different research topics, backtests and new forms with different source parameters can coexist. Filters, pagination and research plan/experiment/result panels remain within their original tab. Successful creation converts the form tab to its object page; a research draft and its subsequent topic share a conversation tab. The address bar follows the active tab, and direct links and browser Back/Forward remain supported.

Visited pages retain inputs, filters, pagination, charts and scroll positions while switching tabs. Unsaved edits display a dot and require confirmation before closing. Closing the active tab selects its right neighbor, then its left; closing the last tab returns to the research landing page. The tab list, titles, addresses and order are stored only in the current browser tab's `sessionStorage`. Reload initially loads the active page; other pages load when first activated. Reload recovery for forms uses their existing draft support; not every unsent input is persisted across reloads.

Hidden tabs pause polling and research event connections, refreshing and reconnecting when activated. Submitted research, AI and backtest tasks continue on the backend; closing a tab does not cancel them. Completion in a background tab cannot take focus. Overlays do not leak into other tabs; switching closes temporary overlays while retaining edits. DOM identifiers and route parameters are scoped to each tab. Tab navigation does not approve work, submit orders or perform other business writes.

Main content uses 12px desktop and 8px mobile outer spacing, preserving mobile safe areas and space needed by the market launcher. Data panels, tables and charts use the available width; ordinary lists and details scroll naturally. Conversations fill the remaining height below the tab strip and header, with a 760px prose reading limit. The research landing page no longer caps its outer container at 960px and uses 16px top spacing. Sidebar collapse, 188–360px resizing, default widths and saved preferences remain unchanged.

`workspace-tabs.browser.cjs` intercepts API calls to verify independent research, backtest and editor state, routing, close confirmation, lazy reload recovery, background reads and responsive layouts. Tab model unit tests cover object identities, source parameters, internal URL validation, restore deduplication and neighbor selection on close.

### Project tree, recent conversations and material filters

New conversation starts independently. Expand or collapse each project separately. Use its + to start a conversation in that project or its management link to open the overview. Locate current moves focus within the sidebar and keeps the editor and workspace tabs intact. Independent conversations support discussion, topic creation, approval, experiments and conclusions. Move to project works before or after topic creation and lists active projects. Continue research keeps the original tab and opens a new independent conversation or a new conversation in the same project. It references the available conclusion and requires separate computation approval.

Project `navigation_title` is a read-only navigation projection: a short sentence from the latest valid project summary, visible formal conclusion or valid research proposal, falling back to the goal or name. Each project/source reads only its newest candidate rather than scanning history for replacements; invalid candidates fall back to other sources. Titles do not rename projects or trigger AI calls, queues or schema changes. Rows show the formal name, with the available summary in the accessible name and tooltip.

Workspace tabs use 180–280px desktop and 160–240px mobile widths, retaining horizontal scrolling and automatic visibility of the selected tab. Research drafts and topics use six views in the main area. The material picker opens from chat and closes when another research view is selected.

Add context includes an expandable list of all attached materials with direct removal, including uploaded files and historical revisions. Result rows can also remove current references; newer revisions still require an explicit Update reference. More filters offers strategy category, added status, exact version and creation dates where applicable. Dates use the browser's local calendar and send a timezone-aware UTC start and exclusive start of the following end date. Documents use the current revision's creation time, backtests use task creation, and statistical reports use result completion time; historical-version search is not expanded. Filtering and visibility checks precede pagination and determine the matching total. Search is debounced; returning from preview retains filters, pagination and position.

## Research conversation layout

The shared research home/new entry uses the full available content width. The composer and recent projects expand together, while explanatory prose retains a readable measure.

The research workspace is an explicit exception to the standard page sequence and medium-width icon navigation. `ResearchWorkspace` uses the shared `AppShell` conversation mode: projects and research in the left navigation, and Research chat, Purpose and objects, Plan, Experiments, Results or Activity in the main area. `/research` and `/research/new` share one idea-first entry; users do not choose a research type before speaking. The first send saves the discussion and its membership. AI may create the topic when its purpose and objects are clear; experiment approval, engineering approval and adoption remain separate human actions.

The research area and its portals inherit the same root colors as strategy, backtest, signal and Paper workspaces. Cyan marks primary actions and focus; neutral, warning, danger and success retain the shared status meanings. `ResearchAppearance` keeps only reading density and shape settings: controls use 8px radii, panels use 12px, and conversation text is 15px on desktop and 16px on mobile, with 1.7 line-height.

Research navigation defaults to 240px only without a saved width. Saved width and collapse preferences take precedence; the resize range remains 188–360px, and double-click or Home restores this workspace’s default. At 1440px, 1024px and 390px, the selected view uses the available main width. Conversation text stays within 760px. Keep chat mounted across view and breakpoint changes, and do not force history readers to the bottom.

Use the server's intake identity for the stable conversation, even after its topic moves to another project. Show the current project for navigation, membership and follow-up research; never rebuild a conversation scope from the topic's new project. The original discussion and subsequent topic turns form one scoped history without unrelated project messages. Show algorithm types, saved configurations/versions and source backtests distinctly. Comparison results expose shared conditions and reference deltas; signal results distinguish exploratory/confirmation samples, pointwise intervals and corrected significance. Topic summaries carry study metadata; load the latest saved report by default and older reports when expanded. Cache each loaded report for the open view and retry failed reads locally without removing other reports or the conversation. All-event descriptive statistics include repeated events with valid labels and remain separate from the deduplicated inference count, confidence intervals and p-values. Expanding descriptions reads the verified whole-report summary, not aggregates of the current event page. Event details remain on-demand and use the server pagination cursor.

The `research-start`, `research-workspace`, `research-projects`, `research-sources`, `research-guide` and study-result browser fixtures cover this exception separately from the general application-shell tests. Keep bilingual 1440/1024/390px checks, keyboard drawer behavior, automatic handoff, input preservation and zero unintended approvals.

### Reading and input components

Home and new research share the composer, three examples and at most five recent projects in server activity order. Model, reasoning, account readiness and timeout summary stay compact and visible; Settings retains sign-in, timeout and explicit saving. Unsaved or unavailable configuration blocks sending without losing input. Project objective, topics and on-demand summary follow reading order; edit and archive live in project settings.

`ResearchMarkdown` uses react-markdown 10 and remark-gfm 4 for AI replies, conclusions and project summaries; user messages remain plain text. It supports lists, quotes, tables, code and copying, with local horizontal scrolling for tables/code. Raw HTML, dangerous URLs and remote image loading are disabled; image alt text and unknown `quant://` references remain readable. Recognized evidence maps to existing routes using the current topic context without changing saved messages.

The composer grows to about six lines, then scrolls internally. Enter adds a newline; Ctrl/Cmd+Enter sends, except during IME composition. Stop AI reply is visible during generation; automatic progression pause and driver switching live in Research actions, with direct resume while paused. Approval keeps revision, budget and explicit approval in its sticky footer. Conclusions precede statistics and evidence. Server guidance remains authoritative for stages and primary actions.

## Validation and maintenance

From the repository root:

```bash
npm --prefix frontend test
npm --prefix frontend run lint
cd frontend
NEXT_DIST_DIR=.next-terminal-validation npm run build
NEXT_DIST_DIR=.next-terminal-validation npm run start -- --port 3100
```

In a second terminal from the repository root, with an existing Playwright runtime available through `NODE_PATH` when not locally installed:

```bash
QUANT_UI_TEST_URL=http://localhost:3100 npm --prefix frontend run test:browser
```

`terminal-routes.browser.cjs` derives its inventory from Pages Router source files and requires a fixture for each dynamic route. It resizes each page in both languages to 1440×1000, 1024×700, 390×1000, 320×568 and 667×375 and checks that the research composer is reachable. It stores results and screenshots under `/tmp/quant-terminal-ui-qa` by default (`QUANT_UI_TEST_OUTPUT` overrides the output). `routes.json` and `routes.md` include resolved redirects, overflow and console/request failures. For the route and sidebar suites, set `QUANT_UI_BROWSER=msedge` to run with Edge instead of the default Chrome. Strategy-table, sample, research, report and interaction suites retain behavioral coverage. All acceptance API traffic is intercepted; never use real approvals, computation, retry, deletion, automation or broker submission to test appearance.

`app-shell.browser.cjs` covers Chinese/English sidebar dragging, width limits, keyboard adjustment, double-click reset, persisted width, market-window alignment, expansion, collapse persistence, 1280/1279px and 768/767px boundaries, short-window scrolling, and the mobile drawer at 390px. It checks content alignment, centered icons, language controls, accessible link names, and restored page scrolling.

Review loaded, empty, loading, refreshing, failed and partial-data states; keyboard navigation, focus/scroll restoration, long text, mobile targets and contrast. The report stays paginated and on demand. Presentation changes do not authorize database writes, research execution or orders. Research workflow and API changes follow the separate research and operations guides; do not treat a visual rollback as permission to alter data.

### Context and artifact surfaces

Research composers share a scoped context picker, upload/drop/paste handling, and removable reference chips. `@` opens the same object search. Show parsing/vision readiness and exact revisions before sending. Reference previews and artifact editors use the materials panel or its mobile dialog. Keep chat and editor buffers mounted when navigating between materials. Historical cards open fixed revisions. Manual saves are explicit, and conflict errors preserve unsaved text. Markdown/code use source editors rather than executable previews; tables use typed cells without spreadsheet calculation. Controls, errors and empty states are bilingual and keyboard reachable.

The Add context picker uses the root palette and shared input, `SelectControl` and `Button` components. Keep search, all material categories and upload in one toolbar, with one compact upload/staging hint. Results are compact rows with a name, type label, exact version when available and at most two lines of description. Omit raw JSON, internal IDs and repetitive normal-state labels; retain unavailable-source and failure reasons. Strategy labels and attached-reference chips use the name and accent from `getStrategyCategoryPresentation()` as text, a small dot and a subtle label background; rows keep the shared panel background. Unknown types use a neutral label, and color never replaces the name.

Adding keeps the picker, query, page and scroll position. The exact selected reference/version shows Added and cannot send another add request; a different revision of the same object shows Update reference and uses the existing replacement behavior. Preview is a separate action for added materials; returning restores the list position. Failed writes keep the list and error visible without claiming success. Keep wide-screen details, narrow-screen drawers, Escape, focus restoration and mobile touch targets. Use the server's bounded, nullable `ContextItem.strategy_type`, `version` and `description` display fields; never extract them from the potentially truncated summary or guess missing values. These fields do not change reference identity or evidence permissions. See [conversation context](research-experiments.md#conversation-context-and-editable-artifacts) for limits and persistence.

### Research navigation and detail loading

- Project branches load on demand. Each conversation uses one row with an ellipsized title, status dot and status text. Focus or hover for the full title. Details show “Topic created by Codex” only for a recorded promotion turn.
- Recent conversations stores up to 20 unique entry IDs in this browser’s `localStorage` under `quant-trading-system.recent-conversations`, in last-opened order. Clearing it leaves history available in All conversations. Background completion, hover, hidden tabs and reloads do not promote entries.
- Filter All conversations by project, independent conversations and status. Search matches project names, titles, research questions and visible user and assistant messages. Message matches include excerpts. Branches and search results use descending activity time. A discussion promoted to a topic appears once.
- Archived projects and conversations are hidden by default. Use Archived projects to manage or restore them and Include archived to search history. Opening archived material keeps it out of Recent conversations. Dialogs support keyboard access, Escape and focus restoration.
- Bootstrap reads lightweight state; stages load on demand. Switching tabs and responsive layout changes preserve revision input. Initial failures end loading and offer retry; refresh failures preserve previous data.

Intake URLs and membership are separate. Drafts retain the original `/research/projects/[projectId]?draft_id=…` route and topics use `/research/[topicId]`. Both reuse the same workspace tab. Project branches, global search and recent entries share the [conversation query](research-operations.md#conversation-query-and-membership-upgrade).

Sidebar research entries and open research workspace tabs share status dots: green for concluded/adopted; the platform blue accent for replying/running/analyzing/verifying; yellow for every other known status, including cancellation. Unknown states have no dot. Hover and accessible names retain the exact localized status. Tab status is memory-only and uses existing reads; hidden tabs keep their last known status without polling, and unloaded restored tabs have no dot. Unsaved markers remain independent.
