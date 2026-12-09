## 2026-12-09 WH dashboard ghost-row filter
**What I had to decide:** How to drop F&O-replaced open shipments/loads without verified OrderNum filters, and how to handle Released waves hitting MaxRows 10000.
**Options I considered:** OrderNum-per-order shipped pulls; DateFrom/DateTo shipped chunks; keep Released@10000; derive waves from kept shipment WaveIds.
**What I chose:** Ghost rules Baruch validated (shipment created after UpdatedUtc on same OrderNum; load later-shipment or no kept LoadId; waves linked to kept shipments). Fetch Shipped peers in weekly DateFrom/DateTo chunks (~540d lookback, bisect when capped, short timeout). Skip unbounded Released wave fetch; derive/enrich waves from kept WaveIds. Tile note for hidden counts; if shipped-peer pull fails, keep unfiltered counts + warning (don’t break page). Work/clusters unchanged. Per-area isolation from 2026-11-19 kept.
**Why:** IsDeleted stays 0 and LastSeenUtc equals last-changed; date-chunked Shipped peers avoid the 10000 cap without unverified OrderNum spam; Released@10000 already 500’d.
**Status:** DECIDED

## 2026-11-19 WH dashboard: drop waves broad pull + isolate area failures
**What I had to decide:** Keep the unfiltered waves MaxRows safety pull after it 500'd in prod wiping all tiles; keep all-or-nothing sample fallback vs per-area errors.
**Options I considered:** Keep broad pull and only fix global catch; drop broad pull but keep all-or-nothing fallback; drop broad pull and isolate failures per area.
**What I chose:** Waves fetch only Created/Released/Held at MaxRows=10000 each (same pattern as other areas); keep client re-filter, unrecognized-status warning, and truncated warning. Per-area try/except: failed tile/drill-down shows Unavailable + error; other areas stay live. Global SAMPLE DATA banner only when every area fails (or provider unconfigured at boot). No silent sample rows in a failed live tile.
**Why:** Baruch approved both parts after the waves 500 wiped the whole dashboard.
**Status:** DECIDED

## 2026-11-19 Warehouse Waves tile goes live
**What I had to decide:** Which WaveStatus values to fetch, and how to avoid silently dropping unknown open statuses.
**Options I considered:** Hardcode only Created/Released from an earlier note; fetch Created/Released/Held from Gateway preview only; broad MaxRows-only pull with client filter.
**What I chose:** Open = not Shipped. Fetch Created/Released/Held (seen in Gateway preview 2026-11-19) plus one unfiltered MaxRows=10000 merge; client re-filter not Shipped + achm + IsDeleted=0; flag any open status outside KNOWN_WAVE_STATUSES={Created,Released,Held,Shipped}. Due dates stay coming soon.
**Why:** Baruch asked for live Waves now; preview showed Held as a real open status; safety pull + unrecognized warning matches “don’t hardcode guesses that drop a status.”
**Status:** SUPERSEDED (drop broad pull + per-area isolation 2026-11-19)

## 2026-11-16 Warehouse reporting_api provider wired (draft only)
**What I had to decide:** How to call verified `whs_*` reports without silent truncation or unverified API filters.
**Options I considered:** One unfiltered MaxRows call per area; server-only status filters; send Company=achm / InventLocationId=MAIN on the wire; no cache.
**What I chose:** Per known open status, `MaxRows="10000"` + status param; merge/dedupe; always re-filter open rules + Company/dataAreaId=achm client-side; no unverified company/location API params; visible truncated warning if any call `row_count >= 10000`; ~5 min cache; API error → sample + SAMPLE DATA banner; RFC 822 GMT refresh stamps → ET; default provider stays `sample`. Draft PR only; Baruch enables with `WH_DASHBOARD_PROVIDER=reporting_api`.
**Why:** Baruch production probe confirmed ids, MaxRows string, ShipmentStatus filter, response shape, and time rules; other status filter names unverified.
**Status:** DECIDED

