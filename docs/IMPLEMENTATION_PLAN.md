# LGED Donor Fund Tracking — Implementation Plan

> **Audience:** project manager + engineering. Purpose: describe *when* things get built, in what order, and how each phase is validated before moving on.
>
> **Companion docs:** `project_requirement.md` (the *what and why* — FR/BR/NFR identifiers used here), `project_system_design.md` (the *how* — models, workflows).

---

## Approach

Six phases. Each phase produces a **shippable, demoable increment** and must pass its acceptance check before the next phase starts. No parallel phases — the model depends on the previous one being solid.

The **north star** is the FAPAD workbook (`docs/FS as per FAPAD Format _Updated.xlsx`). Every phase is either a data-model layer that the report reads from, or the report engine itself. If a phase doesn't move us measurably closer to producing a correct FAPAD workbook, cut its scope.

Nothing exists in Odoo yet — this is a greenfield build. Migration concerns from any prior code are not in scope; anything historical is discarded and rebuilt from these docs.

---

## Phase 1 — Foundation

**Goal:** module installable on a fresh Odoo 19 DB. Analytic scaffolding in place. Bulk company setup working. No business logic yet.

**Deliverables:**
- `addons/lged_donor_funds/__manifest__.py` (`version: 19.0.1.0.0`, `depends: ['account', 'analytic']`).
- `data/analytic_plans_data.xml` — three plans (`Funder`, `Project`, `Category`) with `company_id = NULL`. Funder plan seeded with 4 accounts (`ADB_L`, `ADB_G`, `IFAD`, `GOB`). Category plan seeded with 12 accounts + default `fapad_bd_code` mappings.
- `data/ir_sequence_data.xml` — 5 global sequences (WA, FR, CT, TR, GOB).
- `models/analytic_account_lged.py` — `fapad_bd_code` field on `account.analytic.account` with the constraint that it may only be set on Category-plan accounts.
- `wizards/setup_helpers.py` — idempotent primitives (`ensure_account`, `ensure_bank_journal`, `ensure_exchange_difference_journal`, `ensure_gob_memo_journal`, `setup_pmu_funder_accounts`, `setup_piu_funder_accounts`, `setup_piu_gob_accounts`). `FUNDER_CODES = ("ADB_L", "ADB_G", "IFAD")`, `GOB_CODE = "GOB"`.
- `wizards/pmu_setup_wizard.py` + view — one-time PMU config (creates DA/PA/Due-from/Donor Advance Payable per DP instrument; wires Exchange Difference and GOB Memo journals; creates GOB memo GL accounts).
- `wizards/company_setup_wizard.py` + view — CSV-driven PIU bulk creation (creates child companies + per-instrument PA journals + GOB tax scaffolding + user grants).
- `security/ir.model.access.csv` — access rows for the wizards and analytic account extension.
- `views/menus.xml` — root menu + Configuration submenu.

**Requirements satisfied:** FR-CS-1..3, FR-AN-1..4, BR-7..9, DR-1, DR-2, DR-3, DR-5.

**Acceptance check:**
1. Install module on a fresh Odoo 19 DB with a demo company as PMU.
2. Run PMU Setup Wizard → verify 6 DP bank journals (3 DA + 3 PA), Exchange Difference journal, GOB Memo journal, 8 DP GL accounts, 2 GOB memo GLs, USD + BDT currencies active.
3. Re-run PMU Setup Wizard → verify no duplicates created.
4. Run PIU Setup Wizard with a 2-row CSV → verify 2 child companies created, each with 3 DP PA journals + GOB tax scaffolding + VAT/AIT tax records + granted-user access.
5. Re-run PIU Setup Wizard with same CSV → verify existing PIUs are skipped and no duplicates created.
6. Verify the 3 seeded analytic plans exist, Funder plan has 4 accounts, Category plan has 12 accounts, and every Category account has a default `fapad_bd_code`.

---

## Phase 2 — DP money-in: WA + Receipt + Tranche + Fund Release

**Goal:** the full "money arrives from ADB and gets pushed to a PIU" flow. Every USD landing is captured as a FIFO tranche. No spend yet.

