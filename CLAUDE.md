# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project purpose

Odoo 19 Enterprise customization for LGED (Local Government Engineering Department, Bangladesh). Tracks donor project money end-to-end — **Funders (ADB, IFAD, GON) → PMU → 42 district PIUs → contractors** — with hard funder segregation, honest USD↔BDT replenishment accounting via FIFO tranches, and contract-driven multi-funder cost splitting.

## Docs — read these before non-trivial changes

Three complementary specs live in `docs/`. They cover the same system from different angles and stay in sync with each other:

- `docs/project_requirement.md` — the *what and why*: business model, functional requirements (FR-*), business rules & invariants (BR-*), non-functional requirements (NFR-*), acceptance criteria (AP-*). The definitive spec.
- `docs/project_system_design.md` — the *how*: model inventory, field-level tables, workflow diagrams, chart of accounts, rejected alternatives with rationale. The definitive design.
- `docs/IMPLEMENTATION_PLAN.md` — the *when*: phased roadmap with per-phase gap analysis and verification approach.

All three use a **status legend**: ✅ shipped · 🚧 spec'd, in-progress · ❌ deferred. Read the legend on any section before assuming state — the docs currently mark Phase 4.5 / 4.6 as 🚧 spec-only, but the code for both is in-tree (uncommitted at time of writing; see `git status`).

Additional reference material in `docs/`:
- `LGED_Money_Flow_Diagram.pdf` — original 5-tier client diagram (MOF tier & direct-contractor flow were folded/deferred).
- `FS as per FAPAD Format _Updated.xlsx` — target financial-statement format (FAPAD = Foreign Aided Project Audit Directorate). Feeds Phase 5 reporting design.
- `DEVELOPMENT.md` — local setup notes.

## Current implementation state

Phases 0–4 shipped and committed. Phase 4.5 (FIFO tranche ledger) and Phase 4.6 (contracts + multi-funder AP split + proportional payment guard) are **implemented in code but uncommitted** as of this writing — the module manifest is at `19.0.6.0.0` and includes the new models/views. No production data yet; migration for 4.5/4.6 was a clean break (`lged_funder_id` on `account.move` removed, replaced by `lged_contract_id`).

Phase 5 (reporting/dashboards, consolidation) and Phase 6 (UAT + rollout) are pending. Phase 7 (GoB Revenue Budget) and Phase 8 (Direct ADB→international-contractor payments; `wa_type='direct'` reserved and blocked on create) are deferred and not designed.

## Repository layout