## 2026-11-16 Warehouse dashboard locked to Baruch email allowlist
**What I had to decide:** Keep admin/developer role gate vs lock to one person.
**Options I considered:** Keep `AUTHZ.is_privileged`; per-user DB flag; env email allowlist.
**What I chose:** `WH_DASHBOARD_ALLOWED_EMAILS` (default `bgrossman@achimonline.com`), case-insensitive match on signed-in email. No role bypass. Canonical route `/whdashboard` with `/WHdashboard` alias. Draft PR only.
**Why:** Baruch: EVP Ops owner; everyone else including magic-link reps must get 403.
**Status:** DECIDED

## 2026-11-16 Warehouse dashboard uses sample provider + admin gate
**What I had to decide:** Where `/WHdashboard` lives (home beta vs `/test` only), who can open it, and which data source ships first.
**Options I considered:** Live-only like customer dashboard; Settings link only with no bottom nav; wire Reporting API immediately with gateway `whs_*` ids; sample-only with a disabled stub.
**What I chose:** Register the blueprint on home **and** `/test` (home is beta; customer dashboard stays Live-only). Gate with `AUTHZ.is_privileged` (admin + developer). Default `WH_DASHBOARD_PROVIDER=sample` with synthetic rows matching Nov 11 2026 status totals. Stub `ReportingApiWarehouseProvider` behind config; do not call production. Document that Flask `REPORT_ID_MAP` has no warehouse ids; gateway names `whs_shipment_table` / `whs_load_table` / `whs_work_table` / `whs_work_cluster_table` / `whs_wave_table` and procedures `rpt.usp_*` — office must confirm the same ids on the on-prem catalog. Draft PR only; do not push `main` or deploy (overrides standing “push to main” preference for this safety ask).
**Why:** Baruch: front end first, read-only, public-repo safe fixtures, no auto-deploy risk.
**Status:** SUPERSEDED (email allowlist 2026-11-16)

## 2026-10-20 Customer dropdown shares one list across workers
**What I had to decide:** Where a successful customer_master load is stored so every gunicorn worker can fill the report customer box.
**Options I considered:** Leave the list only in each worker's memory; add a new cache table; copy it into dashboard_customers when that table is empty.
**What I chose:** Copy it into dashboard_customers only when that table is empty. A mirror the dashboard refresh already filled is left alone. A failed customer_master call is not stored as an empty success, so the page keeps retrying.
**Why:** The home site does not run the dashboard refresh, so the shared customer table stays empty. The report page was stopping as soon as any one worker said it was ready, and the next request could hit a worker with no list.
**Status:** DECIDED

## 2026-10-13 Silent dual-build is removed
**What I had to decide:** Leave the second workbook and morning score email behind a setting, or delete them.
**Options I considered:** Keep `view_workbook_parity=0` as an off switch; delete the compare, the score table, and the 7:05 digest.
**What I chose:** Delete them. A scheduled or emailed report builds one workbook from the saved view and sends that. Migration `0026` drops `view_workbook_parity` and the three settings keys.
**Why:** Menny: the dual-build checker is not needed anymore.
**Status:** DECIDED

## 2026-10-01 Formatter split is columns 25, sort 75
**What I had to decide:** Which pane is the wide one.
**Options I considered:** Columns on the left at 80%; columns on the left at 25% with sort, group, and filter taking the rest.
**What I chose:** Columns are the left 25%. Sort, group, and filter are the right 75%. The change tray covers that right pane. A column move is listed as "Moved {name} from {old} to {new}" for each column whose place changed. The parked FastAPI branch matches this.
**Why:** Menny: the first split was backwards. 25/75, and the change list should name the columns that moved.
**Status:** DECIDED

## 2026-10-01 Formatter columns are a sortable list
**What I had to decide:** Where a column's on-report order is stored, and when Save turns on.
**Options I considered:** A separate order field; reuse each tab's existing `views[tab].order` field list; enable Save on any click even when the layout matches what was loaded.
**What I chose:** The left list's order is `column_order` and `apply_format` writes it to `views[tab].order` (the same field the report grid already uses). Save stays off until a tab differs from the loaded layout, or a new format name is typed. The red count is that tab's changes. Flat list checked means no group rows. Unchecked with no Group by levels leaves the report's built-in groups.
**Why:** Menny wants an 80/20 formatter: sortable show/hide columns, sort/group/filter beside them, and a change tray before saving. The parked FastAPI branch has the same behavior.
**Status:** DECIDED

