
# LGED Bangladesh Donor Fund Tracking — Odoo 19 Enterprise Implementation Plan

## Context

LGED (Local Government Engineering Department, Bangladesh) needs to track donor project money end-to-end, from three funders down to individual contractor payments, without ever mixing one funder's money with another's. The original process diagram (`LGED_Money_Flow_Diagram.pdf`) showed a 5-tier flow that includes a Ministry of Finance (MOF) treasury tier and a separate operational/recurring-cost budget stream. Through clarification, we've confirmed the actual scope: MOF is folded into PMU's own accounts (no separate MOF entity), the operational budget flow is deferred, and direct international-contractor payments are deferred. What's in scope is the donor project-fund chain: **Funders → PMU → 42 PIUs → Contractors**, with hard funder segregation and project/funder-wise reporting as the end goal.

This is a greenfield build on top of Odoo 19 Enterprise's Accounting module, executed phase by phase (this plan covers phases 0-6; later phases for operational budget and direct international payments are noted but not designed).

## Confirmed Business Model & Scope

**Entities:**
- 3 Funders: ADB, IFAD, GON. ADB is the sole disbursement channel for all three — IFAD/GON money passes through ADB but must stay financially distinct from ADB's own and from each other's, at every level.
- 1 PMU — plans/estimates projects, submits Withdrawal Applications (WA) to ADB.
- 42 PIUs, one per district — execute projects, pay contractors/suppliers.

**In-scope money flow:**
1. PMU submits a WA to ADB for a project/funder tranche.
2. ADB sends USD into 3 separate Designated Accounts, one per funder — held within the **PMU entity** (no separate MOF company).
3. PMU converts/releases those into 3 separate PMU Project Accounts in BDT (one per funder).
4. PMU releases BDT from its project accounts to the matching district PIU's own 3 funder-specific project accounts, based on project assignment.
5. PIU pays domestic contractors/suppliers in BDT from the correct funder's account, against a submitted invoice.
6. Reporting must cut by **project** and by **funder** at every level; funder money must never mix.

**Explicitly deferred (future phases, not designed here):**
- GoB Revenue Budget / operational cost flow (salary, rent, admin) for PMU/PIU.
- Direct USD payments from ADB straight to international contractors, bypassing PMU/PIU.

## Confirmed Architecture Decisions

- **Multi-company, fully separate**: PMU is one Odoo company (parent); each of the 42 PIUs is its own child `res.company`. Rejected alternatives: single company + analytic-only split, and PMU-company-with-PIU-branches — both were considered but the client chose true separate companies to match "separate entities" and to get genuinely isolated ledgers/closing cycles.
  - Odoo's Branch feature was considered and ruled out: branches are forced to share the parent's chart of accounts/currency/fiscal locks, which is incompatible with hard funder isolation.
  - There is no built-in bulk-company tool in Odoo — standing up 43 companies requires a custom setup wizard/script (CSV-driven), which is in scope as part of Phase 0.
  - Company hierarchy does **not** grant automatic cross-company user access — PMU users must be explicitly granted all 43 companies via `res.users.company_ids`; this bulk-assignment is also part of the Phase 0 wizard.
- **WA is a dedicated custom document/workflow**: `lged.withdrawal.application` with a state machine (draft → submitted → approved → funds_received), linked to the resulting fund-receipt entry, giving an audit trail of requested vs. received amounts per funder/project. Optionally layered with Studio approval rules for extra sign-off control.
- **Funder segregation mechanism**: separate funder-tagged bank journals/GL accounts per company (structural isolation) *plus* Odoo 19's multi-plan analytic distribution — independent "Funder" and "Project" analytic plans applied simultaneously to the same journal line, with `company_id` left blank on those plans/accounts so the same funder/project dimension is usable for reporting across all 43 companies.
- **PMU→PIU fund release** (cross-company, not a trade) uses a Due-To/Due-From clearing account pair rather than Odoo's stock inter-company SO/PO/invoice automation (which is designed for commercial trade, not treasury transfers). This is built as a custom `lged.fund.release` document that atomically posts both halves, tagged with Funder + Project analytics, and references the originating WA.

## Gap Analysis Summary (Odoo 19 Enterprise native vs. custom)