- `addons/lged_donor_funds/` — the only custom module. Odoo 19 Enterprise itself is **not** vendored (Enterprise addons aren't redistributable). `docker-compose.yml` has been deleted from the repo; local runs go via an Odoo checkout on the host (see `docs/DEVELOPMENT.md` for the older Docker-based setup that the file described).
- `docs/` — the three specs above plus reference material.

Module structure:
```
addons/lged_donor_funds/
├── models/
│   ├── withdrawal_application.py  (lged.withdrawal.application — typed: advance/replenishment/direct)
│   ├── fund_release.py            (lged.fund.release — PMU→PIU dual-post via Due-from/Due-to)
│   ├── contract.py                (lged.contract + lged.contract.funder.contribution)
│   ├── bdt_tranche.py             (lged.funder.bdt.tranche + lged.funder.bdt.consumption; FIFO engine)
│   ├── account_move_lged.py       (PIU vendor bill: contract link + multi-funder AP split)
│   ├── account_payment_lged.py    (account.payment.register: proportional per-funder guard)
│   └── account_payment_hook.py    (account.payment: post → FIFO consume; draft → reverse consumptions)
├── wizards/                       (pmu_setup, company_setup CSV, wa_receipt with rate+tranche)
├── data/                          (analytic_plans_data.xml — Funder/Project plans; ir_sequence_data.xml)
├── security/ir.model.access.csv
└── views/                         (per-model views + menus.xml)
```

## Common commands

```bash
# Update the module after code changes (against an Odoo 19 install with this addon path added)
odoo -d <db> -u lged_donor_funds --stop-after-init

# Tests (none written yet — FIFO reversal correctness would be the first candidate)
odoo -d <db> --test-enable -u lged_donor_funds --stop-after-init
```

The module only depends on Community `account` + `analytic`. Enterprise features (Studio, Consolidation) are only for Phase 5 reporting.

## Architecture — what future changes must respect

These are **decisions**, not defaults. Diverging from them breaks the funder-segregation guarantee that is the whole point of the project. Every one has a rejected-alternative rationale documented in `docs/project_system_design.md §11`.

1. **Multi-company, truly separate.** PMU is the parent `res.company`; each of the 42 PIUs is a **child company**, not a branch and not an analytic dimension. Odoo Branches were explicitly ruled out because they force a shared COA/currency/fiscal locks. Cross-company user access is **not** automatic — bulk-assign via `res.users.company_ids` (the setup wizard does this).

2. **Funder segregation is structural + analytic.** Structural: per-company funder-tagged bank journals/GL accounts (ADB / IFAD / GON). Analytic: Odoo 19 multi-plan distribution with two independent global plans — **Funder** and **Project**. In v19 `account.analytic.plan` has no `company_id` (plans are inherently cross-company; scoping lives on `applicability_ids`), and the accounts under them are seeded with `company_id` blank so the same accounts are usable for reporting across all 43 companies. Any new model touching money must carry both analytic tags on its journal lines (BR-2).

3. **PMU → PIU transfers use a Due-To/Due-From clearing pattern, not inter-company SO/PO/invoice.** Odoo's inter-company automation is for commercial trade; this is treasury movement. `lged.fund.release.action_confirm` atomically posts both halves via `sudo().with_company()`. Fund releases do **not** touch the FIFO ledger — BDT is still inside LGED's books.

4. **The Withdrawal Application is the audit spine.** `lged.withdrawal.application` is typed (`advance | replenishment | direct`) with a `(date_from, date_to)` coverage window. State machine: `draft → submitted → approved → funds_received` (plus `cancelled`; `funds_received` is terminal). `direct` is enum-reserved for Phase 8 and blocked on create. Advance amounts are user-entered; **Replenishment amounts are auto-computed** from FIFO consumption of paid PIU vendor bills within the coverage window (see §5 below).

5. **FIFO BDT tranche ledger is the source of truth for replenishment.** `lged.funder.bdt.tranche` (one per receipt, immutable rate) + `lged.funder.bdt.consumption` (one per paid AP line, per tranche it took from). Consumption is FIFO by `receipt_date` per `(funder, project, pmu_company)` — funders, projects, and PMU companies never share stacks (BR-13). Rates are **user-entered on the receipt wizard** (bank advice is authoritative — do not pull from `res.currency.rate`, that's for on-screen conversion only). Rates and USD amounts on a tranche are **immutable once consumed** (BR-14 — enforced in `bdt_tranche.py::write`); corrections go via cancel+redo, not edits.

6. **PIU vendor bills go through contracts.** `lged.contract` per `(partner, PIU)` with `funder_contribution_ids` summing to 100% (±0.01). Zero-percentage funders are legal (BR-11). Every PIU vendor bill requires an active contract for the same `(partner, company)`. On post, `account_move_lged.py::action_post` (a) tags expense lines with a multi-funder analytic distribution built from the contract, (b) tags tax lines with GOB, (c) **splits the AP line into one line per non-zero funder** (Option B — cleaner per-funder reconciliation than a single multi-key line). Contract validity is **soft** (BR-12: out-of-range invoice_date warns via chatter, doesn't block).

7. **Payment guard is proportional.** `account.payment.register._create_payments` requires that the payment amount equals `bill_net × contract.funder_pct(journal_funder_code)` within currency rounding, and that the journal's funder token maps to a non-zero-percent funder in the contract. Funder detection is a substring match of `("ADB","IFAD","GON")` against `journal.name` — brittle to renames but journals are deterministic-named by the wizards.

8. **Payment posting triggers FIFO consumption.** `account_payment_hook.py::action_post` calls `_consume_fifo` for each reconciled bill AP line. `action_draft` (unreconcile) calls `_reverse_consumptions_for_payment` to restore `tranche.remaining_bdt` — **but** it raises if any consumption has been included in a submitted Replenishment WA (would falsify the WA). Cancel the WA first or post a corrective entry.

9. **Bulk company creation is a first-class feature.** `lged.pmu.setup.wizard` (one-time) + `lged.company.setup.wizard` (CSV: `district_code,district_name`) create 43 companies with funder-tagged journals, GOB tax scaffolding, and user access grants. Both wizards are **idempotent** (grow-only, `ensure_*` helpers in `setup_helpers.py`); preserve that on any change (BR-7).

## Module conventions specific to this codebase

- Domains on funder/project fields use `[('plan_id.name', '=', 'Funder'|'Project')]` — the plans are seeded by `data/analytic_plans_data.xml`. Plans in Odoo 19 have no `company_id` field (**don't add one — it will fail install**); analytic accounts under them are seeded with `company_id` deliberately blank. Don't add `company_id` to those account records either (BR-8).
- Funder-plan domains for WAs, tranches, and contract contributions further restrict to `('name', 'in', ['ADB','IFAD','GON'])` — GOB is a funder-plan account but is not a fund source; it tags tax lines only.
- `lged.fund.release.destination_company_id` domain is `[('parent_id', '=', source_company_id)]` and `_check_companies_differ` blocks self-transfer.
- `lged.contract.company_id` **must be a PIU** (`parent_id != False`, enforced by `_check_piu_company`). Contracts are signed at PIU level with local vendors.
- GL codes: PMU `109xxx` + `209xxx`, PIU `119xxx` + `209xxx`, GOB `129xxx`. Odoo 19 enforces per-company code uniqueness, so PMU and PIU use different ranges for the same purpose (see `wizards/setup_helpers.py::FUNDER_ACCOUNT_CODES`).
- Currency defaults: WA → USD, fund release → BDT, tranche stores both.
- The three funders are hard-coded in `FUNDER_CODES = ("ADB", "IFAD", "GON")` in `wizards/setup_helpers.py`. Adding a fourth requires: (a) code entry there, (b) new codes in `FUNDER_ACCOUNT_CODES`, (c) new `account.analytic.account` under the Funder plan in `data/analytic_plans_data.xml`, (d) re-run PMU + PIU wizards on every existing company (BR-9).
- **NFR-7 invariant**: for any `(funder, project, pmu_company)`, `sum(tranche.bdt_amount) − sum(consumption.bdt_consumed) == sum(tranche.remaining_bdt)`. Any code that touches tranches or consumptions must preserve this — it's the FIFO ledger consistency check.
- Tranche and consumption ACLs are **read-only for all users** (managers included). They're system-managed via `sudo()` from the receipt wizard and payment hook. Preserve this; UI mutation would risk NFR-7.

## Global conventions from parent CLAUDE.md files

`~/Documents/CLAUDE.md` and `~/Documents/odoo19/CLAUDE.md` apply here — notably: verify `pyenv version` shows Python 3.12.x before running Odoo commands, use virtualenvs (never global installs), and follow the Odoo 19 manifest format (`version: '19.0.x.y.z'`, explicit `license`, etc.).