## 2026-10-01 Report runs have their own page
**What I had to decide:** Refresh on a past run stays on that URL vs starts a new run.
**Options I considered:** Refresh reloads the same job in place; Refresh and Run both start a new job and open `/reports/<key>/runs/<id>`.
**What I chose:** Run and Refresh both start a new job and open that page. The old URL keeps the old result and the filters from that run. `/reports/<key>` stays empty except a collapsed Past runs list. Recent Reports links use the same run URLs. Same behavior on the parked FastAPI branch.
**Why:** Menny: a clean report page must not bring the last run back, and a past run's form shows that run's options.
**Status:** DECIDED

## 2026-09-30 Formatter show/hide uses the columns a run actually returned
**What I had to decide:** Replace the whole tab/column list on every report run, or keep tabs a narrow run did not return.
**Options I considered:** Replace everything (a salesman run could drop tabs the formatter still needs); union forever (removed API columns never leave); update only the tabs this run returned and replace that tab's columns when the run listed any.
**What I chose:** The third. Empty column lists do not wipe a tab. The formatter checkboxes are Show tab and one checkbox per column. Unchecking the last visible tab is blocked. Saved as layout order plus hidden columns, same as the report grid.
**Why:** Menny wants the live Flask formatter options to match the API, including hide/show. The FastAPI copy of this stays on the parked rebuild branch until cutover.
**Status:** DECIDED

## 2026-09-29 View format uses the normalized tables only
**What I had to decide:** Drop the old JSON view tables now vs keep them until schedule tables move too; what the explorer format screen edits.
**Options I considered:** Leave `report_defaults.layout_json` as the Default source; drop only that table; drop `saved_reports`, `company_views`, and `report_defaults` together; also drop `schedules` / `master_schedules` in the same pass.
**What I chose:** One last copy from those three JSON tables into `views` + `layout_*`, then drop the three tables. Report pages, schedules, and email read that tree only. `schedules` and `master_schedules` stay — the clock still runs on them; their `layout_json` is not the report format. The explorer editor writes the company Default view (group, sort, filter) for every tab the report defines, without running the report. An empty group list is explicit ungroup; leaving “Set grouping” off keeps the report’s built-in grouping.
**Why:** Menny asked to finish the cutover and edit format from the explorer. Dropping the schedule tables would stop the clock.
**Status:** DECIDED

## 2026-09-17 CTD timestamps are Eastern with time
**What I had to decide:** Date-only `iso_date` vs Eastern wall clock including time.
**Options I considered:** `iso_date` YYYY-MM-DD (shipped, then rejected); `cadence` `YYYY-MM-DD HH:MM`; new `eastern_datetime` that keeps date-only as YYYY-MM-DD and converts timestamps to America/New_York `YYYY-MM-DD HH:MM:SS`.
**What I chose:** `eastern_datetime` on Created/Offset created. Columns stay `text` so the grid date formatter does not strip the time. Invoice/order business dates still use `iso_date`. Naive API datetimes are UTC. Hotfix deviation: merge to main on user order without Loops A/B/C (small format fix, not auth/money).
**Why:** Menny: include the time if given and convert to Eastern; then merge to main. `Tue, 15 Sep 2026 16:21:16 GMT` → `2026-09-15 12:21:16` EDT.
**Status:** DECIDED

## 2026-09-17 Walkthrough + CodeGraph patch apply
**What I had to decide:** Apply MasterGenAIInstructions `achim-sales-walkthrough-codegraph.patch` as-is vs keep AchimSales Azure gitignore / parked FastAPI boot.
**Options I considered:** `git am` the patch unchanged; merge gitignore and skip Flask `install.sh` on the parked FastAPI tree; one PR only onto `main`.
**What I chose:** On `main`, keep `*.sqlite*`, `app/data/`, `app/.venv/`, and `/deps/` (Azure CI vendor dir) while still un-ignoring `.cursor/environment.json` / `install.sh` / `run-dev.sh`. On parked FastAPI, copy the rule files and README row, but write FastAPI `install.sh` / `run-dev.sh` (no Flask `webapp/`/`v3/`/`wsgi`). Two PRs: this branch → `main`, a second branch → `cursor/fastapi-rebuild-parked-0a24`. Did not touch `deploy-awareness.mdc` Azure targets or `git-discipline.mdc` PR rules.
**Why:** User: preserve Azure targets, do not wipe git-discipline PR rules, put the walkthrough rule on main **and** the parked rebuild. Flask env scripts would fail on the FastAPI tree.
**Status:** DECIDED

