{
    "name": "LGED Donor Fund Tracking",
    "version": "19.0.5.0.0",
    "summary": "Track donor project funds from funders through PMU to PIUs and contractors",
    "description": """
LGED Donor Fund Tracking
=========================
Custom accounting extensions for LGED (Bangladesh) to track donor project
funds (ADB, IFAD, GON) end-to-end across the PMU and 42 district PIUs,
keeping each funder's money structurally separate at every level.

Phase 0 scope:
- Funder and Project analytic plans (global, cross-company)
- Withdrawal Application (WA) document skeleton
- Fund Release document skeleton (PMU → PIU transfers)
- Company setup wizard to bulk-create PIU companies from a CSV list

Phase 2 scope:
- WA receipt wizard: creates & posts the USD Designated Account bank receipt
  entry (Dr. Designated Account / Cr. Donor Advance Payable), links the
  move to the WA, and auto-populates received_amount.

Phase 3 scope:
- Fund Release confirmation: atomically posts two journal entries (PMU side
  Dr. Due-from-PIU / Cr. BDT-PA; PIU side Dr. BDT-PA / Cr. Due-to-PMU),
  cross-company via sudo().with_company(). Cancellation reverses both.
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
        "views/account_move_lged_views.xml",
        "wizards/company_setup_wizard_views.xml",
        "wizards/pmu_setup_wizard_views.xml",
        "wizards/wa_receipt_wizard_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": True,
}