**Deliverables:**
- `models/withdrawal_application.py` — `lged.withdrawal.application` with fields, state machine (`draft → submitted → approved → funds_received | cancelled`), and `lged.wa.category.line` One2many child. `direct` type blocked on create.
- `models/bdt_tranche.py` — `lged.funder.bdt.tranche` + `lged.funder.bdt.consumption`. Tranche immutability enforced via `write` override. `_consume_fifo` and `_reverse_consumptions_for_payment` class methods implemented (called only in later phases; unit-tested here in isolation).
- `wizards/wa_receipt_wizard.py` + view — accepts `(receipt_date, bank_journal, received_amount USD, usd_bdt_rate)`; posts DA/Donor Advance Payable move; creates tranche; updates WA to `funds_received`; for Replenishment WAs, marks summed consumptions with `replenished_by_wa_id`. (Replenishment path is scaffolded but not exercised until Phase 3 produces consumptions.)
- `models/fund_release.py` — `lged.fund.release` with atomic dual-post via `sudo().with_company()`. Cancel reverses both moves.
- `views/withdrawal_application_views.xml` — list, form (with category-lines widget), search filters. Smart buttons for move / tranche / consumptions.
- `views/fund_release_views.xml` — list, form, smart buttons for both moves.
- `views/bdt_tranche_views.xml` + `views/bdt_consumption_views.xml` — read-only views. FIFO Ledger submenu.
- Menu entries: **Withdrawal Applications**, **Fund Releases**, **FIFO Ledger → Tranches, Consumptions**.
- ACL rows for all new models. Tranche + Consumption are R-only for everyone from UI.

**Requirements satisfied:** FR-WA-1..6, FR-FR-1..5, FR-FIFO-1..5 (creation + engine; auto-calc + trigger paths reachable but only meaningful once Phase 3 exists), BR-3, BR-4, BR-13, BR-14, BR-16, NFR-1, NFR-6, NFR-7.

**Acceptance check:**
1. Create an Advance WA for `(ADB_L, Project-X, USD 100k)` with category lines summing to 100k. Submit → Approve → run receipt wizard with `rate=110, received=100k` → verify:
   - WA state = `funds_received`, `move_id` + `tranche_id` populated.
   - Bank journal entry `Dr. 109101 / Cr. 209101` posted, tagged `{ADB_L, Project-X}`.
   - Tranche created: `usd_amount=100k, usd_bdt_rate=110, bdt_amount=11M, remaining_bdt=11M`.
2. Create a Fund Release for `(PMU → DHA, ADB_L, Project-X, BDT 8M)`. Confirm → verify:
   - PMU entry `Dr. 109301 / Cr. 109201` posted.
   - PIU entry `Dr. 119201 / Cr. 209301` posted (in DHA context).
   - Both entries share `ref = FR/YYYY/NNNN`, both tagged `{ADB_L, Project-X}`.
   - Tranche `remaining_bdt` unchanged (Fund Release does not consume).
3. Cancel the Fund Release → both moves reversed via native reversal; state = `cancelled`.
4. Attempt to create a `direct` WA → `UserError`.
5. Attempt to submit an Advance WA whose category lines don't sum to `requested_amount` → `ValidationError` on submit.
6. Attempt to write `usd_bdt_rate` on a tranche with no consumptions → succeeds. Attempt after a consumption exists (fake one via `sudo().create()` in a test) → `UserError`.
7. Verify NFR-7 invariant across all tranches: `Σ bdt_amount − Σ consumption.bdt_consumed == Σ remaining_bdt` for every `(funder, project, PMU)`.

---

## Phase 3 — Contract-based spend: Contract + Bill + Payment guard + FIFO consumption

**Goal:** PIUs can spend money against contracts, and every payment consumes tranches FIFO. Payment guard enforces proportional funder split. Reversal restores the ledger.

**Deliverables:**
- `models/contract.py` — `lged.contract` + `lged.contract.funder.contribution`. Percentages sum-to-100 constraint on activate. PIU-only company constraint. Post-hoc-edit block when `bill_ids` exist.
- `models/account_move_lged.py` — extension for PIU vendor bills: `lged_contract_id` (required for post), `lged_project_id` and `lged_category_id` (defaulted from contract, readonly once set). `action_post` override with the 5-step logic (§3.5 of system design). `account.move.line.create` override auto-populates analytic on new lines.
- `models/account_payment_lged.py` — `account.payment.register` extension with computed `lged_contract_id`, `lged_funder_code` (token-aware match against `\b(ADB_L|ADB_G|IFAD)\b`), `lged_expected_amount`. `_create_payments` guard.
- `models/account_payment_hook.py` — `account.payment.action_post` calls `_lged_trigger_fifo_consumption()`; `action_draft` calls `_reverse_consumptions_for_payment()` (raises if any consumption is `replenished_by_wa_id`).
- `views/contract_views.xml` — list, form (with funder-contribution O2m widget in-place editable), search filters. Manager-only state buttons.
- `views/account_move_lged_views.xml` — LGED Fund Tracking tab on PIU vendor bill form.
- Menu entry: **Contracts**.
- ACL rows.

