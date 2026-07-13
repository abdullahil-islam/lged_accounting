# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project purpose

Odoo 19 Enterprise customization for LGED (Local Government Engineering Department, Bangladesh). Tracks donor project money end-to-end — **Funders (ADB, IFAD, GON) → PMU → 42 district PIUs → contractors** — with hard funder segregation and project/funder-wise reporting. Full scope, architecture rationale, and phased roadmap are in `docs/IMPLEMENTATION_PLAN.md`; read it before making non-trivial changes.

Current state: **Phase 0** (scaffolding). Later phases will fill in the currently stubbed workflows (`action_mark_funds_received`, `action_confirm` on `lged.fund.release`, etc.) — comments in the code mark where each phase attaches.

## Repository layout

- `addons/lged_donor_funds/` — the only custom module. Odoo 19 Enterprise itself is **not** vendored (Enterprise addons aren't redistributable); the docker-compose stack mounts a licensed Enterprise checkout from the host via `ODOO_ENTERPRISE_PATH`.
- `docs/IMPLEMENTATION_PLAN.md` — authoritative spec: business model, confirmed architecture decisions, gap analysis, phased roadmap.
- `docs/DEVELOPMENT.md` — local setup notes.
- `docker-compose.yml` — dev stack (Postgres 16 + `odoo:19` image).

## Common commands

```bash
# Start dev stack (requires .env with ODOO_ENTERPRISE_PATH set)
docker compose up

# Odoo web UI
# http://localhost:8069  — create a DB, install "LGED Donor Fund Tracking"

# Update the module after code changes (inside the running odoo container)
docker compose exec odoo odoo -d <db> -u lged_donor_funds --stop-after-init

# Community-only sanity check (no Enterprise addons): drop the `enterprise`
# volume in docker-compose.yml; the module only depends on `account` + `analytic`.
```

There is no test suite yet; when tests are added, run them with `--test-enable -u lged_donor_funds --stop-after-init`.

## Architecture — what future changes must respect

These are **decisions**, not defaults. Diverging from them breaks the funder-segregation guarantee that is the whole point of the project.

1. **Multi-company, truly separate.** PMU is the parent `res.company`; each of the 42 PIUs is a **child company**, not a branch and not an analytic dimension. Odoo Branches were explicitly ruled out because they force a shared COA/currency/fiscal locks. Cross-company user access is **not** automatic — bulk-assign via `res.users.company_ids` (the setup wizard does this).

2. **Funder segregation is structural + analytic.** Structural: per-company funder-tagged bank journals/GL accounts (ADB / IFAD / GON). Analytic: Odoo 19 multi-plan distribution with two independent global plans — **Funder** and **Project**. In v19 `account.analytic.plan` has no `company_id` (plans are inherently cross-company; scoping lives on `applicability_ids`), and the accounts under them are seeded with `company_id` blank, so the same accounts are usable for reporting across all 43 companies. Any new model touching money must carry both analytic tags on its journal lines.

3. **PMU → PIU transfers use a Due-To/Due-From clearing pattern, not inter-company SO/PO/invoice.** Odoo's stock inter-company automation is for commercial trade; this is treasury movement. The `lged.fund.release` document is meant to atomically post both halves (Phase 3 will implement the actual posting — currently the action just flips state).

4. **The Withdrawal Application (`lged.withdrawal.application`) is the audit-trail spine.** State machine: `draft → submitted → approved → funds_received` (plus `cancelled`). Each downstream fund receipt and PMU→PIU release links back to a WA. Don't add shortcut flows that bypass it.

5. **Bulk company creation is a first-class feature, not a script.** `lged.company.setup.wizard` ingests a CSV (`district_code,district_name`) and, for each row, creates the child company, its 3 funder-tagged bank journals (naming pattern `{district_code} {funder} A/C`), and grants selected users access. Rollout of Phase 6 depends on this being idempotent — the wizard already skips names that already exist under the same parent; preserve that behavior.

## Module conventions specific to this codebase

- Domains on funder/project fields use `[('plan_id.name', '=', 'Funder'|'Project')]` — the plans are seeded by `data/analytic_plans_data.xml`. Plans in Odoo 19 have no `company_id` field (don't add one — it will fail install); the analytic accounts under them are seeded with `company_id` deliberately blank. Don't add `company_id` to those account records either.
- `lged.fund.release.destination_company_id` domain is `[('parent_id', '=', source_company_id)]` — enforces that transfers only go from a PMU to one of its PIU children. The `_check_companies_differ` constraint blocks a self-transfer.
- Currency defaults: WA defaults to USD (funds arrive from ADB in USD), fund release defaults to BDT (post-conversion). USD→BDT conversion at PMU is Phase 3 via native Internal Transfers.
- The three funders are hard-coded in `FUNDER_CODES = ["ADB", "IFAD", "GON"]` in the wizard. If a fourth funder is ever added, it must be added there *and* as a new `account.analytic.account` under the Funder plan in `data/analytic_plans_data.xml`.

## Global conventions from parent CLAUDE.md files

`~/Documents/CLAUDE.md` and `~/Documents/odoo19/CLAUDE.md` apply here — notably: verify `pyenv version` shows Python 3.12.x before running Odoo commands, use virtualenvs (never global installs), and follow the Odoo 19 manifest format (`version: '19.0.1.0.0'`, explicit `license`, etc.).