## 2026-09-16 CTD totals and open-only list param
**What I had to decide:** Sum repeated original Amount/Remaining on settlement rows vs leave those footers blank; treat JSON `open_balance: ["1"]` as checked.
**Options I considered:** Keep default money sums (Excel showed $200/$80 for one $100 invoice); `sum: False` on AmountMST and RemainAmountCur only; disable every money total; leave list `open_balance` as form-only.
**What I chose:** `sum: False` on AmountMST and RemainAmountCur. SettleAmountCur and OffsetAmountMST still sum. Translator accepts list `open_balance` the same way the viewer restore path does. CSV-string `customers` stays as other reports do.
**Why:** Loop B F1: repeating the original on each settlement is required, but totaling those copies is math the DBA said this report does not do. F2 is one branch. F3 matches Ordered.
**Status:** DECIDED

## 2026-09-16 Loop C defer money helper
**What I had to decide:** Move `_money` next to sales_by_state's `_money_or_blank` in lib vs leave two copies.
**What I chose:** Leave both. Rule of 2 is met but a shared helper is more lines than it saves until a third builder needs it.
**Why:** Loop C F7 optional. Protocol-safe deferral.
**Status:** DECIDED

## 2026-09-16 Customer Transaction Detail on live v3
**What I had to decide:** Expose every DBA filter vs the same filter bar as other home reports; salesman-default vs inherit-hidden.
**Options I considered:** Dump all 20+ SP params on the form; period + customer + invoice + remaining-amount only (other params stay on developer API preview); salesman-default with customer-book filtering (no salesman column on the SP).
**What I chose:** One Transactions tab, no row collapsing. Form: period (original CreatedDateTime, default last 7 days), customers, invoice, open-only (`RemainAmountCurMin` 0.01). Catalog id `customertransactiondetail`. Not a salesman-default report (same as Sales by State). Excel uses the existing tab export, not the DBA `/export` endpoint.
**Why:** DBA examples are no-filter, customer+dates, and remaining amount. The SP has no salesman field. Live site is Flask v3 after the FastAPI rollback.
**Status:** DECIDED

## 2026-09-16 Roll production back to Flask; FastAPI parked
**What I had to decide:** Azure Deployment Center redeploy vs put the last Flask tree on `main`.
**Options I considered:** Redeploy only (next `main` push would ship FastAPI again); `reset --hard` + force-push; new commit whose tree is Flask `4f94afc`.
**What I chose:** FastAPI stays on `cursor/fastapi-rebuild-parked-0a24` (tag `fastapi-rebuild-parked-2026-09-16`). `main` gets Flask `4f94afc` plus vendored `webapp` deps and `python3 -m gunicorn` so Azure can boot without pip. Home sqlite is still `BETA_PRECIOUS_DB_PATH` (`/tmp/betadata/precious.db`). If restore is empty, copy `/home/LogFiles/home-precious.db` onto that path.
**Why:** Menny: rebuild did not finish on time; reset to Flask; save FastAPI for later.
**Status:** DECIDED


