# LGED Donor Fund Tracking — System Design

> **Audience:** engineering. Purpose: capture *how the system is built*, precisely enough for someone new to the codebase to add a feature or debug a bug without guesswork.
>
> **Companion docs:** `project_requirement.md` (the *what and why*), `IMPLEMENTATION_PLAN.md` (the *when*). Read the requirements doc first — this document assumes familiarity with FR-*, BR-*, and NFR-* identifiers used there.

---

## 1. Architecture Overview

### 1.1 Deployment topology

```
┌───────────────────────────────────────────────────────────┐
│  Host machine                                             │
│                                                           │
│  ┌────────────────────┐  ┌────────────────────────────┐   │
│  │ Odoo 19 Enterprise │  │ addons/lged_donor_funds    │   │
│  │ (licensed checkout)│  │ (this repo)                │   │
│  └─────────┬──────────┘  └──────────┬─────────────────┘   │
│            │                        │                     │
│  ┌─────────▼────────────────────────▼─────┐  ┌──────────┐ │
│  │ Odoo 19 process                         ├──► Postgres│ │
│  │ addons_path = enterprise + custom       │  │   16    │ │
│  └─────────────────────────────────────────┘  └──────────┘ │
└───────────────────────────────────────────────────────────┘
       ▲                                            ▲
       │ HTTP :8069                                 │ psql (debug)
       └── Browser (users)                          └── DBA / dev
```

### 1.2 Multi-company topology

```
res.company hierarchy
─────────────────────

PMU  (parent_id = NULL)                     Currencies: USD + BDT
 │                                          DP Bank Journals (6):
 │                                            PMU ADB_L DA (USD)   PMU ADB_L PA (BDT)
 │                                            PMU ADB_G DA (USD)   PMU ADB_G PA (BDT)
 │                                            PMU IFAD  DA (USD)   PMU IFAD  PA (BDT)
 │                                          Non-bank Journals:
 │                                            Exchange Difference (general)
 │                                            GOB Memo             (general)
 │
 ├── PIU-DHA  (parent_id = PMU)             Currencies: BDT (USD active)
 ├── PIU-CHA                                Bank Journals per PIU (3 DP + 1 GOB):
 ├── ...                                      DHA ADB_L PA (BDT)
 └── PIU-42                                    DHA ADB_G PA (BDT)
                                               DHA IFAD  PA (BDT)
                                               DHA GOB   (BDT)  ← for tax remittances only
                                            Taxes: VAT 15%, AIT 10%
                                            Contracts: N per (partner, PIU)
```

### 1.3 Module layered view

```
┌──────────────────────────────────────────────────────────────────────┐
│  UI / Views                                                          │
│    views/menus.xml, views/{model}_views.xml, wizards/*_views.xml     │
├──────────────────────────────────────────────────────────────────────┤
│  Business documents                                                  │
│    lged.withdrawal.application  (typed: advance | replenishment)     │
│    lged.wa.category.line        (category breakdown for Notes-4)     │
│    lged.fund.release            (PMU → PIU, dual-post)               │
│    lged.contract                (per PIU/partner, funder split)      │
│    lged.contract.funder.contribution                                 │
│    lged.gob.disbursement        (memo-only, GOB fund flow)           │
│    lged.category.budget         (drives Actual-vs-Budget columns)    │
├──────────────────────────────────────────────────────────────────────┤
│  FIFO ledger                                                         │
│    lged.funder.bdt.tranche      (per receipt, immutable rate)        │
│    lged.funder.bdt.consumption  (per paid AP line × tranche)         │
├──────────────────────────────────────────────────────────────────────┤
│  Odoo hooks                                                          │
│    account.move (extended)                (contract-based bill,      │
│                                             multi-plan analytic +    │
│                                             per-funder AP split)     │
│    account.payment.register (extended)    (proportional payment      │
│                                             guard)                   │
│    account.payment (extended)             (post → FIFO consume;      │
│                                             draft → reverse)         │
│    account.analytic.account (extended)    (fapad_bd_code field on    │
│                                             Category-plan accounts)  │
├──────────────────────────────────────────────────────────────────────┤
│  Reporting                                                           │
│    lged.report.fapad.wizard     (date range + FX rate + project)     │
│    reports/fapad_composer.py    (SQL rollups + xlsx assembly)        │
├──────────────────────────────────────────────────────────────────────┤
│  Setup / bootstrap                                                   │
│    lged.pmu.setup.wizard        (one-time PMU config)                │
│    lged.company.setup.wizard    (CSV → 42 PIUs)                      │
│    lged.wa.receipt.wizard       (rate entry + tranche creation)      │
│    wizards/setup_helpers.py     (idempotent ensure_* primitives)     │
├──────────────────────────────────────────────────────────────────────┤
│  Static config                                                       │
│    data/analytic_plans_data.xml   (Funder, Project, Category plans   │
│                                     + Funder/Category seed accounts) │
│    data/ir_sequence_data.xml      (WA, FR, CT, TR, GOB sequences)    │
│    security/ir.model.access.csv                                      │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 2. Technology Stack

| Layer | Choice | Notes |
|---|---|---|
| Runtime | Python 3.12.x | Odoo 19 requirement |
| Framework | Odoo 19 Enterprise | Enterprise available for future Consolidation; module itself depends only on Community `account` + `analytic` |
| DB | PostgreSQL 16 | Native to Odoo |
| Frontend | OWL 3.x + QWeb | No custom OWL components required |
| XLSX generation | `xlsxwriter` | Standard Odoo dependency; used by FAPAD report |
| VCS | Git |  |

**Manifest highlights** (`__manifest__.py`):
- `version: 19.0.1.0.0` (fresh rebuild — reset version)
- `depends: ['account', 'analytic']`
- `license: LGPL-3`, `application: True`

---

## 3. Data Model

### 3.1 Model inventory

| Model | Kind | File | Purpose |
|---|---|---|---|
| `lged.withdrawal.application` | New | `models/withdrawal_application.py` | WA document + typing + state machine |
| `lged.wa.category.line` | New | `models/withdrawal_application.py` | Per-category USD breakdown of a WA (Notes-4) |
| `lged.fund.release` | New | `models/fund_release.py` | PMU → PIU dual-post via Due-from/Due-to |
| `lged.contract` | New | `models/contract.py` | Vendor contract; funder split + project + category |
| `lged.contract.funder.contribution` | New | `models/contract.py` | O2m: contract's per-funder % |
| `lged.gob.disbursement` | New | `models/gob_disbursement.py` | GOB memo receipts/refunds |
| `lged.category.budget` | New | `models/category_budget.py` | Budget lines per funder × project × category × period |
| `lged.funder.bdt.tranche` | New | `models/bdt_tranche.py` | FIFO tranche per (funder, project, PMU) |
| `lged.funder.bdt.consumption` | New | `models/bdt_tranche.py` | Consumption ledger (payment → tranche) |
| `account.move` | Extension | `models/account_move_lged.py` | Contract-based bill + multi-funder AP split |
| `account.move.line` | Extension | `models/account_move_lged.py` | Auto-populate analytic from contract |
| `account.payment.register` | Extension | `models/account_payment_lged.py` | Proportional per-funder payment guard |
| `account.payment` | Extension | `models/account_payment_hook.py` | Post → FIFO consume; draft → reverse |
| `account.analytic.account` | Extension | `models/analytic_account_lged.py` | `fapad_bd_code` field on Category-plan accounts |
| `lged.pmu.setup.wizard` | Wizard | `wizards/pmu_setup_wizard.py` | One-time PMU config |
| `lged.company.setup.wizard` | Wizard | `wizards/company_setup_wizard.py` | Bulk PIU creation from CSV |
| `lged.wa.receipt.wizard` | Wizard | `wizards/wa_receipt_wizard.py` | ADB receipt + rate entry + tranche creation |
| `lged.report.fapad.wizard` | Wizard | `wizards/fapad_report_wizard.py` | FAPAD export inputs; triggers composer |

### 3.2 `lged.withdrawal.application`

Inherits `mail.thread` + `mail.activity.mixin`.

| Field | Type | Notable |
|---|---|---|
| `name` | Char | required, copy=False, sequence `WA/%(year)s/NNNN` |
| `wa_type` | Selection | required, `advance | replenishment | direct`, default `advance`, tracking |
| `date` | Date | required, default=today, tracking (submission date) |
| `date_from` | Date | required, tracking (coverage window start) |
| `date_to` | Date | required, tracking (coverage window end) |
| `company_id` | M2o `res.company` | required, tracking, default=env.company (must be PMU) |
| `funder_analytic_account_id` | M2o `account.analytic.account` | required, tracking; domain: `[('plan_id.name','=','Funder'),('code','in',['ADB_L','ADB_G','IFAD'])]` — GOB excluded |
| `project_analytic_account_id` | M2o `account.analytic.account` | required, tracking; project-plan domain |
| `currency_id` | M2o `res.currency` | required, default=USD |
| `requested_amount` | Monetary | required, tracking; editable for `advance`; auto-computed then editable for `replenishment` |
| `received_amount` | Monetary | copy=False, readonly (set by receipt wizard) |
| `usd_bdt_rate_at_receipt` | Float | digits=(12,6), copy=False, readonly (set by receipt wizard) |
| `category_line_ids` | O2m `lged.wa.category.line` | required non-empty at `submitted` |
| `tranche_id` | M2o `lged.funder.bdt.tranche` | copy=False, readonly (set by receipt wizard) |
| `consumption_ids` | O2m `lged.funder.bdt.consumption` | inverse `replenished_by_wa_id` (Replenishment only) |
| `consumption_count` | Integer | computed for smart-button |
| `move_id` | M2o `account.move` | copy=False, readonly (set by receipt wizard) |
| `state` | Selection | `draft | submitted | approved | funds_received | cancelled`, tracking |
| `notes` | Text | optional |

**State machine:**

```
   ┌──────────────────────────────────────────────────────────┐
   │  action_reset_to_draft   (from submitted or cancelled)   │
   ▼                                                          │
