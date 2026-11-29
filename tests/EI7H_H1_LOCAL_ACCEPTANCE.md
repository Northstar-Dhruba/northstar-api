# EI-7H H1 — local integrated acceptance: procedure and browser checklist

Scope: register section 17.10 (EI7-CF7-9) and design section 27.9. Development machine only.
Nothing here proves Caddy routing, basic authentication, read-only container mounts,
operational provisioning, deployment restart, rollback or recovery (D1, V1, EI7E-D05).
The engineering acceptance record is EI-7H H2 (northstar-docs).

## 1. Automated process-level acceptance (runs with the normal suite and in Linux CI)

```
uv run pytest tests/test_ei7h_local_integrated_acceptance.py
```

It starts the installed `northstar-equity-operator` and `northstar-equity-api` console scripts as
separate processes, on disposable files in pytest temporary directories, on a free 127.0.0.1
port, and sends real HTTP over loopback. No browser, no Web server and no fixed port are used.

Two of its 19 tests use worlds from the accepted Infrastructure fixture chain, run from the sibling
`northstar-infrastructure` checkout:

- `test_h1_n21_…` (EI7-N21): a live writer process records a second issuance, then a later
  declaration and a lifecycle event. Each step is released through explicit stdin/stdout barriers,
  never by timing. Between steps, one E1 process that is never restarted shows that every earlier
  watermark answers exactly as before apart from the current position N. It also shows that a
  detail read after the list differs only by the appended event, and that a fresh E1 gives the
  same bytes. This proves prefix stability, not atomicity.
- `test_h1_n11_…` (EI7-N11, `LIFECYCLE_HISTORY_INVALID`): the accepted Infrastructure N11 lifecycle
  construction, verbatim (`test_n11_corrupt_required_authority_fails_the_whole_detail[lifecycle]`).
  The detail fails with 500, not retryable, with identical bytes on repeated reads and no partial
  detail. The other issuances, both lists and the research view still answer, and the file is
  never repaired.

## 2. Real Web and browser run (manual, deliberately invoked)

Prerequisites: `northstar-web` with its existing `node_modules` (nothing installed); ports
8001 and 5173 free (the Vite proxy forwards `/equity/` to `127.0.0.1:8001`, unchanged).

PowerShell, from `C:\Code\Private\Northstar`:

```powershell
# 1. Build the journey into a new, disposable folder. NORTHSTAR_EQUITY_SQLITE_PATH must be unset
#    here: the operator refuses the database a configured E1 serves.
Remove-Item Env:NORTHSTAR_EQUITY_SQLITE_PATH -ErrorAction SilentlyContinue
New-Item -ItemType Directory C:\dev\ei7h-h1 | Out-Null
.\northstar-api\.venv\Scripts\northstar-equity-operator.exe journey build --database C:\dev\ei7h-h1\journey.sqlite3

# 2. In a second terminal: serve it with E1 on loopback (the only setting is the database).
$env:NORTHSTAR_EQUITY_SQLITE_PATH = "C:\dev\ei7h-h1\journey.sqlite3"
.\northstar-api\.venv\Scripts\northstar-equity-api.exe --host 127.0.0.1 --port 8001

# 3. In a third terminal: the existing Web development server.
cd northstar-web; npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open `http://127.0.0.1:5173/#/equity`. Stop every process with Ctrl+C afterwards. The folder
holds only `journey.sqlite3` and its `journey.sqlite3.equity-operator.lock` rendezvous file
(empty, never deleted by the operator); delete the folder when finished.

Fixed identities: issuance `eiris1-sha256:450d39807bbc6075f5bf9803c97c9e9524aa5fd6946b33d1b571b7e208cdb2b7`;
strategy segment `ZWk3Zy1zeW50aGV0aWMtam91cm5leS1vcmItdndhcC12b2x1bWU`
(`ei7g-synthetic-journey-orb-vwap-volume`). For the REJECTED world, build T1's world
(`equity_t1_fixtures.build_rejected_world`) and point E1 at its `rejected.sqlite3`
(research `#/equity/research/ZWkzYy1zcWxpdGUtb3JiLXZ3YXAtdm9sdW1l/NSE/M&M/2026-08-12`).