**Requirements satisfied:** FR-CT-1..5, FR-VB-1..5, FR-FIFO-4 (now exercised end-to-end), BR-1, BR-2, BR-5, BR-10..15, BR-17, NFR-8.

**Acceptance check** (the "gold path" scenario from FR-AC-4 of requirements):

Setup:
- PMU + DHA PIU already set up (Phase 1) with a tranche of 11M BDT for `(ADB_L, Project-X)` at rate 110 (Phase 2).
- Fund Release of BDT 8M to DHA already done (Phase 2).
- Draft a contract at DHA with vendor "ABC": `date_from/to = FY24`, project=X, category=Cat 1, contributions `ADB_L 40 / ADB_G 25 / IFAD 35`. Activate → verify state=active and sum-check passes.

Test:
1. Create a vendor bill at DHA for ABC: base 100k BDT + VAT 15% + AIT 10%. Select the contract. Verify project + category are copied and readonly.
2. Post the bill. Verify the AP is split into 3 lines: 36k (ADB_L, 100%), 22.5k (ADB_G, 100%), 31.5k (IFAD, 100%) — each tagged `{funder:100, Project X:100, Cat 1:100}`. Expense line 100k tagged `{ADB_L:40, ADB_G:25, IFAD:35, Project X:100, Cat 1:100}`. VAT and AIT lines tagged `{GOB:100}`.
3. Register Payment for 40k from `DHA ADB_L PA (BDT)` journal → `UserError` (expected 36k).
4. Register Payment for 36k from `DHA ADB_L PA (BDT)` → succeeds. Verify:
   - Payment posted and reconciled with the ADB_L AP line.
   - A consumption record created: `tranche = <the 11M tranche>, bdt_consumed = 36k, usd_equivalent = 36k/110 ≈ 327.27`.
   - Tranche `remaining_bdt = 11,000,000 − 36,000 = 10,964,000`.
5. Set the payment to draft (unreconcile) → consumption record deleted, tranche `remaining_bdt` restored to 11M.
6. Re-post the payment. Attempt to reset a Replenishment WA that later includes this consumption (Phase 2 mechanism) → `UserError` on `action_draft`.
7. Attempt to activate a contract whose contributions don't sum to 100 → `ValidationError`.
8. Attempt to post a PIU vendor bill without a contract → `ValidationError`.
9. Attempt to select a terminated contract for a new bill → excluded by domain.
10. Post a bill with `invoice_date` outside contract validity → posts successfully with a chatter warning.

---

## Phase 4 — Parallel tracks: GOB memo + Budget

**Goal:** the two remaining data streams that feed the FAPAD report but sit outside the core money flow.

**Deliverables:**
- `models/gob_disbursement.py` — `lged.gob.disbursement` with `direction` (`receipt|refund`), post to GOB Memo journal, cancel via reversal.
- `models/category_budget.py` — `lged.category.budget` with pro-rata overlap helper `_amount_for_period(report_from, report_to, currency)`.
- `views/gob_disbursement_views.xml` — list, form, smart button to memo move. Manager-only post button.
- `views/category_budget_views.xml` — list (grouped by funder × project × category by default), form. "Duplicate for next period" UX helper.
- Menu entries: **GOB Disbursements**, **Budgets**.
- ACL rows.

**Requirements satisfied:** FR-GOB-1..4, FR-BG-1..3, BR-6, BR-18.