[draft] ── action_submit ──► [submitted] ── action_approve ──► [approved]
   │                             │                                │
   │                        action_cancel                    receipt wizard
   │                             ▼                                ▼
   └──── action_cancel ──► [cancelled]                     [funds_received] (terminal)
```

**Constraints:**
- `_check_date_range`: `date_from ≤ date_to`.
- `_check_direct_blocked`: `wa_type == 'direct'` raises on create (FR-WA-2).
- `_check_category_lines_on_submit`: at `submitted` transition, `sum(category_line_ids.amount_usd) == requested_amount` (±0.01).
- `_check_replenishment_overlap`: warns (chatter, no block) if a Replenishment WA's date range overlaps another confirmed Replenishment for the same `(funder, project)`.

**Type-specific behaviour:**
- `advance`: user enters `requested_amount`; category lines entered manually.
- `replenishment`: on create or "Recompute" button, `_compute_replenishment_amount()` sums `usd_equivalent` over eligible consumptions and writes to `requested_amount`. Category lines can be auto-populated from the same consumption query grouped by `move_line.analytic_distribution → category_id`.
- `direct`: blocked; enum reserved for future scope.

### 3.3 `lged.wa.category.line`

| Field | Type | Notable |
|---|---|---|
| `wa_id` | M2o `lged.withdrawal.application` | required, ondelete=cascade |
| `category_analytic_account_id` | M2o `account.analytic.account` | required; category-plan domain |
| `amount_usd` | Monetary | required, currency from parent WA |

SQL constraint: `UNIQUE(wa_id, category_analytic_account_id)` — one line per category per WA.

### 3.4 `lged.fund.release`

Inherits `mail.thread` + `mail.activity.mixin`.

| Field | Type | Notable |
|---|---|---|
| `name` | Char | required, copy=False, sequence `FR/%(year)s/NNNN` |
| `date` | Date | required, default=today, tracking |
| `withdrawal_application_id` | M2o `lged.withdrawal.application` | optional, tracking; domain: `[('funder_analytic_account_id','=',funder_analytic_account_id), ('project_analytic_account_id','=',project_analytic_account_id), ('state','=','funds_received')]` |
| `source_company_id` | M2o `res.company` | required, tracking, default=env.company; must have `parent_id=False` (PMU) |
| `destination_company_id` | M2o `res.company` | required, tracking; domain `[('parent_id','=',source_company_id)]` |
| `funder_analytic_account_id` | M2o | required, DP-instrument domain |
| `project_analytic_account_id` | M2o | required, project-plan domain |
| `currency_id` | M2o `res.currency` | required, default=BDT |
| `amount` | Monetary | required, tracking |
| `pmu_move_id` | M2o `account.move` | readonly, copy=False |
| `piu_move_id` | M2o `account.move` | readonly, copy=False |
| `state` | Selection | `draft | confirmed | cancelled`, tracking |
| `notes` | Text | optional |

**Constraints:** `_check_companies_differ` (source ≠ destination).

**No FIFO impact** — BDT remains inside LGED's books.

### 3.5 `account.move` extension (PIU vendor bill)

| Field | Type | Notable |
|---|---|---|
| `lged_contract_id` | M2o `lged.contract` | tracking, copy=False; domain: `[('company_id','=',company_id), ('partner_id','=',partner_id), ('state','=','active')]`; **required for posting** PIU vendor bills |
| `lged_project_id` | M2o `account.analytic.account` | tracking, copy=False; defaulted from contract, readonly once set |
| `lged_category_id` | M2o `account.analytic.account` | tracking, copy=False; defaulted from contract, readonly once set |
| `lged_is_piu` | Boolean | computed from `company_id.parent_id`, not stored |
| `lged_locked_from_contract` | Boolean | computed (True when contract is set), drives readonly-in-view |

**Onchange handlers:**
- `_onchange_lged_contract_id`: validate partner match, copy `lged_project_id` and `lged_category_id` from contract, propagate analytic distribution to product lines.
- `_onchange_invoice_date_vs_contract`: if `invoice_date` outside `contract.date_from → date_to`, warning (no block).

**Constraint:** `_check_piu_bill_requires_contract`: for a posted PIU vendor bill, `lged_contract_id`, `lged_project_id`, and `lged_category_id` must all be set.

**`action_post()` override** (pre-super, for PIU vendor bills with `lged_contract_id`):
1. `_lged_propagate_analytic_to_lines()` — expense/product lines get the multi-funder + project + category distribution.
2. Tag tax lines with `{ GOB: 100 }` (only lines with no existing distribution).
3. `_lged_split_payable_lines()` — replace the single AP line with one per non-zero funder (Option B; see §4.7).
4. `_lged_warn_if_out_of_validity()` — chatter warning.
5. `super().action_post()`.

**Split logic (`_lged_split_payable_lines`):**

```python
def _lged_split_payable_lines(self):
    ap_lines = self.line_ids.filtered(
        lambda l: l.account_id.account_type == "liability_payable"
    )
    if len(ap_lines) != 1:
        return  # already split or nothing to split
    original = ap_lines[0]
    total_balance = original.balance          # negative for a vendor bill
    total_amount_currency = original.amount_currency
    currency = original.currency_id or self.currency_id

    contribs = self.lged_contract_id.funder_contribution_ids.filtered(
        lambda c: not float_is_zero(c.percentage, precision_digits=2)
    )
    new_vals, allocated_balance, allocated_currency = [], 0.0, 0.0
    for idx, c in enumerate(contribs):
        pct = c.percentage / 100.0
        is_last = idx == len(contribs) - 1
        if is_last:
            share_balance = total_balance - allocated_balance
            share_currency = total_amount_currency - allocated_currency
        else:
            share_balance = currency.round(total_balance * pct)
            share_currency = currency.round(total_amount_currency * pct)
            allocated_balance += share_balance
            allocated_currency += share_currency
        new_vals.append({
            "move_id": self.id,
            "account_id": original.account_id.id,
            "partner_id": original.partner_id.id,
            "name": f"{original.name or ''} [{c.funder_analytic_account_id.code} {c.percentage:.2f}%]",
            "balance": share_balance,
            "amount_currency": share_currency,
            "currency_id": currency.id if currency else False,
            "date_maturity": original.date_maturity,
            "analytic_distribution": {
                str(c.funder_analytic_account_id.id): 100.0,
                str(self.lged_project_id.id): 100.0,
                str(self.lged_category_id.id): 100.0,
            },
            "display_type": original.display_type or False,
        })

    AML = self.env["account.move.line"].with_context(check_move_validity=False)
    AML.browse(original.id).unlink()
    for vals in new_vals:
        AML.create(vals)
```

This runs while the move is still `draft` (Odoo forbids editing lines of a posted move). Last line absorbs rounding residue.

### 3.6 `account.payment.register` extension (proportional guard)

Fields (computed, non-stored):

| Field | Type | Computed from |
|---|---|---|
| `lged_contract_id` | M2o `lged.contract` | `line_ids.move_id.lged_contract_id` — False if bills disagree |
| `lged_funder_code` | Char | token-aware match against `('ADB_L','ADB_G','IFAD')` on `journal_id.name` |
| `lged_expected_amount` | Monetary | sum over `line_ids` of `abs(line.amount_residual)` for lines whose `analytic_distribution` includes the detected funder key |

**Token-aware matcher** (critical because `ADB_L` and `ADB_G` both contain `ADB`):

```python
_FUNDER_TOKEN_RE = re.compile(r"\b(ADB_L|ADB_G|IFAD)\b")

def _extract_funder_token(name: str) -> str:
    m = _FUNDER_TOKEN_RE.search(name or "")
    return m.group(1) if m else ""