## 2026-09-16 Go-live slice: chips, Graph drive, catch-up, Litestream, People import
**What I had to decide:** Which remaining cutover gaps to build in-app vs leave for Menny (Azure create, DNS, P4.I8, secrets); whether production Litestream is fail-open like live startup.sh or fail-closed at boot; whether People import copies views/schedules.
**Options I considered:** Port every v3 overlay window and email HTML sanitizer; skip drive until Azure; require Graph at production boot; auto-import precious.db on startup.
**What I chose:** Build chips, Graph SharePoint/OneDrive upload (stdlib, chunked >4MB, mock in preview, fail-closed in production), Shabbos catch-up (skip vs reschedule, Monday makeup, one overlay window), fcntl clock lock, Keep cap 5 / 30 days, theme on `users`, `FLASK_SECRET` alias, Litestream wrap in `app/startup.sh` plus production boot refuse without the Azure key (download/restore still fail-open), opt-in `import_precious.py` for People only. Skip Customer Aging, salesman map, Azure create, DNS, Fable/Sol.
**Why:** Menny said finish everything that can be built in-app. Secrets, DNS, and P4.I8 still need him. Views/schedules stay behind on import because the schema is columns, not v3 JSON.
**Status:** DECIDED


## 2026-09-16 Views as columns; grid layout saved with the view
**What I had to decide:** Persist Tabulator hide/freeze/order/sort/group/header filters as JSON on views vs the rebuilt column tables; keep explorer JSON editor; port tab clones / TEXT handles / dual-write Excel parity.
**Options I considered:** Dual-write `params_json` plus columns; columns only; skip grid persist and only keep filter scalars.
**What I chose:** Columns only (`views` scalars + `view_*` + `layout_*`). Save this view writes filters and layout. Schedules keep pointing at `view_id` and Excel/email apply that layout (hide/order/sort/header filters). Group/freeze stay viewer-side for the grid; Excel stays a flat sheet. Integer PKs (skip TEXT handles). Skip tab clones, dual-write JSON workbooks, and the Excel funnel popover (headerFilter input is saved as `contains`). Explorer JSON blob editor is gone.
**Why:** Menny asked for the excel-feel tables saved on views the way they are today, without JSON blobs, and without every bolted-on extra that made the old app clunky.
**Status:** DECIDED



**What I had to decide:** Ship Graph/clock/Hebcal/Entra now vs keep honest stubs until secrets exist; Hebcal-down fail-open (live v3) vs hold (rebuild Q5); Entra upsert (live v3) vs People-row required (Q8).
**Options I considered:** Stubs until cutover; code paths on, secrets optional; refuse to boot production without Graph/Entra.
**What I chose:** Wire the real paths. No secrets → sqlite outbox, preview Achim login, External shortcut. Secrets set → Graph sendMail (stdlib urllib), Entra auth-code, magic-link email. Clock is a 60s daemon thread (off under pytest / `DISABLE_SCHEDULE_CLOCK`). Hebcal missing → hold, do not send, retry next minute (Q5). Shabbos/Yom Tov → skipped + last_run so due_now will not retry every minute. Entra callback never upserts. SharePoint/OneDrive upload stays unwired. Same PR, no cutover.
**Why:** Menny asked why those were missing and to add them. Secrets cannot be invented; fail-closed means no fake success.
**Status:** DECIDED


## 2026-09-15 Loop C craft: shared cell, dev routes, salesman tabs, sidecar errors
**What I had to decide:** Fix all five quality findings vs DECIDED-defer any; put the doorway proxy in `routes_reports.py` vs a new `routes_dev.py`.
**Options I considered:** Move only `/api/dev/reporting/{id}/run` (admin would stay over 500); new `routes_dev.py` for explorer + diagnostics + proxy; leave `_cell` duplicated with a comment.
**What I chose:** One `catalog.cell` (lookups pass `strip=True`). Developer tools (explorer, diagnostics, doorway proxy) live in `routes_dev.py`. Mock salesman tabs use `yoy`/`ytd` like the thin assembler. Last Order invoiced sidecar stores `recent_error` and the view shows it; the page still 200s. Invalid JSON on the proxy is 400. `test_home.py` split stays deferred.
**Why:** Loop C F1–F5. Admin was 563 lines with mixed concerns; moving the proxy alone would not get under 500.
**Status:** DECIDED