## 3. Checklist

Record for each run: date and time, browser and version, viewport (CSS pixels, from
`window.innerWidth`), API and Web commit SHAs, world, result (PASS / FAIL / NOT EXECUTED).

Result column: the 2026-11-30 H1 run by Claude Code. "Headless" means Google Chrome 158.0.8127.37
`--headless=new`, loading each deep link fresh and recording a screenshot and the rendered DOM;
it cannot click, type, go back or forward, or use a screen reader. Headless Chrome clamps the
layout viewport to at least 504 CSS px, so phone widths (390 px) need DevTools device emulation by
a person.

| # | Step | Expected | 2026-11-30 result |
| --- | --- | --- | --- |
| W01 | `/equity/health` and two data routes through `:5173` | Byte-identical to `:8001` | PASS (HTTP, not browser) |
| W02 | `#/equity` | Chooser; banner **Synthetic evidence · MODELED issuance · Not a trade, order or fill**; "Equity read dependency: readable" | PASS (headless, 1348 and 504 px) |
| W03 | `#/equity/sessions/NSE/2026-08-19` | W 3; both N 3; declared through 09:44:00 IST with UTC; one MODELED, not actionable issuance; "Covered by the declaration" | PASS (headless, 1348 px) |
| W04 | `…/2026-08-19?watermark=2` | "at watermark 2"; **Load latest**; declared view covers nothing; recorded row "Not covered by the declaration" | PASS (headless, 1348 px) |
| W05 | Detail deep link | Levels 252.25–253.5, stop 249, target 262.5; **Entry activated (modeled)** ACTIVE; IST with UTC; evidence panels | PASS (headless, 1348 and 504 px) |
| W06 | Research deep link (journey) | NO_SIGNAL with its reason, CANDIDATE, REPEAT_QUALIFYING; "a candidate is a research result, not a recommendation" | PASS (headless, 1348 px) |
| W07 | T1 research | Two REJECTED entries with stored reasons; NOT_QUERYABLE; NOT_RECORDED | PASS (headless, 1348 px) |
| W08 | Unknown strategy research | UNKNOWN; "This is not a no-signal result" | PASS (headless) |
| W09 | Unknown issuance / watermark 9 / unmatched link | ISSUANCE_NOT_FOUND; WATERMARK_AHEAD with Load latest; "not recognized. Nothing was requested." | PASS (headless) |
| W10 | Test-built worlds (session W4, terminal, quiet, incomplete, missing snapshot, crowded, non-SYNTHETIC, corrupt, missing file, unconfigured) | N07 coverage false; CLOSED_TARGET modeled; RECORDED, no events; INCOMPLETE_EVIDENCE · UNRESOLVED; panel EVIDENCE_NOT_FOUND with timeline kept; DISCOVERY_LIMIT_EXCEEDED; EVIDENCE_CLASS_UNSUPPORTED; PERSISTED_AUTHORITY_INVALID; DEPENDENCY_UNAVAILABLE **with Retry**; EQUITY_NOT_CONFIGURED without Retry | PASS (headless) |
| W11 | E1 stopped | Vite answers 502 with no body; "unexpected response", no Retry (section 26.7) | PASS (headless) |
| W12 | No action controls | No trade, order, broker or write control in any Equity view | PASS (rendered DOM, every page) |
| W13 | `/` and `#futures` | Legacy and Futures views still render (Futures API not running: "Futures dashboard unavailable." with Retry) | PASS (headless) |
| W14 | Click a session row → detail → research → back → forward; refresh on each | Each URL survives refresh, back and forward | PASS (CDP, see below) |
| W15 | Manual research lookup: type `tcs` | Sent as typed; E1 answers 422 `UNSUPPORTED_SCOPE`; input not echoed | PASS (CDP, see below) |
| W16 | Retry on DEPENDENCY_UNAVAILABLE keeps the scope | Same view re-requested | PASS (CDP, see below) |
| W17 | Keyboard-only navigation; screen reader | All links and buttons reachable; landmarks announced | Keyboard PASS (CDP). Screen reader NOT EXECUTED (section 5) |
| W18 | Phone width, 390 × 844 CSS px (DevTools device toolbar) | No page-level horizontal overflow; banner and key facts visible | PASS by CDP device emulation (see below). Physical device NOT EXECUTED (section 5) |