| Capability | Native Odoo 19 | Custom work needed |
|---|---|---|
| PMU + 42 PIU company hierarchy | `res.company.parent_id`, per-company COA/journals/fiscal periods | One-time bulk company-creation wizard (CSV → 43 companies + bank accounts/journals) |
| User access scoping per company | `res.users.company_ids`, record rules | Bulk-assignment step in the same wizard |
| Funder segregation | Per-company funder-tagged journals/GL accounts | Consistent naming template applied by the wizard |
| Funder × Project reporting | v19 multi-plan analytic distribution, cross-company via blank `company_id` | Consolidated Funder × Project × Company dashboard (native views are single-company-centric) |
| USD↔BDT multi-currency, FX gain/loss | Native, per-company config | None |
| PMU internal USD→BDT conversion | Native Internal Transfers | None |
| WA document/workflow | Nothing purpose-built; Approvals app too generic | Fully custom `lged.withdrawal.application` model + linkage to receipt entries |
| ADB→PMU fund receipt | Native bank receipt/reconciliation | "Confirm receipt" action linking WA → bank entry |
| PMU→PIU fund release | Due-To/Due-From clearing accounts (standard pattern, not automated for this use) | Custom `lged.fund.release` document orchestrating both sides |
| PIU→contractor payment | Native vendor bill/payment flow | Small validation restricting journal choice to the project's assigned funder |
| Group consolidated financials (43 companies) | Consolidation app (`GROUP:` tag mapping) | Config only (mapping built once, applies to all) |
| Budget ceiling vs. drawn-down | Native analytic budgets against Funder/Project accounts | Optional rollup view tying budget to WA figures |

## Phased Roadmap

**Phase 0 — Environment, module scaffolding, company hierarchy**
Stand up Odoo 19 Enterprise; enable Accounting, Multi-Currency, Analytic/Budget, Approvals, Studio. Scaffold custom addon `lged_donor_funds`. Design the template chart of accounts, funder-tagged journal naming convention, and Funder/Project analytic plans on paper. Build the CSV-driven company-setup wizard that creates all 43 companies (PMU parent + 42 PIU children) with their bank accounts/journals, and bulk-assigns user company access.

**Phase 1 — Chart of accounts, multi-currency, funder-segregated journals**
Create global (company_id blank) "Funder" and "Project" analytic plans enabling v19 multi-plan distribution. Per company: 3 funder-specific journals/GL accounts (USD Designated Accounts at PMU; BDT Project Accounts at PMU and each PIU). Configure multi-currency (USD@PMU, BDT elsewhere) and the Exchange Difference journal. Executed via the Phase 0 wizard for repeatability.

**Phase 2 — WA workflow + PMU fund receipt from ADB**
Build `lged.withdrawal.application` (funder, project, tranche, requested amount, state machine, chatter/activities, optional Studio approval gate). "Confirm receipt" action links the WA to the resulting bank receipt in the correct USD Designated Account, tagged with the funder analytic account.

**Phase 3 — PMU internal conversion + PMU→PIU fund release**
USD→BDT via native Internal Transfers, one per funder, inside PMU. Build `lged.fund.release`: atomically posts the PMU-side payment (debiting "Due from PIU-X (Funder)") and the PIU-side receipt (crediting "Due to PMU (Funder)"), both tagged Funder+Project, referencing the originating WA.

**Phase 4 — PIU contractor/supplier invoicing & payment**
Standard vendor bill → payment flow per PIU company, tagged Project+Funder. Add validation so only the funder-journal matching the project's assigned funder is selectable, preventing cross-funder disbursement.

**Phase 5 — Project-wise & funder-wise reporting/dashboards**
Native Analytic report and Budget report (WA requested vs. released vs. spent). Consolidation app for group-wide legal financial statements across all 43 companies (with inter-company elimination). Custom consolidated Funder × Project × Company dashboard since native views don't aggregate across 43 companies in one screen.

**Phase 6 — UAT & rollout**
Pilot with PMU + 2–3 PIUs; validate the funder-non-mixing constraint under real transaction volume and validate reporting; then roll out the remaining PIUs using the Phase 0 wizard.

**Future phases (noted, not designed):**
- Phase 7: GoB Revenue Budget / operational cost flow for PMU/PIU (separate non-donor money stream).
- Phase 8: Direct USD payments from ADB to international contractors, bypassing PMU/PIU.

## Critical files to create (Phase 0 onward)

- `addons/lged_donor_funds/__manifest__.py`
- `addons/lged_donor_funds/models/withdrawal_application.py`
- `addons/lged_donor_funds/models/fund_release.py`
- `addons/lged_donor_funds/wizards/company_setup_wizard.py`
- `addons/lged_donor_funds/data/analytic_plans_data.xml`
- `addons/lged_donor_funds/security/ir.model.access.csv`

## Verification approach

- After Phase 0/1: create 2–3 test PIU companies via the wizard, confirm COA/journals/analytics come out correctly and are visible to the right users only.
- After Phase 2/3: run one simulated WA end-to-end (draft → approved → ADB receipt → USD→BDT conversion → PMU→PIU release) and confirm ledger entries balance on both sides with no funder cross-contamination.
- After Phase 4: post a sample contractor invoice + payment from a PIU account and confirm it's blocked from posting against the wrong funder's journal.
- After Phase 5: pull a Funder × Project report across at least 2 PIUs + PMU and confirm figures reconcile to the underlying journal entries.
- Each phase should be demoed to the client before moving to the next, given the multi-phase nature of the rollout.