## 2026-09-15 Live office Reporting API behind the dummy site
**What I had to decide:** Call the office doorway for every report now vs keep catalog JSON until Menny pastes the key; fallback vs fail when the SP errors.
**Options I considered:** Always mock; live when KEY is set else mock; silent mock fallback after a live 502.
**What I chose:** Default BASE is the West US 3 test doorway. No KEY → catalog mock + banner (Cloudflare stays clickable). KEY set → live `POST /api/reports/{id}/run`. Thin tabs from `{rows}` (or pass through `data.tabs`). Number 4 = two SPs; Sales by State = three. Last Order uses `customer_last_orders`. Doorway errors are 502 (schedules mark failure), not silent mock. Tests mock `doorway.run_report` / urllib. Entra/Graph still stubs. No production cutover.
**Why:** Menny asked for the API hooked up on a full-featured site. The key is still not in this VM.
**Status:** DECIDED


## 2026-09-15 Loop C leftover file splits deferred
**What I had to decide:** Split `test_home.py` (752 lines) and `routes_admin.py` (467, mixed settings/People/dev) now vs after dummy click-through.
**Options I considered:** Split both this commit; split tests only; leave until a refactor command.
**What I chose:** Leave both. `routes_admin.py` is under 500 lines. Dummy tests stay one file. Report-card and SalesGroup markup are already de-duped with Jinja macros.
**Why:** Ponytail vs Loop C finding 7. Protocol-safe for ACL already landed; splitting files now risks a dummy-preview regression without a new behavior.
**Status:** DECIDED


**What I had to decide:** Build remaining inventory on mock JSON vs wait for the office API key; where testers try it.
**Options I considered:** Slice 2 doorway first; dummy full site on the existing Cloudflare tunnel; stand up a new Azure Web App now.
**What I chose:** Finish the dummy home (all report cards, Last Order, Settings/People, views, Keep/Recent, schedules, xlsx, mock outbox) on the Cloudflare preview. Keep Azure zip/startup as-is for a *new* Web App. Do not create or bind Azure until Menny says cut over.
**Why:** Menny wants to click the dummy site first, then switch.
**Status:** DECIDED

## 2026-09-15 Review models during dummy rebuild
**What I had to decide:** `review-protocol.mdc` routine loops are Terra+Sonnet; go-live is Sol+Fable. Menny asked for cheaper models (Grok/Composer) and no Fable/Sol until the whole app is done.
**Options I considered:** Follow protocol slugs; follow Menny’s override; mix Terra with Grok.
**What I chose:** Dummy/phase reviews = Grok + Composer (cheap, two families). Fable/Sol only for the final whole-app loops after the dummy site is clickable. Logged in README Rule Preferences.
**Why:** User override. Cutover still gets premier loops.
**Status:** DECIDED

## 2026-09-15 Hebcal / Graph / Entra stay stubs on dummy
**What I had to decide:** Fake Shabbos skip and fake Entra vs honest stubs.
**What I chose:** Clock does not skip (no Hebcal file). Mail writes sqlite outbox, not Graph. Achim User Login is preview admin. Magic link signs in an active External People row in preview only. Live doorway still off until REPORTING_API_KEY.
**Why:** Secrets are not in this VM. Dummy must be clickable without them.
**Status:** DECIDED

## 2026-09-15 Brother-stack rebuild started (this prompt wins)
**What I had to decide:** New FastAPI home vs continue leftover Flask PR #35; grill/architecture debate vs locked handoff.
**Options I considered:** Stack on `cursor/pr1-on-main-551b`; new `app/` folder on a new branch; new GitHub repo.
**What I chose:** New branch `cursor/brother-stack-rebuild-0a24`, new `app/` FastAPI app. PR #35 stays parked. Grill skipped. Architecture already locked (FastAPI + JSON + v3 look + Tabulator). Q1–Q11 copied from `app/BROTHER-STACK-REBUILD.md` (fraction commission; per-invoice rate zero stays zero; display master percent; Ordered Summary by CustomerAccount; Hebcal hold; legacy distributions retired; `/beta` 302; no self-register; view-only managers Send now on shared only; 90-day prune; 45 min kill, Graph unknown not auto-retry).
**Why:** Job prompt + handoff. Visual = live v3. Do not deploy over reports.achimonline.com until sign-off.
**Status:** DECIDED

Older entries: DECISION-LOG-ARCHIVE.md
