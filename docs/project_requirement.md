# LGED Donor Fund Tracking — Project Requirements

> **Audience:** engineering + client stakeholders. Purpose: capture *what the system must do and why*, precisely enough to build from scratch and to validate against.
>
> **Companion docs:** `project_system_design.md` (the *how* — models, workflows, chart of accounts), `IMPLEMENTATION_PLAN.md` (the *when* — phased delivery).

---

## 1. Purpose

Build an Odoo 19 Enterprise customization that tracks donor project money end-to-end for LGED (Local Government Engineering Department, Bangladesh) across the flow **Funders → PMU → 42 district PIUs → Contractors**, such that at the end of any date range the system can produce the **FAPAD-format Project Financial Statement** (`docs/FS as per FAPAD Format _Updated.xlsx`) with no manual data assembly.

The FAPAD workbook is the definitive deliverable. Every model, dimension, and business rule in this document exists to make one or more cells of that workbook computable from posted transactions.

---

## 2. The Deliverable — FAPAD Financial Statements

The system must produce, on demand for any user-chosen `[date_from, date_to]`, a workbook matching the FAPAD template with these sheets:

| Sheet | What it shows | System data source |
|---|---|---|
| **Financial Statements** | Resources (opening + period + closing) by funding source; expenditure by BD government code; cash closing by account type | GL trial-balance rollup |
| **Sources and Uses of Funds** | Actual vs. Budget financing and expenses, period + cumulative | GL + Budget model |
| **Project Activity & Budget** | Actual vs. Budget expenses by ADB Category (1–10 + Deputation + O&M), DP-side | GL + Budget model |
| **Cash Flows** | Opening cash + receipts − expenses = closing cash | GL |
| **Notes-1** | Bank balances by instrument by account type by district (42 × 3 matrix); GOB & DP funding receipt registers | Bank journal balances + WA register + GOB register |
| **Notes-2** | Expenses from GOB (§9) and from DP (§10), by category, actual vs budget | GL rollup by category + Budget model |
| **Notes-3** | Reconciliation of DP expenses by funding method (SOE / Direct / Imprest / Others) × category | WA register + GL rollup |
| **Notes-4** | Register of Withdrawal Applications (SOE, Imprest Replenishment, Direct, Advance) with per-category breakdown | WA + WA category lines |
| **Notes-5** | Expenses from "other resources" (consultant fee, operating cost, others) | GL |
| **Notes-6 / Notes-6(2)** | Project implementation % (spent/budget) by category, DP-only and DP+GOB | GL + Budget model |

All monetary values on the sheets are presented in **Lac BDT** (1 Lac = 100,000 BDT); the database stores raw BDT. Conversion happens only at the presentation layer.

BDT→USD conversion for balance-sheet presentation uses a single **manually-entered reporting rate** (see §5.10). This is distinct from historical FIFO rates used for replenishment.

---

## 3. Business Context

### 3.1 Entities

| Entity | Count | Role |
|---|---|---|
| Funder instruments | 3 | Sources of donor money that flow through Odoo. See §3.2. |
| GOB (Government of Bangladesh) | 1 | Co-finances the project; money flows via iBAS++ outside Odoo. Tracked here as memo entries only. Also tags domestic tax liabilities (VAT, AIT). |
| PMU (Project Management Unit) | 1 | Plans projects, submits Withdrawal Applications (WAs) to ADB, receives USD, converts to BDT, releases to PIUs. Parent Odoo company. |
| PIU (Project Implementation Unit) | 42 | One per district. Signs contracts with vendors, executes projects, pays contractors. Child Odoo company of PMU. |
| Contract | N | Signed agreement between a PIU and a vendor. Fixes the funder split, project, and category for every bill under it. |
| Contractor | N | Vendor paid by a PIU under a contract. Standard `res.partner`. |

**Funder instruments** (in-scope, money-flow-tracked in Odoo):

| Code | Display name | Real-world reference |
|---|---|---|
| `ADB_L` | ADB Loan 4346 | ADB Loan No. 4346-BAN(COL), USD 106M |
| `ADB_G` | ADB Grant 0906 (GoN) | ADB Grant No. 0906-BAN(EF) — Netherlands funding channelled through ADB, USD 17.8M |
| `IFAD` | IFAD Loan 2000004259 | IFAD Loan No. 8456, USD 42.98M |
| `GOB` | Government of Bangladesh | Co-finance via iBAS++ (memo-only in this system) |

### 3.2 Money flow (in scope)