```

**Override `_create_payments()`:**

```python
def _create_payments(self):
    for wiz in self:
        moves = wiz.line_ids.mapped("move_id")
        contracts = moves.mapped("lged_contract_id").filtered(bool)
        if not contracts:
            continue
        if len(contracts) > 1:
            raise UserError(_("Cannot batch-pay bills from multiple contracts: %s") %
                            ", ".join(contracts.mapped("name")))
        contract = contracts
        code = wiz.lged_funder_code
        if not code:
            raise UserError(_("Journal '%s' does not match any DP instrument token "
                              "(ADB_L / ADB_G / IFAD).") % wiz.journal_id.name)
        pct = contract.funder_pct(code)
        if float_is_zero(pct, precision_digits=2):
            raise UserError(_("Journal '%(j)s' is for %(f)s, which contributes 0%% "
                              "to contract %(c)s.") % {
                              "j": wiz.journal_id.name, "f": code, "c": contract.name})
        expected = wiz.lged_expected_amount
        if float_compare(wiz.amount, expected,
                         precision_rounding=wiz.currency_id.rounding) != 0:
            raise UserError(_("Journal '%(j)s' may pay only %(f)s's share of contract "
                              "%(c)s: expected %(e).2f, got %(g).2f.") % {
                              "j": wiz.journal_id.name, "f": code, "c": contract.name,
                              "e": expected, "g": wiz.amount})
    return super()._create_payments()
```

### 3.7 `account.payment` extension (FIFO consumption trigger)

**Override `action_post()`:**

```python
def action_post(self):
    res = super().action_post()
    for pay in self:
        pay._lged_trigger_fifo_consumption()
    return res
```

**Override `action_draft()` (unreconcile):**

```python
def action_draft(self):
    for pay in self:
        self.env["lged.funder.bdt.tranche"].sudo()._reverse_consumptions_for_payment(pay)
    return super().action_draft()
```

**`_lged_trigger_fifo_consumption`** walks reconciled bill AP lines, extracts `(funder, project)` from the AP line's `analytic_distribution` (which was set to `{funder:100, project:100, category:100}` by the bill split), resolves `pmu_company = self.company_id.parent_id`, and calls `Tranche._consume_fifo()` for the paid BDT amount.

### 3.8 `lged.contract` and `lged.contract.funder.contribution`

**`lged.contract`** (inherits `mail.thread`, `mail.activity.mixin`):

| Field | Type | Notable |
|---|---|---|
| `name` | Char | required, copy=False, sequence `CT/%(year)s/NNNN` |
| `partner_id` | M2o `res.partner` | required, tracking |
| `company_id` | M2o `res.company` | required, tracking; must have `parent_id != False` (PIU only) |
| `date_from` | Date | required, tracking |
| `date_to` | Date | required, tracking |
| `project_analytic_account_id` | M2o | **required**, tracking; project-plan domain |
| `category_analytic_account_id` | M2o | **required**, tracking; category-plan domain |
| `funder_contribution_ids` | O2m `lged.contract.funder.contribution` | required non-empty when active |
| `state` | Selection | `draft | active | terminated`, default=`draft`, tracking |
| `bill_ids` | O2m `account.move` | inverse `lged_contract_id` |
| `bill_count`, `total_billed` | Integer / Monetary | computed |
| `notes` | Text | optional |

**Constraints:**
- `_check_dates`: `date_from ≤ date_to`.
- `_check_piu_company`: `company_id.parent_id != False`.
- `_check_percentages_sum`: when `state = active`, sum of contribution percentages equals 100 (±0.01).
- `_check_no_edits_when_bills_exist`: post-hoc changes to `funder_contribution_ids` or `category_analytic_account_id` are blocked once `bill_ids` is non-empty (per AC-A6).

**State machine:** `draft → active → terminated`. Reset from `active → draft` only if `bill_ids` is empty. Terminated contracts stay referenceable by existing bills but cannot back new bills (domain filter on `account.move.lged_contract_id` excludes terminated).

**Helper:** `funder_pct(code) -> float` — returns the contribution percentage for a DP instrument code (0 if not listed).

**`lged.contract.funder.contribution`:**

| Field | Type | Notable |
|---|---|---|
| `sequence` | Integer | default=10 |
| `contract_id` | M2o | required, ondelete=cascade |
| `funder_analytic_account_id` | M2o | required; DP-instrument domain (GOB excluded) |
| `percentage` | Float | digits=(5,2); `0.00 ≤ pct ≤ 100.00` |

SQL constraints:
- `UNIQUE(contract_id, funder_analytic_account_id)`.
- `CHECK(percentage >= 0.0 AND percentage <= 100.0)`.

### 3.9 `lged.funder.bdt.tranche` and `lged.funder.bdt.consumption`

**`lged.funder.bdt.tranche`:**

| Field | Type | Notable |
|---|---|---|
| `name` | Char | required, copy=False, sequence `TR/%(year)s/NNNN` |
| `funder_analytic_account_id` | M2o | required, DP-instrument domain, indexed |
| `project_analytic_account_id` | M2o | required, indexed |
| `pmu_company_id` | M2o `res.company` | required (`parent_id=False`), indexed |
| `receipt_date` | Date | required, indexed (FIFO key) |
| `usd_amount` | Monetary | required, > 0, **immutable** after consumption |
| `usd_bdt_rate` | Float | required, > 0, digits=(12,6), **immutable** |
| `bdt_amount` | Monetary | stored computed = `usd_amount × usd_bdt_rate` |
| `remaining_bdt` | Monetary | mutable — decremented by consumption |
| `source_wa_id` | M2o `lged.withdrawal.application` | required, ondelete=restrict |
| `state` | Selection | `open | depleted`, stored computed |
| `consumption_ids` | O2m | inverse `tranche_id` |
| `usd_currency_id`, `bdt_currency_id` | M2o | computed non-stored (base.USD / base.BDT) |

**Composite index:** `(funder_analytic_account_id, project_analytic_account_id, pmu_company_id, receipt_date, id)` — matches FIFO fetch order.

**Immutability enforcement** (write override):

```python
def write(self, vals):
    immutable = {"usd_amount", "usd_bdt_rate", "receipt_date",
                 "funder_analytic_account_id", "project_analytic_account_id",
                 "pmu_company_id", "source_wa_id"}
    touched = immutable & vals.keys()
    if touched and any(t.consumption_ids for t in self):
        raise UserError(_("Cannot modify tranche fields %s once consumptions exist. "
                          "Cancel dependent payments/WAs first or post a corrective entry.")
                        % ", ".join(sorted(touched)))
    return super().write(vals)
```

**`lged.funder.bdt.consumption`:**

| Field | Type | Notable |
|---|---|---|
| `tranche_id` | M2o | required, ondelete=restrict, indexed |
| `payment_id` | M2o `account.payment` | required, ondelete=restrict, indexed |
| `move_line_id` | M2o `account.move.line` | required, indexed |
| `funder_analytic_account_id` | M2o | denormalized from tranche, indexed |
| `project_analytic_account_id` | M2o | denormalized, indexed |
| `payment_date` | Date | denormalized, indexed |
| `bdt_consumed` | Monetary | required, > 0 |
| `usd_equivalent` | Monetary | stored computed = `bdt_consumed / tranche.usd_bdt_rate` |
| `replenished_by_wa_id` | M2o | optional, ondelete=restrict, indexed |

**FIFO engine (`Tranche._consume_fifo`):**

```python
@api.model
def _consume_fifo(self, *, funder, project, pmu_company, bdt_amount, payment, move_line):
    Consumption = self.env["lged.funder.bdt.consumption"].sudo()
    bdt = self.env.ref("base.BDT", raise_if_not_found=False)
    rounding = bdt.rounding if bdt else 0.01

    remaining = bdt_amount
    tranches = self.sudo().search([
        ("funder_analytic_account_id", "=", funder.id),
        ("project_analytic_account_id", "=", project.id),
        ("pmu_company_id", "=", pmu_company.id),
        ("state", "=", "open"),
    ], order="receipt_date asc, id asc")

    for tranche in tranches:
        if float_compare(remaining, 0.0, precision_rounding=rounding) <= 0:
            break
        available = tranche.remaining_bdt
        if float_compare(available, 0.0, precision_rounding=rounding) <= 0:
            continue
        take = min(available, remaining)
        Consumption.create({
            "tranche_id": tranche.id,
            "payment_id": payment.id,
            "move_line_id": move_line.id,
            "funder_analytic_account_id": funder.id,
            "project_analytic_account_id": project.id,
            "payment_date": payment.date,
            "bdt_consumed": take,
        })
        tranche.remaining_bdt = available - take
        remaining -= take

    if float_compare(remaining, 0.0, precision_rounding=rounding) > 0:
        raise UserError(_(
            "Insufficient BDT tranches for funder '%(f)s' / project '%(p)s' at PMU "
            "'%(pmu)s': short by %(s)s BDT.") % {
            "f": funder.name, "p": project.name, "pmu": pmu_company.name, "s": remaining})
