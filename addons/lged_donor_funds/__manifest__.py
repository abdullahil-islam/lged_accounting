{
    "name": "LGED Donor Fund Tracking",
    "version": "19.0.6.0.0",
    "summary": "Track donor project funds from funders through PMU to PIUs and contractors",
    "description": """
LGED Donor Fund Tracking
=========================
Custom accounting extensions for LGED (Bangladesh) to track donor project
funds (ADB, IFAD, GON) end-to-end across the PMU and 42 district PIUs,
keeping each funder's money structurally separate at every level.

Shipped:
- Phase 0/1: Funder & Project analytic plans; company hierarchy setup wizards
  (PMU one-time + PIU CSV bulk); per-funder journals and GL accounts.
- Phase 2: Withdrawal Application (WA) + fund receipt wizard.
- Phase 3: PMU->PIU Fund Release with atomic dual-post (Due-from/Due-to).
- Phase 4: Vendor bill funder tagging + payment journal guard (single-funder).

New in 19.0.6.0.0 (Phase 4.5 + 4.6):
- WA typing: advance / replenishment / direct (direct blocked - Phase 8).
- (date_from, date_to) coverage window on every WA.
- USD->BDT rate captured at receipt time (user-entered on wizard).
- FIFO BDT tranche ledger: lged.funder.bdt.tranche + lged.funder.bdt.consumption.
- Replenishment WA amount auto-computed from FIFO consumption of PIU payments.
- Vendor contracts: lged.contract + lged.contract.funder.contribution (%).
- Vendor bill AP split into per-funder lines (Option B).
- Proportional payment guard: amount == bill_net x funder_pct.
- Removes single-funder lged_funder_id on account.move (clean break).
""",
    "category": "Accounting/Accounting",
    "author": "LGED",
    "license": "LGPL-3",
    "depends": [
        "account",
        "analytic",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_sequence_data.xml",
        "data/analytic_plans_data.xml",
        "views/withdrawal_application_views.xml",
        "views/fund_release_views.xml",
        "views/contract_views.xml",
        "views/bdt_tranche_views.xml",
        "views/account_move_lged_views.xml",
        "wizards/company_setup_wizard_views.xml",
        "wizards/pmu_setup_wizard_views.xml",
        "wizards/wa_receipt_wizard_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": True,
}