```
     ┌─────────────────────────┐    USD    ┌──────────┐
     │ ADB (channel for all 3  │──────────▶│  PMU     │
     │ DP instruments)         │           │          │
     └─────────────────────────┘           │  1. Receive USD to per-instrument
                                            │     Designated Account (DA)
                                            │
                                            │  2. Convert USD → BDT at bank
                                            │     rate; capture rate as
                                            │     FIFO tranche
                                            │
                                            │  3. Transfer BDT to per-instrument
                                            │     PMU Project Account (PA)
                                            └──────┬───┘
                                                   │ BDT (Fund Release)
                                                   ▼
                                            ┌──────────┐
       (iBAS++ / GOB)     memo entries      │  PIU     │  (42 districts)
       ────────────────────────────────────▶│          │
                                            │  4. Receive BDT from PMU
                                            │  5. Sign contracts with vendors,
                                            │     fixing (funder split, project,
                                            │     category)
                                            │  6. Post bills against contracts;
                                            │     AP splits per funder
                                            │  7. Pay per funder from that
                                            │     funder's PA journal
                                            │        → consumes PMU tranche
                                            │          FIFO by receipt date
                                            └──────┬───┘
                                                   │ BDT
                                                   ▼
                                            ┌──────────┐
                                            │ Vendors  │
                                            └──────────┘
```

**Detailed steps:**

1. PMU submits a **Withdrawal Application (WA)** to ADB. Three types:
   - `advance` — planned future spend for a project period; USD amount user-entered.
   - `replenishment` — reimbursement for BDT already spent; USD amount **auto-computed** from FIFO valuation of prior BDT receipts consumed by paid PIU bills within the WA's coverage window.
   - `direct` — enum value reserved; direct international-contractor payments are out of scope.

2. ADB disburses USD into the funder-specific **Designated Account (DA)** in the PMU company (one DA per DP instrument).

3. PMU records the receipt with the **manually-entered USD→BDT bank rate** for that receipt. This creates a **BDT tranche** in the FIFO ledger, keyed on `(instrument, project, PMU company)`, with the rate immutable thereafter.

4. PMU converts USD to BDT via native Odoo Internal Transfer into the instrument-specific PMU **Project Account (PA)**.

5. PMU releases BDT to a PIU's matching instrument-specific PA via a **Fund Release** document (dual-posted, cross-company; Due-from-PIU ↔ Due-to-PMU clearing pattern). Fund Releases do not touch the FIFO ledger — BDT is still inside LGED's books.