```

**Reversal (`_reverse_consumptions_for_payment`):**

```python
@api.model
def _reverse_consumptions_for_payment(self, payment):
    Consumption = self.env["lged.funder.bdt.consumption"].sudo()
    rows = Consumption.search([("payment_id", "=", payment.id)])
    for row in rows:
        if row.replenished_by_wa_id:
            raise UserError(_(
                "Consumption %(c)s for payment %(p)s was included in Replenishment WA "
                "%(w)s. Reversing it would falsify a submitted WA. Cancel the WA first."
            ) % {"c": row.id, "p": payment.name, "w": row.replenished_by_wa_id.name})
        row.tranche_id.remaining_bdt = row.tranche_id.remaining_bdt + row.bdt_consumed
    rows.unlink()
```

### 3.10 `lged.gob.disbursement`

Inherits `mail.thread`.

| Field | Type | Notable |
|---|---|---|
| `name` | Char | required, copy=False, sequence `GOB/%(year)s/NNNN` |
| `date` | Date | required, default=today, tracking |
| `company_id` | M2o `res.company` | required, default=env.company (must be PMU) |
| `project_analytic_account_id` | M2o | required, project-plan domain, tracking |
| `direction` | Selection | `receipt | refund`, required, tracking |
| `amount_bdt` | Monetary | required, > 0; currency = BDT |
| `notes` | Text | optional |
| `memo_move_id` | M2o `account.move` | readonly, copy=False (set on post) |
| `state` | Selection | `draft | posted | cancelled`, tracking |

**`action_post`** creates a memo journal entry in the GOB Memo journal (type `general`):
- `receipt`: `Dr. GOB Cash / Cr. GOB Advance Payable` for `amount_bdt`.
- `refund`: `Dr. GOB Advance Payable / Cr. GOB Cash` for `amount_bdt`.
- Both lines: `analytic_distribution = { GOB.id: 100, project.id: 100 }`.

**`action_cancel`** reverses the memo move via Odoo's native reversal and flips state to `cancelled`.

### 3.11 `lged.category.budget`

| Field | Type | Notable |
|---|---|---|
| `funder_analytic_account_id` | M2o | required (any funder — DP or GOB) |
| `project_analytic_account_id` | M2o | required |
| `category_analytic_account_id` | M2o | required, category-plan domain |
| `currency_id` | M2o `res.currency` | required, default=BDT |
| `budget_amount` | Monetary | required |
| `date_from` | Date | required |
| `date_to` | Date | required |
| `notes` | Text | optional |

**Constraint:** `date_from ≤ date_to`.

**Overlap rollup helper** (called from the FAPAD composer):

```python
def _amount_for_period(self, report_from, report_to, currency):
    """Pro-rate this budget line's amount to the reporting window."""
    self.ensure_one()
    overlap_start = max(self.date_from, report_from)
    overlap_end = min(self.date_to, report_to)
    if overlap_start > overlap_end:
        return 0.0
    overlap_days = (overlap_end - overlap_start).days + 1
    total_days = (self.date_to - self.date_from).days + 1
    fraction = overlap_days / total_days
    amount = self.budget_amount * fraction
    if self.currency_id != currency:
        # Convert using report FX rate (BDT/USD, injected by composer).
        return self._convert_amount(amount, currency)
    return amount
```

Simpler "no pro-rata" alternative (whole line counts if any overlap) is available via a config toggle if pro-rata turns out to be overkill in practice; default is pro-rata (per FR-BG-2 recommendation).

### 3.12 `account.analytic.account` extension

Adds `fapad_bd_code` — a Selection field with 8 values matching FS-sheet expense classifications:

```python
class AnalyticAccountLged(models.Model):
    _inherit = "account.analytic.account"

    fapad_bd_code = fields.Selection([
        ("pay_officers",     "1. Pay of Officers"),
        ("pay_establishment", "2. Pay of Establishment"),
        ("allowances",       "3. Allowances"),
        ("supply_services",  "4. Supply & Services"),
        ("repair_maint",     "5. Repair & Maintenance"),
        ("purchase_asset",   "6. Purchase of Asset"),
        ("land_acquisition", "7. Land Acquisition"),
        ("civil_works",      "8. Civil Works"),
    ], string="FAPAD BD Expense Code",
       help="Rolls this category up to a BD Government expenditure code on the FS sheet.")

    @api.constrains("fapad_bd_code", "plan_id")
    def _check_fapad_bd_code_only_on_category(self):
        for a in self:
            if a.fapad_bd_code and (not a.plan_id or a.plan_id.name != "Category"):
                raise ValidationError(_("fapad_bd_code may only be set on "
                                        "Category-plan analytic accounts."))
```

### 3.13 Relationships

```
  ┌─────────────────────────────┐
  │   lged.contract             │  (partner, PIU, project, category)
  │   funder_contribution_ids ──┼─► lged.contract.funder.contribution
  │   (Σ pct = 100)             │      (funder, %)
  │   state: draft/active/term  │
  └──────────────┬──────────────┘
                 │  1:N (bills reference contract)
                 ▼
  ┌─────────────────────────────┐
  │  account.move (PIU bill)    │
  │  lged_contract_id           │
  │  lged_project_id            │
  │  lged_category_id           │
  │  (AP split N per funder)    │
  └──────────────┬──────────────┘
                 │  reconciled by
                 ▼
  ┌─────────────────────────────┐
  │  account.payment            │──── post hook ────► Tranche._consume_fifo
  └─────────────────────────────┘                          │
                                                            ▼
  ┌─────────────────────────────┐              ┌─────────────────────────┐
  │ lged.withdrawal.application │              │ lged.funder.bdt.tranche │
  │  wa_type (adv/repl/direct)  │   1:1 on     │  (funder, project, PMU) │
  │  date_from, date_to         │   receipt    │  remaining_bdt          │
  │  usd_bdt_rate_at_receipt    │◄────────────►│  usd_bdt_rate (immut.)  │
  │  tranche_id                 │              │                         │
  │  category_line_ids          │              │                         │
  │  consumption_ids (Repl.)    │◄──── m2o ────┤                         │
  └──────────────┬──────────────┘              └────────────┬────────────┘
                 │                                          │  1:N
                 │                                          ▼
                 │                             ┌─────────────────────────┐
                 │                             │ lged.funder.bdt.        │
                 │                             │   consumption            │
                 │                             │  bdt_consumed, usd_eq   │
                 │                             │  replenished_by_wa_id ──┼──┐
                 │                             └─────────────────────────┘  │
                 └──────────────────────────────────────────────────────────┘

  Parallel track (GOB memo, no journal cash movement in Odoo):
  ┌─────────────────────────────┐        ┌──────────────────────┐
  │  lged.gob.disbursement      │──post──► account.move (memo)  │
  │  direction: receipt/refund  │        │ Dr/Cr GOB Cash /     │
  │  amount_bdt                 │        │       GOB Advance    │
  └─────────────────────────────┘        │ analytic: GOB+Project│
                                          └──────────────────────┘