### 3.1 Continuation run, 2026-11-30 (after WEB-H1-01 was merged)

**Commits:**
- API: `dcb07a0`, plus this branch's uncommitted H1 files.
- Web: `1800537`, which merges northstar-web #12.

**Browser:** Google Chrome 158.0.8127.37 `--headless=new`, driven over the Chrome DevTools
Protocol (CDP) by a scratchpad script with a standard-library WebSocket client. Nothing was
installed, and the script is not in any repository.

**Input:** trusted browser input events dispatched by CDP:
- `Input.dispatchMouseEvent` for clicks;
- `Input.dispatchKeyEvent` for Tab, Enter, Ctrl+A and digits;
- `Input.insertText` for typing;
- `Input.dispatchTouchEvent` for swipes;
- `Page.navigateToHistoryEntry` for Back and Forward, which is the browser's own history navigation;
- `Page.reload` for refresh.

This is not a person, not a physical device and not a screen reader.

**World:** a fresh journey database built by the operator, served by E1 on 8001, with the
unchanged Vite proxy on 5173.

| # | Action actually performed | Observed |
| --- | --- | --- |
| W14 | Open the session at `?watermark=2`. Click **Detail** in the recorded row, then **Open research for this strategy, listing and date**. Back, Back, Forward, Forward. Reload the research, detail and session-at-W=2 URLs | Each step lands on the expected hash and content. Back returns to `…?watermark=2` showing "at watermark 2" (N15). Each reload keeps its URL and content. The detail shows "not pinned to the session watermark" |
| N15 | Open `?watermark=9`, then click **Load latest** | `WATERMARK_AHEAD` with **Load latest** and no Retry. The click loads the latest session; the hash no longer carries `watermark=9` |
| W15 | On `#/equity`, type the strategy `ei7g-synthetic-journey-orb-vwap-volume`, symbol `tcs` and date 19-08-2026 (this machine's day-month-year field order), then click **Look up research**. Replace the symbol with `TCS` (Ctrl+A, type) and press Enter | First request: `/equity/research/ZWk3…/NSE/tcs/2026-08-19`, answered 422. Shown: "The request is malformed or outside the scope. Code UNSUPPORTED_SCOPE"; `tcs` is not echoed; no Retry; the hash stays `#/equity`. Second request: `…/NSE/TCS/2026-08-19`, answered 200, with a canonical shareable link |
| W16 | Restart E1 with its setting pointing at an absent file. Open the session at `?watermark=2`. Copy the journey database to that path, then click **Retry** | Before: 503 `DEPENDENCY_UNAVAILABLE` with **Retry**, and the absent folder is not created. After the click: both reads re-requested with `?watermark=2`, both answered 200, and the page shows "at watermark 2" |
| W17 | From a fresh load, press Tab repeatedly on the session, detail and chooser pages. On the session page, Tab to the first table **Detail** link and press Enter. Read the accessibility tree (`Accessibility.getFullAXTree`) | Every link, button and input is reached (session 10 of 10, detail 22 of 22, chooser 10 of 10). Enter opens the detail. The tree shows banner, main, two named navigations, named regions and named tables, with no unnamed link, button, text box or table. The accessibility tree is supporting evidence only, not a screen-reader check |
| W18 | `Emulation.setDeviceMetricsOverride` at 390 × 844, DPR 3, mobile, plus touch emulation (DevTools' device-toolbar mechanism). Open the session, session at W=2, research, detail, chooser and `WATERMARK_AHEAD` pages. Swipe each first table left with touch events | `innerWidth` 390, `scrollWidth` = `clientWidth` = 390 on all six. Banner shown; W and "Declaration at W" shown on the session pages; evidence class shown on research. Each table keeps all its columns (7, 8, 8, 3). The swipe scrolls the table 257–260 px inside its wrapper while the page's `scrollX` stays 0 |

**Not a defect (W16):** after E1 was swapped underneath a running page, the
health line still read "readable" while the session showed `DEPENDENCY_UNAVAILABLE`. This is by
design: health is requested once when Equity Intraday opens, never polled (EI7-CF6-9). An
independent failure need not clear an unrelated section (register section 16).

**Layout (WEB-H1-01 revalidation):** measured over the same stack, in same-origin iframes of exactly
1348, 768, 504 and 390 CSS px. Fifteen views were measured: session, session at W=2, research, T1
REJECTED research, detail, not-found, `WATERMARK_AHEAD`, unmatched link, unknown research, E1
stopped, chooser, legacy and Futures. Every one, at every width, has `scrollWidth` equal to
`clientWidth` and no element past the viewport. Wide tables scroll inside `.equity-table-wrap`
(for example, research 312 of 913 px at 390) with every column present.

## 4. Defect found

**WEB-H1-01 (northstar-web, F2–F4; moderate).** At a 504 CSS px viewport the session and
research views overflow the page horizontally: the session facts card's "Recording watermark
(W)" and "Declaration at W" columns and the research "Evidence class" fact are pushed off-screen.
Cause: `.equity-view` is a CSS grid whose items keep `min-width: auto`, so the `min-width: 640px`
tables inside `.equity-table-wrap` widen the whole grid track instead of scrolling inside their
wrapper. Possible fix (northstar-web, separately authorized): let the grid items shrink, for
example `.equity-view > * { min-width: 0; }` or `grid-template-columns: minmax(0, 1fr)`.
Not fixed in H1.

**Resolved.** Fixed by `grid-template-columns: minmax(0, 1fr)` on `.equity-view`, with structural
tests in `src/equity/ui/layout.test.tsx`. Merged as northstar-web #12 (`1800537`). It was
revalidated in section 3.1 at 1348, 768, 504 and 390 CSS px, and under 390 × 844 device emulation.

## 5. Owner checks that remain manual

Record each one as PASS, FAIL or NOT EXECUTED. Include the date, the device or assistive
technology and its version, the Web and API commits, and the evidence named below. Use the setup
in section 2 with the journey world.

### 5.1 Screen reader (W17, EI7-N19)

**Tools:** Windows Narrator (Ctrl+Win+Enter) or NVDA, with Chrome or Edge at 100% zoom.

**Steps:**
1. Open `#/equity`.
2. Move by landmarks (NVDA `D`; Narrator Caps+Space, then landmarks) and by headings (`H`).
3. Open the session `#/equity/sessions/NSE/2026-08-19`, move into each table (`T`), and read a row.
4. Open the detail through the row's **Detail** link.
5. Open `?watermark=9` and listen to the alert.

**Expected:**
- the landmarks banner, main and navigation "Northstar views", "Equity Intraday" are announced;
- the headings are announced in order;
- the tables are announced by name ("Recorded issuances, in recording sequence"), with column
  headers read with cells;
- the banner text is read as "Synthetic evidence · MODELED issuance · Not a trade, order or fill";
- times are read in IST with their UTC line;
- the `WATERMARK_AHEAD` text and **Load latest** are announced, with no Retry.

**Evidence:** a short note per page, plus the screen reader's speech-viewer log or a recording.

**Verdict:** PASS only if every expectation holds; FAIL with the step and what was heard.

### 5.2 Physical phone (W18)

**Setup:** start Vite with `--host` bound to the development machine's LAN address. This is
deliberately temporary, on a trusted network only; stop it afterwards. Open the deep links of
section 2 in the phone's browser.

**Expected:**
- no sideways page scroll;
- the banner, W, "Declaration at W" and the evidence class are visible;
- each table swipes sideways inside its card.

**Evidence:** screenshots with the device model and browser version. If exposing Vite on the LAN
is not acceptable, mark NOT EXECUTED; the CDP device emulation in section 3.1 stands as the
emulation evidence.

### 5.3 Optional human repeat of W14–W16

A person repeating section 3.1's actions in an ordinary Chrome window, with the same expectations,
replaces "CDP" with "manual" in the result. It is not required, because the CDP events are trusted
browser input.