**Acceptance check:**
1. Create a GOB disbursement for `(Project-X, receipt, BDT 1,800,000)`. Post → verify memo entry `Dr. 109401 / Cr. 209401` for 1,800,000 BDT in the GOB Memo journal, both lines tagged `{GOB:100, Project X:100}`. State = `posted`.
2. Cancel the disbursement → memo move reversed via native reversal, state = `cancelled`.
3. Create a `receipt` and a `refund` for the same project. Verify the resulting GL balances reflect a net receipt of `receipt - refund`.
4. Attempt to create a GOB disbursement in a PIU company → constraint should reject (only PMU permitted). *(If not enforced yet, add.)*
5. Create a budget line for `(ADB_L, Project-X, Cat 1, BDT 1,800,000, date_from=2024-07-01, date_to=2025-06-30)`. Query `_amount_for_period(2024-10-01, 2024-12-31, BDT)` → expect `1,800,000 × 92 / 365 ≈ 453,698.63`.
6. Verify budget lines are readable to Billing users, editable only to Managers.

---

## Phase 5 — FAPAD Report Engine

**Goal:** the one wizard the client cares about. Given a date range and a project, produce the exact xlsx workbook with every cell computed correctly from the data captured in Phases 1–4.

**Deliverables:**
- `wizards/fapad_report_wizard.py` + view — inputs: `date_from`, `date_to`, `project_analytic_account_id`, `reporting_fx_rate_bdt_per_usd`, `include_gob` (default True). Triggers the composer.
- `reports/fapad_composer.py` — orchestrator. Runs 5 SQL rollups (§8.2 of system design) and hands results to sheet composers.
- `reports/sheets/` — one composer file per FAPAD sheet:
  - `financial_statements.py`
  - `sources_and_uses.py`
  - `project_activity_budget.py`
  - `cash_flows.py`
  - `notes_1.py` (with the 42×3 district-level bank-balance matrix)
  - `notes_2.py`
  - `notes_3.py`
  - `notes_4.py` (WA registers with per-category columns)
  - `notes_5.py`
  - `notes_6.py` and `notes_6_2.py`
- `reports/presentation.py` — helpers: `to_lac_bdt(amount)`, `bdt_to_usd_at_report_rate(amount, rate)`, `format_period(date)`.
- Menu entry: **Reports → FAPAD Export**.
- ACL row for the wizard.
- Composite index on `lged.funder.bdt.tranche` and denormalized indices on `lged.funder.bdt.consumption` (for NFR-10 performance).

**Requirements satisfied:** FR-RP-1..4, BR-19, NFR-9, NFR-10.

**Acceptance check** — the definitive milestone:

Seed a realistic test dataset:
- PMU + at least 3 PIUs (e.g. DHA, CHA, BAR) via wizards.
- 5 project analytic accounts across at least 2 projects.
- 8 category budget lines covering Cat 1, 2, 5, 8, 9 for each project × funder.
- 3 GOB disbursements (2 receipts + 1 refund) over 6 months.
- 4 Advance WAs across ADB_L / ADB_G / IFAD, with category lines.
- 2 Replenishment WAs.
- 6 Fund Releases from PMU to PIUs.
- 4 contracts spanning 3 categories.
- 12 vendor bills with various funder splits.
- 15 payments, of which 2 are later reversed and re-posted.

Run FAPAD export for `date_from=2024-07-01, date_to=2025-06-30, project=P1, fx_rate=122.80`. Open the xlsx and verify each AC from `project_requirement.md §11`:

- **AC-1 (FS balancing).** Cell for `Total Resources − Total Expenditure − Total Cash Closing` rounds to zero.
- **AC-2 (Sources & Uses).** Opening + inflows − outflows = closing, for both Actual and Budget columns.
- **AC-3 (Project Activity).** Row totals reconcile to Notes-2 category subtotals; grand total matches FS Expenditure.
- **AC-4 (Cash Flows).** Closing balance matches FS Cash Closing.
- **AC-5 (Notes-1 §5 matrix).** Each cell in the 42×3 district × instrument grid ties back to the trial balance of the corresponding PIU company's per-funder PA journal.
- **AC-6 (Notes-1 §6 GOB).** Disbursement + Refund totals match posted `lged.gob.disbursement` records.
- **AC-7 (Notes-1 §7 DP).** Advance / Direct totals match `sum(WA.received_amount)` grouped by instrument.
- **AC-8 (Notes-2 category rollup).** Sums equal total DP expense in `account.move.line` filtered by DP funder + Category.
- **AC-9 (Notes-3 reconciliation).** SOE / Direct / Imprest sub-totals reconcile to Notes-2.
- **AC-10 (Notes-4 WA registers).** WA category-line sums equal `WA.requested_amount`; sub-tables group by `wa_type`.
- **AC-11 (Notes-6 implementation %).** Actual/Budget correct per category per instrument.
- **AC-12 (FIFO integrity).** Round-trip test (from AC-12 of requirements): 11M @ 110 → 6.6M spend → Repl WA computes 60k USD → 7.2M @ 120 → 10.4M spend → next Repl auto-computes exactly 90k USD.
- **AC-13 (Determinism).** Run the export twice with identical inputs; diff the xlsx (ignoring any timestamp cell); must be byte-identical.