```

---

## 4. Chart of Accounts Design

GL codes live in `wizards/setup_helpers.py::FUNDER_ACCOUNT_CODES` and `GOB_ACCOUNT_CODES`. Codes chosen outside `l10n_bd`'s `100xxx–501107` range (AC-A3).

### 4.1 PMU (parent company)

| Purpose | ADB_L | ADB_G | IFAD | `account_type` | Currency |
|---|---|---|---|---|---|
| USD Designated Account | 109101 | 109102 | 109103 | `asset_cash` | USD |
| BDT Project Account | 109201 | 109202 | 109203 | `asset_cash` | BDT |
| Due from PIU | 109301 | 109302 | 109303 | `asset_current` | BDT |
| Donor Advance Payable | 209101 | 209102 | 209103 | `liability_current` | USD |

**GOB memo accounts at PMU** (no bank journal):

| Purpose | Code | `account_type` |
|---|---|---|
| GOB Cash (memo clearing) | 109401 | `asset_current` |
| GOB Advance Payable | 209401 | `liability_current` |

### 4.2 PIU (each child company)

| Purpose | ADB_L | ADB_G | IFAD | `account_type` | Currency |
|---|---|---|---|---|---|
| BDT Project Account | 119201 | 119202 | 119203 | `asset_cash` | BDT |
| Due to PMU | 209301 | 209302 | 209303 | `liability_current` | BDT |

### 4.3 GOB tax scaffolding (per PIU)

| Purpose | Code | `account_type` |
|---|---|---|
| AIT Payable | 129101 | `liability_current` |
| VAT Input Tax | 129201 | `asset_current` |
| VAT Payable | 129202 | `liability_current` |
| GOB Cash | 129301 | `asset_cash` |

### 4.4 Bank journals (naming)

| Company | Naming pattern | Example | Currency |
|---|---|---|---|
| PMU | `PMU {code} DA (USD)` | `PMU ADB_L DA (USD)` | USD |
| PMU | `PMU {code} PA (BDT)` | `PMU ADB_L PA (BDT)` | BDT |
| PIU | `{district_code} {code} PA (BDT)` | `DHA ADB_L PA (BDT)` | BDT |
| PIU | `{district_code} GOB (BDT)` | `DHA GOB (BDT)` | BDT |

**Non-bank journals at PMU:**
- `Exchange Difference` (type `general`) — FX gain/loss on USD→BDT.
- `GOB Memo` (type `general`) — for `lged.gob.disbursement` posts.

The token-aware payment guard (§3.6) requires the DP-instrument code to appear as a whole-word token in the journal name. Renaming journals to drop the token breaks BR-5.

### 4.5 Taxes (per PIU)

| Tax | Rate | Repartition | Analytic on lines |
|---|---|---|---|
| VAT 15% | +15% | Base (100), Dr VAT Input (100), Cr VAT Payable (-100) — balanced, zero AP impact | `{ GOB: 100 }` |
| AIT 10% (Withholding) | -10% | Base (100), Cr AIT Payable (100) — reduces vendor AP | `{ GOB: 100 }` |

### 4.6 AP after split — worked example

Contract: `ADB_L 40% / ADB_G 25% / IFAD 35%`, project X, category Cat 1.  
Bill: base 100k BDT, VAT 15%, AIT 10%. Net-to-vendor = 100k − 10k = **90k**.

| Line | Debit | Credit | Analytic |
|---|---:|---:|---|
| Expense (base) | 100,000 |  | `{ ADB_L:40, ADB_G:25, IFAD:35, Project X:100, Cat 1:100 }` |
| VAT Input | 15,000 |  | `{ GOB:100 }` |
| VAT Payable |  | 15,000 | `{ GOB:100 }` |
| AIT Payable |  | 10,000 | `{ GOB:100 }` |
| **AP — ADB_L share** |  | **36,000** | `{ ADB_L:100, Project X:100, Cat 1:100 }` |
| **AP — ADB_G share** |  | **22,500** | `{ ADB_G:100, Project X:100, Cat 1:100 }` |
| **AP — IFAD share** |  | **31,500** | `{ IFAD:100, Project X:100, Cat 1:100 }` |

Payment from `DHA ADB_L PA (BDT)` for 36,000 reconciles the ADB_L AP line, triggers FIFO consumption of 36k BDT from the ADB_L/Project X tranche stack at PMU.

---

## 5. Analytic Dimensions

### 5.1 Plans

Three `account.analytic.plan` records, all `company_id = NULL`: **Funder**, **Project**, **Category**.

**Do not add `company_id` to plans** (BR-8). Odoo 19 removed it; scoping via `applicability_ids`.

### 5.2 Seed accounts

**Funder plan** (`data/analytic_plans_data.xml`):

| Code | Name | Purpose |
|---|---|---|
| `ADB_L` | ADB Loan 4346 | ADB OCR Loan |
| `ADB_G` | ADB Grant 0906 (GoN) | Netherlands funding channelled via ADB |
| `IFAD` | IFAD Loan | IFAD Loan |
| `GOB` | Government of Bangladesh | Memo-only; tax lines; GOB memo entries |

**Category plan** — 12 accounts:

| Name | Default `fapad_bd_code` |
|---|---|
| Cat 1 — Infrastructure Works | civil_works |
| Cat 2 — Vehicles, Equipment, Machinery & Packaging | purchase_asset |
| Cat 3a — Capacity Development & Training | supply_services |
| Cat 3b — Capacity Development & Support for Agribusiness & Livelihoods | supply_services |
| Cat 3c — Innovation Studies & Pilots | supply_services |
| Cat 4 — MIS upgrade, baseline & water quality monitoring | supply_services |
| Cat 5 — Consulting Services | supply_services |
| Cat 6 — Compensation (Land Acquisition) | land_acquisition |
| Cat 7 — Resettlement Surveys and Plans | supply_services |
| Cat 8 — Project Management | supply_services |
| Cat 9 — Project Office Rent | supply_services |
| Cat 10 — Financial Audits | supply_services |
| Staff on Deputation | pay_officers |
| O&M | repair_maint |

Managers may re-map `fapad_bd_code` per project as needed (per DR-5).

**Project plan** — not seeded; users create as needed.

### 5.3 Distribution helpers

Legacy helper (still used for WA receipt and Fund Release single-key distributions):

```python
def build_analytic_distribution(*analytic_accounts):
    """Each account gets 100% of its own plan (multi-plan model)."""
    return {str(acc.id): 100.0 for acc in analytic_accounts if acc}
```

Contract-based distribution (used by `account_move_lged.action_post`):

```python
def _build_contract_distribution(contract, project, category):
    dist = {str(project.id): 100.0, str(category.id): 100.0}
    for c in contract.funder_contribution_ids:
        if not float_is_zero(c.percentage, precision_digits=2):
            dist[str(c.funder_analytic_account_id.id)] = c.percentage
    return dist
```

---

## 6. Workflows

### 6.1 WA → Fund Receipt → Tranche

```
User (PMU)          WA record          Receipt wizard        account.move / tranche
   │                    │                    │                         │
   │ create WA          │                    │                         │
   │ type=advance       │                    │                         │
   │ funder=ADB_L,      │                    │                         │
   │ project=X,         │                    │                         │
   │ USD 100k,          │                    │                         │
   │ date_from/to,      │                    │                         │
   │ category lines     │                    │                         │
   │ (Σ = 100k USD)     │                    │                         │
   ├───────────────────►│                    │                         │
   │ action_submit      │ _check_category_   │                         │
   │                    │  lines_on_submit   │                         │
   │                    │ state=submitted    │                         │
   │ action_approve     │ state=approved     │                         │
   │ "Confirm Receipt"  │                    │                         │
   ├────────────────────────────────────────►│ open wizard             │
   │                    │                    │  defaults from WA;      │
   │                    │                    │  user enters rate=110   │
   │ confirm            │                    │                         │
   ├────────────────────────────────────────►│ validate                │
   │                    │                    ├────────────────────────►│  Post move
   │                    │                    │                         │  Dr. 109101 (100k USD)
   │                    │                    │                         │  Cr. 209101
   │                    │                    │                         │  analytic: ADB_L + X
   │                    │                    ├────────────────────────►│  Create tranche
   │                    │                    │                         │  (ADB_L, X, PMU,
   │                    │                    │                         │   receipt_date,
   │                    │                    │                         │   usd=100k, rate=110,
   │                    │                    │                         │   bdt=11M,
   │                    │                    │                         │   remaining=11M)
   │                    │◄───────────────────┤                         │
   │                    │ state=funds_       │                         │
   │                    │  received          │                         │
   │                    │ move_id,           │                         │
   │                    │ tranche_id set     │                         │
```

For a **Replenishment** WA: on `funds_received`, the wizard also calls `wa._link_consumptions_to_this_wa()` which marks each summed `lged.funder.bdt.consumption.replenished_by_wa_id = wa.id`.

### 6.2 Fund Release (unchanged from prior design)

Dual-post via `sudo().with_company()`. Same `ref` on both entries. Does not touch tranches. Cancel reverses both moves.

### 6.3 Contract creation

```
PIU accountant                  Contract
   │                               │
   │ create draft contract         │
   │  partner=ABC,                 │
   │  PIU=DHA,                     │
   │  project=X,                   │
   │  category=Cat 1,              │
   │  date_from/to,                │
   │  [ADB_L 40, ADB_G 25, IFAD 35]│
   ├──────────────────────────────►│  state=draft
   │ action_activate               │  _check_percentages_sum → OK (100%)
   ├──────────────────────────────►│  state=active
   │                               │
   │ ...time passes, bills posted..│
   │                               │
   │ action_terminate              │  state=terminated
   ├──────────────────────────────►│  existing bills unaffected; new bills blocked
```

### 6.4 PIU vendor bill → Payment → FIFO

```
PIU user     account.move (bill)   account.payment       tranche / consumption
   │              │                        │                     │
   │ create bill  │                        │                     │
   │ partner=ABC  │                        │                     │
   ├─────────────►│                        │                     │
   │ select       │ onchange:              │                     │
   │ contract     │  copy project+category,│                     │
   ├─────────────►│  propagate multi-      │                     │
   │              │  funder distribution   │                     │
   │              │                        │                     │
   │ action_post  │ override:              │                     │
   ├─────────────►│  1. propagate analytic │                     │
   │              │  2. tag tax = GOB      │                     │
   │              │  3. split AP (3 lines) │                     │
   │              │  4. warn if OOR date   │                     │
   │              │  5. super()            │                     │
   │              │                        │                     │
   │ Register Pay │                        │                     │
   │  journal=DHA │                        │                     │
   │  ADB_L PA    │                        │                     │
   │  amount=36k  │                        │                     │
   ├─────────────────────────────────────►│ _create_payments:   │
   │              │                        │  funder=ADB_L       │
   │              │                        │  pct=40             │
   │              │                        │  expected=90k*40%=36│
   │              │                        │  amount matches → OK│
   │              │                        │  super()            │
   │              │                        │                     │
   │              │                        │ action_post:        │
   │              │                        │  super() reconciles │
   │              │                        │   ADB_L AP line     │
   │              │                        ├────────────────────►│ _consume_fifo(
   │              │                        │                     │  funder=ADB_L,
   │              │                        │                     │  project=X, pmu=PMU,
   │              │                        │                     │  bdt=36k)
   │              │                        │                     │ pick oldest ADB_L/X tranche
   │              │                        │                     │ take=min(11M, 36k)=36k
   │              │                        │                     │ create consumption
   │              │                        │                     │ tranche.remaining -= 36k