6. PIU signs a **Contract** with a vendor fixing:
   - the funder split (each instrument's contribution %, summing to 100),
   - the project,
   - the ADB category (Cat 1–10, Deputation, or O&M).

7. PIU records a vendor bill against the contract. On posting:
   - Expense/product lines get a **multi-plan analytic distribution**: `{funders: contract %s, project: 100, category: 100}`.
   - Tax lines (VAT, AIT) get GOB analytic tag (100%).
   - The vendor Accounts Payable line is **split into one line per non-zero funder**, each tagged 100% Funder + 100% Project + 100% Category.

8. Payment happens per funder journal: each funder pays `bill_net × funder_pct` from that funder's PA journal. On post, the paid BDT amount **consumes FIFO tranches** from the PMU tranche stack for that `(instrument, project)`. Subsequent Replenishment WAs measure exactly this consumption.

9. **GOB fund flow parallel track:** GOB disburses to the project via iBAS++ (outside Odoo). GOB receipts, refunds, and expenses are recorded as **memo entries** in Odoo — `lged.gob.disbursement` documents on the fund-source side, GOB-analytic-tagged bill lines on the expense side. GOB never appears on a bank journal in this system.

### 3.3 What this system records vs. what happens externally

| Event | Recorded in this system? | Source of truth |
|---|---|---|
| ADB disbursement to PMU DA | Yes (Odoo bank journal) | This system |
| USD → BDT conversion at PMU | Yes (Internal Transfer + tranche) | This system (rate is bank advice) |
| PMU → PIU fund transfer | Yes (Fund Release document) | This system |
| PIU vendor bill and payment | Yes (contract-based bill + payment) | This system |
| GOB disbursement to project | **Memo only** | iBAS++ |
| GOB refund to Treasury | **Memo only** | iBAS++ |
| Tax remittance (VAT, AIT) to NBR | Not modelled | External government process |

---

## 4. Tracking Dimensions

Every money-touching journal line must carry the analytic tags required to reconstruct the FAPAD report. Four independent analytic plans exist:

| Plan | Values | Required on |
|---|---|---|
| **Funder** | `ADB_L`, `ADB_G`, `IFAD`, `GOB` | Every posted line arising from LGED documents (donor lines carry a DP instrument; tax lines carry GOB) |
| **Project** | User-created (one per project) | Every LGED-originated line |
| **Category** | Cat 1..10, `Staff on Deputation`, `O&M` | Every expense-side LGED line (bill expense line, memo GOB expense) |
| **BD Expense Code** *(derived, not a plan)* | 8 codes: Pay of Officers, Pay of Establishment, Allowances, Supply & Services, Repair & Maintenance, Purchase of Asset, Land Acquisition, Civil Works | Derived from Category via a mapping on the Category analytic account (`fapad_bd_code` field) |

The Funder plan's `GOB` account is a legal value for expense lines and tax lines but never appears on a DP-instrument bank journal or a FIFO tranche.

All four plans have `company_id = NULL` (cross-company). Their accounts have `company_id = NULL` too. This is a hard constraint of the reporting design — the FAPAD report aggregates across all 43 companies.

---

## 5. Functional Requirements

### 5.1 Company & user setup

**FR-CS-1 (PMU setup).** A one-time wizard shall configure the PMU company with, for each DP instrument (`ADB_L`, `ADB_G`, `IFAD`):
- USD Designated Account GL + `PMU {code} DA (USD)` bank journal,
- BDT Project Account GL + `PMU {code} PA (BDT)` bank journal,
- Due-from-PIU clearing GL,
- Donor Advance Payable GL.

Also: activate USD and BDT currencies, wire an Exchange Difference journal, create GOB-side accounts (GOB Advance Payable, GOB Memo clearing) and a GOB Memo journal (type `general`) — no GOB bank journal.

Idempotent: re-running fills gaps, never duplicates.

**FR-CS-2 (Bulk PIU setup).** A wizard shall accept a CSV (`district_code, district_name`) and, for each row:
- Create `LGED PIU - {district_name}` as a **child** company of the PMU.
- For each DP instrument, create the PIU's `{district_code} {code} PA (BDT)` bank journal + BDT PA GL + Due-to-PMU GL.
- Create GOB tax scaffolding: AIT Payable, VAT Input, VAT Payable, GOB Cash GL, GOB bank journal, VAT 15% + AIT 10% tax records.
- Optionally add specified users to the new company's `company_ids`.
- Skip districts whose PIU already exists under the same parent (idempotent).

**FR-CS-3.** Setup wizards restricted to `account.group_account_manager`.

### 5.2 Funder & analytic scaffolding

**FR-AN-1.** The `Funder`, `Project`, and `Category` analytic plans shall be seeded on module install. All three have `company_id` blank.

**FR-AN-2.** The `Funder` plan shall be seeded with 4 accounts: `ADB_L`, `ADB_G`, `IFAD`, `GOB`. All have `company_id` blank. The plan enforces that at most one funder analytic tag appears on any single distribution.

**FR-AN-3.** The `Category` plan shall be seeded with 12 accounts: `Cat 1 — Infrastructure Works`, `Cat 2 — Vehicles, Equipment, Machinery & Packaging`, `Cat 3a — Capacity Development & Training`, `Cat 3b — Capacity Development & Support for Agribusiness & Livelihoods`, `Cat 3c — Innovation Studies & Pilots`, `Cat 4 — MIS upgrade, baseline & water quality monitoring`, `Cat 5 — Consulting Services`, `Cat 6 — Compensation (Land Acquisition)`, `Cat 7 — Resettlement Surveys and Plans`, `Cat 8 — Project Management`, `Cat 9 — Project Office Rent`, `Cat 10 — Financial Audits`, `Staff on Deputation`, `O&M`. Each carries an `fapad_bd_code` field selecting one of the 8 BD Expense Codes.

**FR-AN-4.** The `Project` plan is not seeded — users create project analytic accounts as needed.

### 5.3 Withdrawal Application (WA)

**FR-WA-1 (Model).** `lged.withdrawal.application` fields:
- `name` (auto-sequence `WA/YYYY/NNNN`),
- `wa_type` (`advance` | `replenishment` | `direct` — direct blocked on create),
- `date` (submission date),
- `date_from`, `date_to` (coverage window; `date_from ≤ date_to`),
- `company_id` (PMU),
- `funder_analytic_account_id` (required; DP instrument only — GOB excluded),
- `project_analytic_account_id` (required),
- `currency_id` (default USD),
- `requested_amount` (USD),
- `received_amount` (set by receipt wizard),
- `usd_bdt_rate_at_receipt` (set by receipt wizard),
- `category_line_ids` (One2many; each `(category_analytic_account_id, amount_usd)`),
- `tranche_id` (set by receipt wizard),
- `consumption_ids` (Replenishment: the consumptions summed to compute amount),
- `move_id` (set by receipt wizard),
- `state`, `notes`.

**FR-WA-2 (Types).**
- `advance` — `requested_amount` user-entered.
- `replenishment` — `requested_amount` auto-computed from FIFO consumptions in `[date_from, date_to]` not previously replenished. User may override before submission.
- `direct` — `create()` raises `UserError` (out of scope).

**FR-WA-3 (Category lines).** `category_line_ids` sum must equal `requested_amount` (±0.01 tolerance). Enforced on state transition `draft → submitted`. Feeds Notes-4 category breakdown.

**FR-WA-4 (State machine).** `draft → submitted → approved → funds_received` (terminal). `cancelled` reachable from `draft` / `submitted` / `approved`. `funds_received` is terminal — no reset, no cancel.

**FR-WA-5 (Fund receipt).** From an approved WA, a receipt wizard shall accept `(receipt_date, bank_journal_id, received_amount USD, usd_bdt_rate)` and on confirm:
- Post `Dr. Designated Account – {instrument} / Cr. Donor Advance Payable – {instrument}` for `received_amount` USD, tagged Funder + Project.
- Create a `lged.funder.bdt.tranche` with `(instrument, project, PMU, receipt_date, usd_amount, usd_bdt_rate, bdt_amount = usd × rate, remaining_bdt = bdt_amount)`.
- For Replenishment: link the WA's summed consumptions via `replenished_by_wa_id` so they cannot be double-counted.
- Set WA `state = funds_received`, populate `move_id`, `tranche_id`, `received_amount`, `usd_bdt_rate_at_receipt`.

**FR-WA-6 (Smart buttons).** WA form shall show buttons to open: the posted bank receipt entry, the created tranche, and (Replenishment only) the linked consumption records.

### 5.4 Fund Release (PMU → PIU)

**FR-FR-1 (Model).** `lged.fund.release` fields:
- `name` (auto-sequence `FR/YYYY/NNNN`),
- `date`,
- `withdrawal_application_id` (optional; domain filters by funder + project + `state = funds_received`),
- `source_company_id` (must be PMU; `parent_id = False`),
- `destination_company_id` (must be a PIU child of source; `parent_id = source_company_id`),
- `funder_analytic_account_id` (DP instrument),
- `project_analytic_account_id`,
- `currency_id` (default BDT),
- `amount`,
- `pmu_move_id`, `piu_move_id` (set on confirm),
- `state`, `notes`.

**FR-FR-2 (Constraint).** Source ≠ destination.

**FR-FR-3 (State machine).** `draft → confirmed` (with reversal path `confirmed → cancelled` that reverses both moves).

**FR-FR-4 (Atomic dual-post).** `action_confirm` shall, in one transaction, post two balanced journal entries tagged Funder + Project on every line:
- **PMU side** (in `source_company_id`): `Dr. Due from PIU – {instrument} / Cr. BDT Project Account – {instrument}`.
- **PIU side** (in `destination_company_id` via `sudo().with_company()`): `Dr. BDT Project Account – {instrument} / Cr. Due to PMU – {instrument}`.

Both entries share the same `ref` = FR name.

**FR-FR-5 (No FIFO impact).** Fund Releases do not create or consume tranches. BDT stays inside LGED's books.

### 5.5 Contracts

**FR-CT-1 (Model).** `lged.contract` fields:
- `name` (auto-sequence `CT/YYYY/NNNN`),
- `partner_id` (vendor),
- `company_id` (must be a PIU: `parent_id != False`),
- `date_from`, `date_to`,
- `project_analytic_account_id` (required — every contract is pinned to one project),
- `category_analytic_account_id` (required — every contract has one ADB category),
- `funder_contribution_ids` (One2many `(funder_analytic_account_id, percentage)`),
- `state` (`draft` | `active` | `terminated`),
- `bill_ids`, `total_billed`, `notes`.

**FR-CT-2 (Contribution).** `funder_analytic_account_id` domain: DP instruments only (GOB excluded — GOB never funds a vendor contract directly). `percentage` between 0 and 100. A funder with 0% is legal (explicit "does not contribute").

**FR-CT-3 (Sum).** Sum of contribution percentages must equal 100 (±0.01), enforced when `state = active`.

**FR-CT-4 (Uniqueness).** One row per funder per contract. Multiple contracts per `(partner, PIU)` are allowed (renewals, amendments).

**FR-CT-5 (State machine).** `draft → active → terminated`. Reset from `active` to `draft` only if no bills reference the contract. Terminated contracts stay referenceable by existing bills but cannot back new bills.

### 5.6 PIU vendor bill & payment

**FR-VB-1 (Fields on `account.move`).**
- `lged_contract_id` — required for posting any PIU vendor bill (`move_type in ('in_invoice','in_receipt')` and `company_id.parent_id != False`). Domain: `(company_id, partner_id)` match, `state = active`.
- `lged_project_id` — defaults from contract (readonly once set).
- `lged_category_id` — defaults from contract (readonly).
- `lged_is_piu` — computed from `company_id.parent_id`.

**FR-VB-2 (Post-time behaviour).** On `action_post()` for a PIU vendor bill with `lged_contract_id`:
1. Expense/product lines: `analytic_distribution = { funder_i: pct_i for each non-zero funder, project_id: 100, category_id: 100 }`.
2. Tax lines: `analytic_distribution = { GOB: 100 }`.
3. Vendor payable line **split into N lines**, one per non-zero funder: each `amount = bill_net × funder_pct`, `analytic_distribution = { funder_i: 100, project: 100, category: 100 }`. Last line absorbs rounding residue.
4. Validity check: if `invoice_date` outside `contract.date_from → date_to`, log a non-blocking warning on chatter.

**FR-VB-3 (Payment guard).** `account.payment.register._create_payments()` shall enforce, when the bill(s) being paid share a `lged_contract_id`:
- All bills must reference the same contract (else `UserError`).
- The chosen journal's name must contain exactly one instrument token (`ADB_L`, `ADB_G`, `IFAD`) — token-aware match (not substring — must handle `ADB_L` vs `ADB_G` disambiguation).
- The funder's contract percentage must be > 0.
- `payment.amount == sum_over_bills(bill_net × funder_pct)` within currency rounding.

**FR-VB-4 (Post-payment FIFO trigger).** On successful `account.payment.action_post()`:
- For each reconciled bill AP line whose bill has a `lged_contract_id` and whose company is a PIU, extract `(funder, project)` from the AP line's `analytic_distribution` and `pmu_company = company.parent_id`.
- Call the FIFO engine to consume `abs(line.balance)` BDT from that `(funder, project, pmu_company)` tranche stack.

**FR-VB-5 (Unreconcile reversal).** On `account.payment.action_draft()`, before setting to draft: reverse all consumptions tied to the payment and restore each tranche's `remaining_bdt`. Blocked with `UserError` if any consumption has been included in a submitted Replenishment WA — cancel the WA first.

### 5.7 FIFO BDT tranche ledger

**FR-FIFO-1 (Tranche).** `lged.funder.bdt.tranche` fields:
- `name` (auto-sequence `TR/YYYY/NNNN`),
- `funder_analytic_account_id` (DP instrument only),
- `project_analytic_account_id`,
- `pmu_company_id` (must have `parent_id = False`),
- `receipt_date` (FIFO key),
- `usd_amount` (required, > 0, immutable),
- `usd_bdt_rate` (required, > 0, immutable),
- `bdt_amount` (stored computed `= usd × rate`),
- `remaining_bdt` (mutable — decremented by consumptions),
- `source_wa_id`,
- `state` (`open` | `depleted` — computed).

**FR-FIFO-2 (Immutability).** Once `consumption_ids` exist, writes to `usd_amount`, `usd_bdt_rate`, `receipt_date`, `funder_analytic_account_id`, `project_analytic_account_id`, `pmu_company_id`, or `source_wa_id` raise `UserError`. Rate corrections are done by cancelling the source WA (which reverses the tranche and any consumptions) and re-doing the receipt.

**FR-FIFO-3 (Consumption).** `lged.funder.bdt.consumption` fields:
- `tranche_id`, `payment_id`, `move_line_id` (the paid AP line),
- `funder_analytic_account_id`, `project_analytic_account_id` (denormalized for query speed),
- `payment_date` (denormalized),
- `bdt_consumed` (> 0),
- `usd_equivalent` (stored computed `= bdt_consumed / tranche.usd_bdt_rate`),
- `replenished_by_wa_id` (set when included in a submitted Replenishment WA).

**FR-FIFO-4 (Algorithm).** Given `(funder, project, pmu_company, bdt_amount)`:
1. Fetch open tranches for that key, ordered by `receipt_date ASC, id ASC`.
2. Consume greedily: for each tranche, `take = min(tranche.remaining_bdt, remaining_to_consume)`; create a Consumption record for `take`; decrement `tranche.remaining_bdt` by `take`.
3. Repeat until `remaining_to_consume == 0` or tranches exhausted.
4. If tranches exhaust with residue → `UserError("Insufficient tranches for {funder}/{project}: short by {residue} BDT.")`.

**FR-FIFO-5 (Replenishment auto-calc).** For a Replenishment WA, `requested_amount = sum(usd_equivalent)` over consumptions where:
- `funder_analytic_account_id = WA.funder`,
- `project_analytic_account_id = WA.project`,
- `payment_date in [WA.date_from, WA.date_to]`,
- `replenished_by_wa_id is NULL`.

Recomputable on demand from a "Recompute" button while WA is draft.

### 5.8 GOB memo disbursement

**FR-GOB-1 (Model).** `lged.gob.disbursement` fields:
- `name` (auto-sequence `GOB/YYYY/NNNN`),
- `date`,
- `company_id` (PMU),
- `project_analytic_account_id` (required),
- `direction` (`receipt` | `refund`),
- `amount_bdt` (> 0),
- `notes`,
- `memo_move_id` (set on post),
- `state` (`draft` | `posted` | `cancelled`).

**FR-GOB-2 (Post).** `action_post()` shall create a memo journal entry in the GOB Memo (general) journal:
- Direction `receipt`: `Dr. GOB Cash / Cr. GOB Advance Payable` for `amount_bdt`.
- Direction `refund`: `Dr. GOB Advance Payable / Cr. GOB Cash` for `amount_bdt`.

Both lines tagged `{ GOB: 100, project: 100 }`. No category (receipts have no category). No FIFO impact (GOB never enters the tranche ledger).

**FR-GOB-3 (Cancellation).** `action_cancel()` from `posted` reverses the memo move via Odoo's native reversal.

**FR-GOB-4 (Reporting.)** GOB disbursement records feed the FS "Government of Bangladesh" resource row and Notes-1 §6 (Disbursement by GOB / Less: Refund to GOB).

### 5.9 Budget

**FR-BG-1 (Model).** `lged.category.budget` fields:
- `funder_analytic_account_id` (any funder — including GOB),
- `project_analytic_account_id`,
- `category_analytic_account_id`,
- `date_from`, `date_to` (the period this budget line covers),
- `currency_id` (BDT or USD),
- `budget_amount`,
- `notes`.

**FR-BG-2 (Reporting rollup).** For any FAPAD report `[report_from, report_to]`:
- A budget line contributes to the report if `[date_from, date_to]` overlaps `[report_from, report_to]`.
- The contributing amount is prorated by overlap days if the line straddles the report boundary (linear pro-rata). Simpler alternative: no pro-rata, whole line counts if any overlap — decide during design; default to pro-rata for FS accuracy.

**FR-BG-3 (Access).** `account.group_account_manager` only.

### 5.10 FAPAD export

**FR-RP-1 (Wizard).** `lged.report.fapad.wizard` fields:
- `date_from`, `date_to` (required — no fiscal year assumption; any range),
- `project_analytic_account_id` (required — report is per-project),
- `reporting_fx_rate_bdt_per_usd` (required, manual entry — the rate quoted on the report body),
- `include_gob` (default True),
- `output_format` (`xlsx`).

**FR-RP-2 (Output).** On confirm, produces an XLSX workbook with exactly the sheet structure of `docs/FS as per FAPAD Format _Updated.xlsx`. All numeric cells are computed from posted transactions and budget records — no manual data entry required.

**FR-RP-3 (Presentation rules).**
- All BDT amounts divided by 100,000 (presented in Lac BDT).
- USD amounts shown at the entered `reporting_fx_rate` for balance-sheet conversion.
- FIFO tranche USD equivalents remain at historical rates (do not use the reporting rate for tranche valuation).
- Opening balance = balance as of `date_from - 1`. Current period = `[date_from, date_to]`. Cumulative closing = balance as of `date_to`.
- Notes-1 §5 renders one row per `(district, DP instrument)` combining bank-journal balances. Uses the `district_code` and `district_name` provided at PIU setup.

**FR-RP-4 (Repeatability).** Same inputs must produce identical output (deterministic). Reruns overwrite the last-produced file for the same `(project, date_from, date_to)` scope (or user chooses "download as new").

---

## 6. Business Rules & Invariants

**BR-1 (Funder non-mixing).** No journal-entry line may reference an account or journal belonging to funder A while carrying a Funder-plan analytic tag of funder B. Enforced structurally (per-funder journals/GLs) and by the setup wizards' naming conventions.

**BR-2 (Analytic completeness).** Every LGED-originated posted line carries the analytic tags its role requires:
- DP receipts/releases: Funder (DP instrument) + Project.
- PIU vendor bill expense lines: Funder(s) split + Project + Category.
- PIU vendor bill tax lines: GOB (no project, no category).
- PIU vendor AP split lines: Funder + Project + Category.
- GOB memo lines: GOB + Project.

**BR-3 (Cross-company transfers PMU→child only).** `lged.fund.release.destination_company_id.parent_id == source_company_id`.

**BR-4 (WA is the receipt spine).** Every DP fund receipt posts against an approved WA, links via `move_id`, and creates a tranche via `tranche_id`.

**BR-5 (Payment respects contract split).** Payment amount from journal J for bill B must equal `B.bill_net × B.contract.funder_pct(J.funder_token)` within currency rounding.

**BR-6 (State irreversibility).** `WA.funds_received`, `FR.confirmed`, `Contract.terminated`, and `GOB.posted` are committed states. Reversing FR uses native Odoo reversal (never deletes). Reversing GOB memo uses native reversal.

**BR-7 (Idempotent setup).** Re-running any setup wizard against a partially-configured company fills gaps without duplicating accounts, journals, taxes, or companies.

**BR-8 (Cross-company analytics).** Funder, Project, and Category plans and their accounts are seeded with `company_id = NULL`. Adding `company_id` to these will break install (Odoo 19 removed `company_id` from `account.analytic.plan`).

**BR-9 (Funder codes are code-level).** `FUNDER_CODES = ("ADB_L", "ADB_G", "IFAD", "GOB")` in `wizards/setup_helpers.py`. Adding a new instrument requires: (a) code entry, (b) new codes in `FUNDER_ACCOUNT_CODES`, (c) new `account.analytic.account` under the Funder plan, (d) re-run PMU + PIU wizards on every existing company. GOB stays memo-only unless the code additionally wires bank journals for it.

**BR-10 (Contract required for PIU bills).** PIU vendor bills cannot post without an active contract for the same `(partner, company)`.

**BR-11 (Contract percentages sum to 100).** Enforced when `contract.state = active`. Zero-percentage funders allowed.

**BR-12 (Contract validity is soft).** Bills posted outside `contract.date_from → date_to` produce a chatter warning; posting is not blocked.

**BR-13 (FIFO scope).** Tranche stacks are per `(funder, project, pmu_company)`. Funders/projects/PMUs never share stacks.

**BR-14 (Historical rates immutable).** A tranche's `usd_bdt_rate` is set at receipt time and never edited. Rate corrections go via cancel+redo.

**BR-15 (No BDT spent that wasn't received).** FIFO consumption raises `UserError` if a payment would consume more BDT than the tranche stack holds for its `(funder, project)`.

**BR-16 (No double-replenishment).** A consumption record is included in at most one Replenishment WA (enforced by `replenished_by_wa_id`). Guarantees total USD requested across all replenishments equals the historical-rate value of all spent BDT for that `(funder, project)`.

**BR-17 (Category on contract).** Every PIU vendor bill inherits its Category from its contract. Bills cannot override category. Contracts spanning multiple categories require splitting into multiple contracts.

**BR-18 (GOB never on bank journals).** No `res.company` has a GOB-instrument bank journal in this system. GOB is a Funder-plan analytic value used for tax lines, GOB memo entries, and expense-line tagging when GOB co-finances (which is currently modelled only via memo, not via contract split — GOB is not on the funder contribution list).

**BR-19 (Report rate ≠ FIFO rate).** The manually-entered `reporting_fx_rate_bdt_per_usd` in the FAPAD wizard is presentation-only. It must never write back to `res.currency.rate` or influence FIFO valuation.

---

## 7. Non-Functional Requirements

**NFR-1 (Auditability).** Every state transition on WA, Fund Release, Contract, and GOB Memo is tracked via `mail.thread`. Every posted move carries `ref = source_document.name`. Consumption records link tranche ↔ payment. Reversal moves are never deleted.

**NFR-2 (Multi-currency correctness).** USD and BDT are active. FX gain/loss on USD→BDT flows through the Exchange Difference journal. FIFO uses tranche rates (historical); balance-sheet reporting uses the wizard's manual rate.

**NFR-3 (Multi-company isolation).** Each of the 43 companies has its own COA, journals, fiscal periods, closing cycles. Cross-company user access is explicit via `res.users.company_ids`.

**NFR-4 (Deployment reproducibility).** 43-company setup is reproducible from a single CSV via the PIU wizard.

**NFR-5 (Enterprise dependency isolation).** Module depends only on Community `account` + `analytic`. Enterprise features (Consolidation) may be used in Phase 5 but are not required by the FAPAD export.

**NFR-6 (Data safety).** The module never issues `unlink()` on posted journal entries. Cancellation uses native Odoo reversal.

**NFR-7 (FIFO ledger consistency).** For any `(funder, project, pmu_company)` at any point in time:
```
sum(tranche.bdt_amount) − sum(consumption.bdt_consumed) == sum(tranche.remaining_bdt)
```
Should be checkable by a manager report. Drift indicates a bug in reversal handling.

**NFR-8 (Payment rounding).** All monetary comparisons in the payment guard use `float_compare` with company currency precision.

**NFR-9 (Report determinism).** The FAPAD export is deterministic: same inputs (`date_from, date_to, project, fx_rate`) produce identical output. Time-of-day, user, and DB state outside the input scope must not affect the output.

**NFR-10 (Report performance).** FAPAD export for a single project across all 43 companies over a 1-year date range must complete in under 30 seconds on the reference hardware. Guided by the fact that Notes-1 §5 alone is a 42×3 matrix of bank-balance rollups.

---

## 8. User Roles

| Group | WA | FR | Contract | GOB | Budget | Tranche/Consumption | Setup wizards | FAPAD export |
|---|---|---|---|---|---|---|---|---|
| `account.group_account_manager` | R/W/C/U | R/W/C/U | R/W/C/U | R/W/C/U | R/W/C/U | R only (system-managed) | R/W/C/U | R/W/C/U |
| `account.group_account_invoice` | R/W/C | R only | R/W/C | R | R | R only | ✗ | R (execute) |

Tranche and Consumption records are system-managed. Even managers only R from UI; mutations happen only via `sudo()` from the receipt wizard and payment hooks. Preserves NFR-7.

---

## 9. Data Requirements (Seeded)

**DR-1 (`data/analytic_plans_data.xml`).**
- Plans: `Funder`, `Project`, `Category` (all `company_id = NULL`).
- Funder accounts: `ADB_L`, `ADB_G`, `IFAD`, `GOB`.
- Category accounts: the 12 categories (§4). Each carries `fapad_bd_code`.

**DR-2 (`data/ir_sequence_data.xml`).**
Sequences: `lged.withdrawal.application` (`WA/YYYY/NNNN`), `lged.fund.release` (`FR/YYYY/NNNN`), `lged.contract` (`CT/YYYY/NNNN`), `lged.funder.bdt.tranche` (`TR/YYYY/NNNN`), `lged.gob.disbursement` (`GOB/YYYY/NNNN`). All global (`company_id = NULL`).

**DR-3 (User-provided CSV).** For PIU bulk creation: `district_code, district_name`.

**DR-4 (Not seeded, user-created).** Project analytic accounts, contracts, tranches (system-created via receipts), consumption records (system-created via payments), category budget lines, GOB disbursement records.

**DR-5 (Category → BD code mapping).** Preset defaults in the seed data; managers can edit `fapad_bd_code` on the Category analytic account form.

---

## 10. Out of Scope

- **Direct payments** — ADB paying international contractors directly (WA type `direct`). Enum value is reserved but creation is blocked. No design for this flow.
- **GoB Revenue Budget / operational cost flow** — salary, rent, admin costs for PMU/PIU not funded by the donor project. Separate money stream.
- **iBAS++ integration** — GOB movements are memo-only in this system. No two-way sync with iBAS++.
- **Tax remittance flow** — VAT and AIT are recognised as liabilities; the actual monthly remittance to NBR is not modelled.
- **Consolidation** — group-wide legal financial statements across 43 companies with inter-company elimination is out of scope for the FAPAD export (FAPAD is per-project). May be added later via Odoo Enterprise Consolidation.
- **Rate feed automation** — USD→BDT rate on the receipt wizard and on the FAPAD wizard are manual. No Bangladesh Bank API integration.
- **Contract amendments** — modelled as new contracts. No `lged.contract.amendment` versioning.
- **Multi-currency contracts** — all contracts are BDT.

---

## 11. Acceptance Criteria

The system is acceptable when, for a fresh install populated with realistic test data, the FAPAD export produces a workbook that:

**AC-1 (FS sheet).** Total Resources row balances against Total Expenditure + Cash Closing (the check in the template's row 32 that computes `resources − used − closing` must round to zero).

**AC-2 (Sources & Uses).** Opening + inflows − outflows = closing, for both Actual and Budget columns.

**AC-3 (Project Activity & Budget).** Row totals reconcile to Notes-2 category subtotals; grand total matches the FS Expenditure section.

**AC-4 (Cash Flows).** Closing balance matches FS Cash Closing.

**AC-5 (Notes-1 §5).** Bank balances by (district × DP instrument) tie back to the trial balance of the corresponding PIU company's per-funder PA journal.

**AC-6 (Notes-1 §6 — GOB register).** Disbursement and Refund totals match the sum of posted `lged.gob.disbursement` records for the project in the date range.

**AC-7 (Notes-1 §7 — DP register).** Advance and (indirectly) Direct rows total the sum of `lged.withdrawal.application.received_amount` grouped by instrument for the date range.

**AC-8 (Notes-2 category rollup).** Sum of category rows equals total DP expense recognised in the date range (`account.move.line` with a DP funder tag and a Category tag).

**AC-9 (Notes-3 reconciliation).** SOE / Direct / Imprest sub-totals reconcile to Notes-2 category rows.

**AC-10 (Notes-4 WA registers).** Sum of WA category lines per WA equals the WA's `requested_amount`; sub-tables (SOE / Imprest / Direct / Advance) group WAs by `wa_type`.

**AC-11 (Notes-6 implementation %).** Actual/Budget ratio computed correctly per category and instrument.

**AC-12 (FIFO integrity).** Round-trip: an Advance WA at rate 110 creates 11M BDT tranche → paid vendor bill for 6.6M BDT drops `remaining_bdt` to 4.4M → a Replenishment WA covering that period auto-computes 60,000 USD → confirming receipt at rate 120 (creating 7.2M new tranche) → further paying 10.4M BDT → the next Replenishment auto-computes exactly 90,000 USD (`4.4M/110 + 6M/120`).

**AC-13 (Determinism).** Two consecutive FAPAD exports with identical inputs produce byte-identical XLSX files (modulo the timestamp cell).

---

## 12. Assumptions & Constraints

**AC-A1.** Odoo 19 Enterprise licensed and available.

**AC-A2.** All PIU users have at least `account.group_account_invoice`. Cross-company access via `res.users.company_ids`, set by the PIU setup wizard or manually.

**AC-A3.** GL account code ranges do not conflict with `l10n_bd` (Bangladesh localization) if installed. The current wizard uses `109xxx / 119xxx / 129xxx / 209xxx` which are outside `l10n_bd`'s `100xxx–501107` range.

**AC-A4.** USD↔BDT rates on tranches are user-entered from bank advice. Odoo's `res.currency.rate` is not consulted for FIFO valuation.

**AC-A5.** The 3 DP instruments (`ADB_L`, `ADB_G`, `IFAD`) plus GOB are stable. Adding a 4th DP instrument requires the code changes in BR-9 and a re-run of setup wizards.

**AC-A6.** Contracts are administered outside Odoo; `lged.contract` is the digital shadow. Percentages become legally binding once bills reference the contract — post-hoc percentage edits on a contract with bills should be blocked (design choice for `contract.py`).

**AC-A7.** FAPAD reporting is per-project. A multi-project project may exist in the analytic plan, but each FAPAD export is scoped to one project analytic account.

**AC-A8.** The FAPAD template is treated as the wire format. Any changes to the workbook layout require corresponding updates to the export module.

**AC-A9.** The reporting FX rate is the auditor-acceptable rate at the report date (typically Bangladesh Bank published rate for that date). Correctness of the rate is the report requester's responsibility, not the system's.