Performance: NFR-10 says < 30s for 43 companies × 1 year. Measure. If over budget, profile and optimise the hot queries.

---

## Phase 6 — UAT + Rollout

**Goal:** get real users onto the system with real data.

**Deliverables:**
- Pilot deployment: PMU + 3 PIUs (choose districts based on client priority — Kishoreganj, Chattogram, and Sylhet are reasonable candidates for spread).
- User training materials: one PDF per role (Manager, Billing) covering their workflows.
- Bug fix triage cadence during UAT (weekly).
- Real transaction data entry over one fiscal period (e.g. one quarter).
- Full FAPAD export against the pilot period; reconcile against the client's manually-prepared FAPAD for the same period. Any deviation is either a data-entry issue (fix during UAT) or a system bug (patch and re-run).
- After sign-off: run the PIU Setup Wizard with the remaining 39 districts' CSV. Grant users. Migrate contracts and open WAs. Cut over.

**Requirements satisfied:** All (this is the validation phase, not a build phase).

**Acceptance check:**
1. Client signs off on the FAPAD export against the pilot period.
2. All 42 PIUs live in production.
3. First post-cutover FAPAD export runs cleanly.

---

## Cross-phase concerns

**Testing.** From Phase 2 onward, every new model or override ships with tests under `tests/`. Test-first is preferred; test-alongside is acceptable. Run via `odoo -d <db> --test-enable -u lged_donor_funds --stop-after-init`.

Priority order for test coverage:
1. Phase 2: FIFO engine (`_consume_fifo`, `_reverse_consumptions_for_payment`) + tranche immutability write override + WA category-line sum constraint.
2. Phase 3: contract split arithmetic (rounding residue on last line) + payment guard token match (`ADB_L` vs `ADB_G` disambiguation) + `action_draft` block when consumption is replenished.
3. Phase 4: budget pro-rata calculation.
4. Phase 5: FAPAD determinism (two consecutive exports produce identical xlsx modulo timestamp) + AC-12 FIFO round-trip.

**Data safety.** No phase issues `unlink()` on posted moves. All cancellation goes through `_reverse_moves`. See NFR-6.

**Backward compat.** N/A — greenfield build. If a Phase N feature turns out to break a Phase N-k model, fix the older model; don't add a shim.

**Migration between phases.** No production data between phases 1–5. Between Phase 5 and Phase 6 (pilot cutover), any test data on the target DB is wiped and reseeded from CSVs / manual entry.

---

## Timeline estimate

| Phase | Effort (dev-days, single senior Odoo dev) |
|---|---|
| 1 | 3–4 |
| 2 | 5–7 |
| 3 | 7–10 |
| 4 | 3–4 |
| 5 | 12–18 (the report engine is the bulk) |
| 6 | 10–15 elapsed (UAT + rollout — mostly not dev work) |

Total build (Phases 1–5): ~30–43 dev-days. Add ~2 weeks buffer for demo iterations with the client after each phase.

---

## Verification against the north star

At the end of every phase, one question: **can we produce a correct (partial) FAPAD workbook from what's built so far?**

- After Phase 1: no — no transactions yet. Setup only.
- After Phase 2: sheets involving cash + WA receipts are computable. Notes-1 §5 (bank balances) partly correct (only PMU + PIUs with Fund Releases).
- After Phase 3: expense sheets computable. Notes-2 category rollups working.
- After Phase 4: GOB rows in Notes-1 §6 correct. Budget columns in Sources & Uses / Project Activity / Notes-6 correct.
- After Phase 5: the workbook is fully computable and matches the template layout.
- After Phase 6: the workbook is generated from real production data and accepted by the client's auditors.

If a phase ends and the answer to this question hasn't moved forward, review scope before continuing.