```

### 6.5 Replenishment WA auto-calc

```
User (PMU)         Replenishment WA        FIFO query          Consumption ledger
   │                     │                    │                       │
   │ create WA           │                    │                       │
   │  type=replenishment │                    │                       │
   │  funder=ADB_L,      │                    │                       │
   │  project=X,         │                    │                       │
   │  date_from/to       │                    │                       │
   ├────────────────────►│ on create /        │                       │
   │                     │ Recompute button:  │                       │
   │                     ├───────────────────►│ SELECT usd_equivalent │
   │                     │                    │ FROM consumption      │
   │                     │                    │ WHERE funder=ADB_L    │
   │                     │                    │   AND project=X       │
   │                     │                    │   AND payment_date    │
   │                     │                    │     BETWEEN df AND dt │
   │                     │                    │   AND replenished_    │
   │                     │                    │       by_wa_id IS NULL│
   │                     │                    ├──────────────────────►│
   │                     │                    │◄──────────────────────┤
   │                     │◄───────────────────┤ Σ usd_equivalent = X  │
   │                     │ requested_amount=X │                       │
   │                     │ (user may override)│                       │
   │                     │                    │                       │
   │ (usual submit →     │                    │                       │
   │  approve → receipt) │                    │                       │
   │                     │                    │                       │
   │ receipt confirmed   │                    │                       │
   │                     │ on funds_received: │                       │
   │                     │  mark consumptions │                       │
   │                     │  with              │                       │
   │                     │  replenished_by_   │                       │
   │                     │   wa_id = self.id  ├──────────────────────►│ ✓ locked
   │                     │                    │                       │
   │                     │  create new tranche│                       │
   │                     │   at new rate      │                       │
```

### 6.6 GOB Memo Disbursement

```
User (PMU)        GOB disbursement    account.move (memo)
   │                    │                    │
   │ create draft       │                    │
   │  direction=receipt │                    │
   │  project=X         │                    │
   │  amount_bdt=1.8M   │                    │
   ├───────────────────►│ state=draft        │
   │ action_post        │                    │
   ├───────────────────►│                    │
   │                    ├───────────────────►│ Post memo entry:
   │                    │                    │  Dr. GOB Cash (109401)
   │                    │                    │  Cr. GOB Adv Pay (209401)
   │                    │                    │  Journal: GOB Memo (general)
   │                    │                    │  analytic: GOB + Project X
   │                    │                    │  Both lines tagged
   │                    │◄───────────────────┤
   │                    │ state=posted       │
   │                    │ memo_move_id set   │
```

No tranche is created. No FX conversion. GOB is BDT throughout.

---

## 7. Cross-Company Posting Mechanism

Fund Release uses `sudo().with_company()` on both sides — see §3.4. All other flows (contract-based bills, payments, GOB memo, receipt wizard) are single-company.

**FIFO tranches** live cross-company:
- `pmu_company_id` field pins each tranche to a PMU.
- `company_id` on the tranche model is left blank (`_check_company_auto = False`), following the analytic-plan precedent.
- Payment posts happen in PIU context and call the FIFO engine via `sudo()`. The engine reads and writes tranches ignoring the caller's `company_id`.
- No record rule scopes tranches by company — they are cross-company reference data (like analytic accounts).

---

## 8. FAPAD Report Architecture

### 8.1 Data flow

```
   Wizard inputs                    Composer                        Output
   ──────────────                   ────────                        ──────
   date_from, date_to    ┌──────────────────────────┐
   project               │ 1. Run 4 SQL rollups     │
   reporting_fx_rate     │    (§8.2)                │       ┌────────────────┐
   include_gob   ───────►│ 2. Build sheet dataframes│──────►│ xlsxwriter     │
                         │ 3. Compose formulas &    │       │ workbook       │
                         │    cross-refs            │       │ (11 sheets)    │
                         └──────────────────────────┘       └────────────────┘
```

Everything is materialised at report time. No stored aggregates (per NFR-9: determinism).

### 8.2 Query specifications

**Q1 (Expense rollup by dimensions):**

```sql
SELECT
    aml.company_id,
    (aml.analytic_distribution -> 'funder_id')::text  AS funder_id,
    (aml.analytic_distribution -> 'project_id')::text AS project_id,
    (aml.analytic_distribution -> 'category_id')::text AS category_id,
    aa.fapad_bd_code                                   AS bd_code,
    SUM(CASE WHEN aml.date BETWEEN :date_from AND :date_to
             THEN aml.balance ELSE 0 END)              AS period_balance,
    SUM(CASE WHEN aml.date <= :date_to
             THEN aml.balance ELSE 0 END)              AS cumulative_balance
FROM account_move_line aml
JOIN account_move am ON am.id = aml.move_id
LEFT JOIN account_analytic_account aa ON aa.id = (aml.analytic_distribution -> 'category_id')::int
WHERE am.state = 'posted'
  AND am.company_id IN :company_ids
  AND aml.analytic_distribution ? :project_key           -- filter by report's project
  AND aml.display_type NOT IN ('line_note', 'line_section')
GROUP BY 1, 2, 3, 4, 5;
```

(Pseudo-SQL — actual implementation shreds `analytic_distribution` JSONB with `jsonb_each` to handle multiple funder keys per line.)

**Q2 (Bank balances by journal, opening + closing):**

```sql
SELECT
    aml.company_id,
    aml.journal_id,
    j.name                                             AS journal_name,
    (aml.analytic_distribution -> 'funder_id')::text   AS funder_id,
    SUM(CASE WHEN aml.date < :date_from
             THEN aml.balance ELSE 0 END)              AS opening,
    SUM(CASE WHEN aml.date <= :date_to
             THEN aml.balance ELSE 0 END)              AS closing
FROM account_move_line aml
JOIN account_move am ON am.id = aml.move_id
JOIN account_journal j ON j.id = aml.journal_id
WHERE am.state = 'posted'
  AND j.type = 'bank'
  AND am.company_id IN :company_ids
GROUP BY 1, 2, 3, 4;
```

**Q3 (WA register):**

```sql
SELECT wa.id, wa.name, wa.wa_type, wa.date, wa.funder_analytic_account_id,
       wa.received_amount, wa.usd_bdt_rate_at_receipt,
       json_agg(json_build_object(
         'category_id', wcl.category_analytic_account_id,
         'amount_usd', wcl.amount_usd
       )) AS category_lines
FROM lged_withdrawal_application wa
LEFT JOIN lged_wa_category_line wcl ON wcl.wa_id = wa.id
WHERE wa.state = 'funds_received'
  AND wa.project_analytic_account_id = :project_id
  AND wa.date BETWEEN :date_from AND :date_to
GROUP BY wa.id;
```

**Q4 (Budget rollup):**

```sql
SELECT funder_analytic_account_id, project_analytic_account_id,
       category_analytic_account_id, currency_id,
       budget_amount, date_from, date_to
FROM lged_category_budget
WHERE project_analytic_account_id = :project_id
  AND date_from <= :report_to
  AND date_to   >= :report_from;
```

Pro-rata applied in Python (§3.11).

**Q5 (GOB register):**

```sql
SELECT direction, date, amount_bdt
FROM lged_gob_disbursement
WHERE state = 'posted'
  AND project_analytic_account_id = :project_id
  AND date BETWEEN :date_from AND :date_to;
```

### 8.3 Presentation layer

- **Lac BDT conversion**: divide raw BDT by 100,000 at cell-write time in the composer. Database stores raw BDT.
- **BDT→USD**: only for FS balance-sheet presentation cells that quote USD. Uses `reporting_fx_rate_bdt_per_usd` (BDT per 1 USD) from the wizard: `usd = bdt / fx_rate`.
- **Tranche USD equivalents**: stay at historical rate (`consumption.usd_equivalent`), never re-valued via reporting rate.
- **Opening balance**: computed as balance at close of `date_from - 1`.
- **Period**: `[date_from, date_to]` inclusive.
- **Cumulative closing**: balance at close of `date_to`.

### 8.4 Sheet composition (composer responsibilities)

| Sheet | Data source (Q# from §8.2) | Notes |
|---|---|---|
| Financial Statements | Q1 (expenses), Q2 (cash), Q3 (WA receipts), Q5 (GOB), Q4 (implicit) | BD-code rollup via Q1.bd_code |
| Sources and Uses | Q3 (receipts), Q1 (expenses), Q4 (budget), Q5 (GOB) | Actual/Budget columns |
| Project Activity & Budget | Q1 grouped by category, Q4 grouped by category | 12 category rows |
| Cash Flows | Q2 (opening + closing), Q3 (receipts), Q1 (expenses) | Reconciliation to closing cash |
| Notes-1 §5 | Q2 filtered by PIU × funder | 42 × 3 matrix; one row per (district, DP instrument) |
| Notes-1 §6 | Q5 | Disbursement + Refund totals |
| Notes-1 §7 | Q3 grouped by funder × wa_type | Advance / Direct / Others rows |
| Notes-2 | Q1 + Q4 by (source ∈ {GOB, DP}) × category | Two sub-tables |
| Notes-3 | Q3 × category (SOE/Direct/Imprest) reconciled to Q1 | Reconciliation table |
| Notes-4 | Q3 with category_lines expanded | WA register with per-category columns |
| Notes-5 | Q1 filtered to "other resources" analytic | Small table |
| Notes-6 / Notes-6(2) | Q1 / Q4 percentages per category | Implementation % |

Cross-sheet cell references in the workbook are preserved by using named ranges or by hard-coding cell coordinates in the composer's cell map (since the template layout is fixed).

---

## 9. Security Model

`security/ir.model.access.csv`:

| Model | Managers | Billing users |
|---|---|---|
| `lged.withdrawal.application` | R/W/C/U | R/W/C (no unlink) |
| `lged.wa.category.line` | R/W/C/U | R/W/C (no unlink) |
| `lged.fund.release` | R/W/C/U | R only |
| `lged.contract` | R/W/C/U | R/W/C (no unlink) |
| `lged.contract.funder.contribution` | R/W/C/U | R/W/C (no unlink) |
| `lged.gob.disbursement` | R/W/C/U | R only |
| `lged.category.budget` | R/W/C/U | R only |
| `lged.funder.bdt.tranche` | **R only** | R only |
| `lged.funder.bdt.consumption` | **R only** | R only |
| `lged.pmu.setup.wizard` | R/W/C/U | ✗ |
| `lged.company.setup.wizard` | R/W/C/U | ✗ |
| `lged.wa.receipt.wizard` | R/W/C/U | R/W/C |
| `lged.report.fapad.wizard` | R/W/C/U | R/W/C (execute) |

Tranche and Consumption are system-managed. UI mutation is disallowed to preserve NFR-7 (FIFO consistency). Mutations happen only via `sudo()` from the receipt wizard and payment hooks.

**Hardening on record buttons:**
- `action_activate` / `action_terminate` on `lged.contract`: `groups="account.group_account_manager"`.
- `action_confirm` on `lged.fund.release`: `groups="account.group_account_manager"`.
- `action_post` on `lged.gob.disbursement`: `groups="account.group_account_manager"`.

---

## 10. Setup Wizards (idempotency contract)

All primitives live in `wizards/setup_helpers.py` — every mutation goes through `ensure_*` helpers that search-first, then create-if-missing. **No `unlink` or "reset" logic** (BR-7).

Key helpers:
- `ensure_account(env, company, code, name, account_type, currency)` — search by `(code, company_ids in company)`.
- `ensure_bank_journal(env, company, name, short_code, default_account, currency)` — search by `(name, company_id)`.
- `ensure_exchange_difference_journal(env, company)` — wires `company.currency_exchange_journal_id` if absent.
- `ensure_gob_memo_journal(env, company)` — creates a `general`-type journal named "GOB Memo" at PMU (new for this design).
- `setup_pmu_funder_accounts(env, company)` — orchestrates the PMU setup for all 3 DP instruments plus GOB memo accounts.
- `setup_piu_funder_accounts(env, company, district_code)` — orchestrates PIU setup for all 3 DP instruments.
- `setup_piu_gob_accounts(env, company, district_code)` — GOB tax scaffolding (unchanged from prior design).

**`FUNDER_CODES` constant:**

```python
FUNDER_CODES = ("ADB_L", "ADB_G", "IFAD")   # DP instruments — get bank journals
GOB_CODE     = "GOB"                         # memo-only funder analytic
```

The GOB code is intentionally separate — code paths that iterate `FUNDER_CODES` should not accidentally create GOB bank journals.

---

## 11. Views & UI

| View file | Views |
|---|---|
| `views/menus.xml` | Root **LGED Donor Funds** (seq 60) with children: **Withdrawal Applications**, **Fund Releases**, **Contracts**, **GOB Disbursements**, **Budgets**, **FIFO Ledger** (submenu: Tranches, Consumptions), **Reports** (FAPAD Export), **Configuration** (PMU Setup, PIU Setup) |
| `views/withdrawal_application_views.xml` | List (columns: name, wa_type, date, funder, project, requested/received, state); form (header buttons, wa_type-conditional fields, category-lines O2m widget, smart buttons for move / tranche / consumptions) |
| `views/fund_release_views.xml` | List + form (smart buttons for both moves) |
| `views/contract_views.xml` | List + form (funder-contribution O2m editable in-place; project + category fields; state buttons; smart button to bills) |
| `views/gob_disbursement_views.xml` | List (direction, date, project, amount) + form (state buttons; smart button to memo move) |
| `views/category_budget_views.xml` | List (funder × project × category × period) + form (with a "duplicate for next period" button as a UX convenience) |
| `views/bdt_tranche_views.xml` | Read-only list + form; drill-down to consumption_ids |
| `views/bdt_consumption_views.xml` | Read-only list + form |
| `views/account_move_lged_views.xml` | Inherits `account.view_move_form`; adds **LGED Fund Tracking** tab (visible for PIU vendor bills only), fields for contract + project + category, info alert explaining split behaviour |
| `wizards/*_views.xml` | Wizard forms (PMU setup, PIU setup, WA receipt wizard, FAPAD report wizard) |

No custom OWL components required for the initial build. FAPAD export is a standard wizard → `ir.actions.report` → xlsx download.

---

## 12. Design Decisions & Rejected Alternatives

| Decision | Chosen | Rejected | Why |
|---|---|---|---|
| Company topology | 43 separate `res.company` (parent + 42 children) | Single company + analytic-only; PMU-with-branches | Analytic-only can't enforce hard isolation; branches share COA/currency/fiscal locks |
| Funder-segregation mechanism | Dual: structural (per-funder journals/GLs) + analytic (Funder plan) | Single mechanism | Belt-and-braces — losing either weakens the guarantee |
| PMU→PIU transfer | Custom `lged.fund.release` with dual-post via Due-from/Due-to clearing | Native inter-company SO/PO/invoice | Native is trade-oriented; treasury has no products/taxes |
| Funder set | 3 DP instruments (`ADB_L`, `ADB_G`, `IFAD`) as full-flow + `GOB` as memo-only | (a) 3 funders with ADB unified; (b) 4 funders all with bank journals | (a) loses ADB Loan-vs-Grant per-instrument reporting the FAPAD sheet requires. (b) forces GOB bank journals for money that never enters our system (moves via iBAS++) |
| GOB tracking | Memo document (`lged.gob.disbursement`) posting to `general` journal | Full bank journal; or purely analytic tag with no document | GOB cash movement happens in iBAS++, not here — a memo document captures the *event* (with audit trail) without pretending Odoo holds the cash |
| WA workflow | Custom typed model (`advance` / `replenishment` / `direct`) with state machine + category lines | (a) Approvals app; (b) untyped single model | Approvals is generic; typing lets branch behaviour differ (auto-calc for Replenishment) without duplicating models. Category lines fold Notes-4 into the WA itself |
| Category dimension | Third analytic plan with `fapad_bd_code` on the account | (a) Selection field on `account.move`; (b) Product-based mapping | Analytic plan gives cross-plan distribution semantics for free; `fapad_bd_code` puts BD-code mapping in one place |
| Category on contract | One category per contract | Category on bill or bill line | Every FAPAD-tracked spend is against a contract; multi-category work should be split into separate contracts. Aligns with how funder split already works |
| Analytic plan scoping | `company_id = NULL` on plans and accounts | Per-company plans | Cross-company reporting is a hard requirement (43 companies feed one FAPAD report) |
| GL code ranges | PMU `109xxx`, PIU `119xxx`, GOB `129xxx`, Liabilities `209xxx` | Same codes on both PMU and PIU | Odoo 19 enforces per-company code uniqueness |
| Payment guard | Token-aware regex match on journal name | Explicit `lged_funder_id` M2o on `account.journal` | Fewer schema changes; journals only created by our wizards so naming is deterministic. Token match (`\b(ADB_L|ADB_G|IFAD)\b`) disambiguates `ADB_L` from `ADB_G` |
| Tax analytic tag | GOB on tax lines | Funder on tax lines | VAT/AIT are government obligations, not project spend |
| Setup wizards | Idempotent grow-only | One-shot | 43-company rollout needs re-runnability |
| AP split | Option B — N lines by funder, each reconcilable independently | Single AP line with multi-key distribution | Per-funder AP visibility and clean partial-reconcile per funder |
| FIFO ledger persistence | Explicit `tranche` + `consumption` models with `remaining_bdt` incrementally decremented | Recompute-on-demand from receipts + paid bills | Explicit ledger is fast to query, easy to audit, and lets us link consumptions to specific replenishment WAs. Reversal correctness is critical (mitigated by NFR-7 invariant check) |
| FIFO consumption trigger | Payment `action_post` hook | Bill `action_post` hook; manual trigger | Bill post is accrual; we want cash-out event ("spent"). Manual is error-prone |
| Exchange rate source | Manual entry on receipt wizard + manual entry on FAPAD wizard | Pull from `res.currency.rate` | Bank advice is authoritative for FIFO; auditor-quoted rate is authoritative for reporting. `res.currency.rate` may not be current-day and shouldn't be trusted |
| Reporting FX rate | Separate wizard field, presentation-only | Reuse tranche rates | Balance-sheet cells convert BDT balances at report date (spot); tranche rates are historical. Different purposes; must not conflate (BR-19) |
| Contract percentages | Can be zero (`0 ≤ pct ≤ 100`, sum = 100) | Reject 0% funders | Explicit "GON contributes 0" is clearer than omitting; makes contract intent visible |
| Contract validity | Warning only, not blocking | Hard block on out-of-range invoice_date | Contract renewals often lag actual work; blocking creates operational friction |
| Budget model | Custom `lged.category.budget` with pro-rata overlap | Native `account.budget` (Enterprise) | Native is journal-oriented and Enterprise-only; custom model is 40 LOC and matches the report's shape exactly |
| Report engine | XLSX composer via `xlsxwriter` | Native `account.report`; QWeb HTML report | Native `account.report` can't lay out the 42×3 district matrix; QWeb HTML doesn't produce the auditor's expected xlsx. Composer gives full layout control |

---

## 13. Known Risks & Technical Debt

- **Journal-name-based payment guard** — brittle to renames. Both the guard and the FIFO trigger (via `analytic_distribution` extraction) depend on journal naming discipline enforced by the setup wizards.
- **No test suite at inception** — command to add: `--test-enable -u lged_donor_funds --stop-after-init`. Priority order: (1) FIFO consumption + reversal correctness (NFR-7 invariant test), (2) contract split arithmetic (rounding residue), (3) payment guard token match (ADB_L vs ADB_G disambiguation), (4) FAPAD determinism (byte-identical reruns).
- **GL code range vs `l10n_bd`** — verified outside `l10n_bd`'s range at design time. Retest if `l10n_bd` is installed.
- **Fund Release cancellation on ancient records** — if fiscal periods are locked, reversal fails with a generic Odoo error. Manager may need to unlock the period.
- **Multiple WAs feeding one Fund Release** — not modelled. `withdrawal_application_id` is single M2o. Acceptable for the current workflow.
- **`res.company.parent_id` grants no automatic user access** — the wizard's `grant_user_ids` is the only mechanism.
- **FIFO reversal correctness** — payment unreconcile must reverse consumptions and restore `tranche.remaining_bdt`. Any code path that unreconciles without triggering the reversal (direct DB manipulation, unusual `account.move.line` write patterns) will silently corrupt the ledger. NFR-7 invariant check is the safety net.
- **Contract percentage float drift** — `40.00 + 25.00 + 35.00 == 99.99999...`. Constraint uses `±0.01` tolerance; UI should round on entry.
- **Contract termination with in-flight payments** — terminating a contract mid-payment doesn't unwind; bills already posted continue to pay per the frozen split. Documented as intentional.
- **Manual rate typo** — user typo on `usd_bdt_rate` propagates through all subsequent FIFO calculations. Mitigation: form warning if the entered rate deviates by >5% from Odoo's `res.currency.rate` for that date; manager confirmation to save.
- **AP split changes AP-line count semantics** — third-party modules assuming "one AP line per bill" will misbehave. Verify compatibility if any such module is added.
- **Zero-percentage funder in contract** — legal (BR-11) but payment from a 0%-funder journal is blocked by the guard. Confirm this matches operational expectation.
- **Category budget pro-rata assumption** — linear time-based pro-rata may misrepresent lumpy spend (e.g. all Cat 6 land acquisition in Q1). If this becomes an issue, add a "profile" field on `lged.category.budget` (`even | front | back | custom`) and adjust the pro-rata calc.
- **FAPAD export scale** — 42 × 3 bank-balance rollup is the hot path. NFR-10 (< 30s for a 1-year range) requires the composite index in §3.9 plus caching of the analytic plan/account resolution per report run.

---

## 14. Extension Points (Future)

| Change | Where to touch |
|---|---|
| Add a 4th DP instrument | `wizards/setup_helpers.py`: extend `FUNDER_CODES` + `FUNDER_ACCOUNT_CODES`; add analytic account; re-run PMU + PIU wizards on every existing company; update payment-guard regex to include the new token |
| Require WA on Fund Release | `models/fund_release.py`: `withdrawal_application_id.required = True` |
| Amount cap (FR amount ≤ WA remaining) | `fund_release.py::action_confirm` before `_post_move` |
| Studio approval gate between submit and approve | No code change — `action_submit` / `action_approve` are separate specifically to allow Studio insertion |
| Consolidation for group-wide statements | Odoo Enterprise `account_consolidation` + one-time mapping. Due-from-PIU ↔ Due-to-PMU is the elimination line |
| GoB Revenue Budget / operational cost flow | New parallel document model, new set of GoB-tagged journals/GLs. Reuse `setup_helpers` primitives |
| Direct WA (ADB → international contractor) | Receipt wizard branches: `direct` type does NOT create a tranche (money never enters LGED books); posts a memo entry only |
| Payment guard hardening | Replace journal-name regex with explicit `lged_funder_code` M2o on `account.journal`, set by wizards |
| Contract amendments | New `lged.contract.amendment` model versioning percentages/dates while preserving bill history |
| Rate feed automation | Scheduled fetch from Bangladesh Bank; store fetched rate + timestamp on the receipt for audit |
| FIFO integrity monitor | Cron running NFR-7 invariant check across all `(funder, project, pmu_company)` tuples; email managers on drift |
| Cross-company user access model | Currently `res.users.company_ids` + wizard's `grant_user_ids`. For per-district roles, add `lged.district.role` model + record rules |
| Add more sheets to FAPAD | New `sheets/` module under `reports/`; register in composer's sheet map |

---

## 15. File Reference Quick-Look

| Concern | File |
|---|---|
| Manifest & data load order | `addons/lged_donor_funds/__manifest__.py` |
| WA model + typing + state machine | `addons/lged_donor_funds/models/withdrawal_application.py` |
| Fund Release + dual-post | `addons/lged_donor_funds/models/fund_release.py` |
| Contract + funder contribution | `addons/lged_donor_funds/models/contract.py` |
| GOB memo disbursement | `addons/lged_donor_funds/models/gob_disbursement.py` |
| Category budget | `addons/lged_donor_funds/models/category_budget.py` |
| FIFO tranche + consumption | `addons/lged_donor_funds/models/bdt_tranche.py` |
| PIU vendor bill extension | `addons/lged_donor_funds/models/account_move_lged.py` |
| Payment guard (proportional) | `addons/lged_donor_funds/models/account_payment_lged.py` |
| Payment post hook (FIFO) | `addons/lged_donor_funds/models/account_payment_hook.py` |
| Analytic account extension (`fapad_bd_code`) | `addons/lged_donor_funds/models/analytic_account_lged.py` |
| Shared setup primitives | `addons/lged_donor_funds/wizards/setup_helpers.py` |
| PMU setup wizard | `addons/lged_donor_funds/wizards/pmu_setup_wizard.py` |
| PIU CSV setup wizard | `addons/lged_donor_funds/wizards/company_setup_wizard.py` |
| WA receipt wizard | `addons/lged_donor_funds/wizards/wa_receipt_wizard.py` |
| FAPAD report wizard | `addons/lged_donor_funds/wizards/fapad_report_wizard.py` |
| FAPAD composer + SQL rollups | `addons/lged_donor_funds/reports/fapad_composer.py` |
| Analytic plans + accounts | `addons/lged_donor_funds/data/analytic_plans_data.xml` |
| Sequences | `addons/lged_donor_funds/data/ir_sequence_data.xml` |
| ACLs | `addons/lged_donor_funds/security/ir.model.access.csv` |
| Menus | `addons/lged_donor_funds/views/menus.xml` |
| Views (per model) | `addons/lged_donor_funds/views/*_views.xml` |
| Wizard forms | `addons/lged_donor_funds/wizards/*_views.xml` |
