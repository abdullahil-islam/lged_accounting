"""Shared setup helpers for PMU + PIU configuration wizards.

Both wizards call the same primitives so the accounting scaffold stays
consistent across the 43 companies, and every action is idempotent —
rerunning a wizard against an already-configured company is a no-op.

Account codes deliberately live in the 109xxx / 209xxx range, which is
unused by the Bangladesh localization (l10n_bd occupies 100xxx-501107),
so this module can coexist with l10n_bd on the same company without
code collisions.
"""
from odoo.exceptions import UserError


FUNDER_CODES = ("ADB", "IFAD", "GON")


FUNDER_ACCOUNT_CODES = {
    # PMU accounts
    "designated":    {"ADB": "109101", "IFAD": "109102", "GON": "109103"},  # PMU USD DA
    "project":       {"ADB": "109201", "IFAD": "109202", "GON": "109203"},  # PMU BDT PA
    "due_from":      {"ADB": "109301", "IFAD": "109302", "GON": "109303"},  # PMU Due-from-PIU
    "donor_advance": {"ADB": "209101", "IFAD": "209102", "GON": "209103"},  # PMU Donor Advance
    # PIU accounts — MUST use different codes from PMU because Odoo 19 Enterprise
    # enforces account code uniqueness across the parent-child company hierarchy.
    "piu_project":   {"ADB": "119201", "IFAD": "119202", "GON": "119203"},  # PIU BDT PA
    "due_to":        {"ADB": "209301", "IFAD": "209302", "GON": "209303"},  # PIU Due-to-PMU
}

# Unique 5-char journal codes for the 6 PMU journals (3 funders × 2 types).
# Cannot be generated dynamically via [:5] truncation because
# P{IFAD}D[:5] == P{IFAD}P[:5] == 'PIFAD', violating the per-company
# unique constraint on account_journal.code.
_PMU_DA_CODES = {"ADB": "PADBU", "IFAD": "PIFDU", "GON": "PGNDU"}  # Designated Acct (USD)
_PMU_PA_CODES = {"ADB": "PADBB", "IFAD": "PIFDB", "GON": "PGNDB"}  # Project Acct (BDT)

# GOB (Government of Bangladesh) accounts — per PIU, shared across all funders.
# These are used for VAT and AIT tax liabilities and the GOB bank account.
GOB_ACCOUNT_CODES = {
    "ait_payable":    "129101",  # AIT withheld from contractor, payable to NBR
    "vat_input_tax":  "129201",  # Dr. side of balanced VAT entry (expense)
    "vat_payable":    "129202",  # Cr. side of balanced VAT entry (liability to NBR)
    "gob_cash":       "129301",  # GOB bank account GL (iBAS++/treasury account)
}

# GOB journal short code: '{district_code}GOB' truncated to 5 chars.
# e.g. DHA -> DHAGO (only first 3 chars of district used to stay in 5-char limit)
def _piu_gob_journal_code(district_code):
    return f"{district_code[:3]}GOB"[:5].upper()


def get_account_by_code(env, company, code):
    """Return the account.account with *code* scoped to *company*.

    Filters by (company_ids in [company.id]) so we only find accounts that
    explicitly belong to this company — never an inherited parent account.
    Returns an empty recordset (not None) when not found.
    """
    return env["account.account"].with_company(company).search(
        [("code", "=", code), ("company_ids", "in", [company.id])],
        limit=1,
    )


def build_analytic_distribution(*analytic_accounts):
    """Build the Odoo 19 analytic_distribution JSON dict from analytic accounts.

    Each account gets 100 % of its own plan independently (multi-plan model).
    None / falsy entries are silently skipped.

    Example::

        build_analytic_distribution(funder_account, project_account)
        # → {"42": 100.0, "17": 100.0}
    """
    return {
        str(acc.id): 100.0
        for acc in analytic_accounts
        if acc
    }


def get_currency(env, name):
    currency = env["res.currency"].with_context(active_test=False).search(
        [("name", "=", name)], limit=1,
    )
    if not currency:
        raise UserError(env._("Currency '%s' not found in the database.", name))
    if not currency.active:
        currency.active = True
    return currency


def get_funder_analytic_account(env, funder_code):
    account = env["account.analytic.account"].search(
        [("name", "=", funder_code), ("plan_id.name", "=", "Funder")], limit=1,
    )
    if not account:
        raise UserError(env._(
            "Funder analytic account '%s' not found — reinstall the module or "
            "check data/analytic_plans_data.xml.", funder_code,
        ))
    return account


def ensure_account(env, company, *, code, name, account_type, currency=None):
    """Create a per-company GL account if it doesn't already exist.

    In Odoo 19, account.account is multi-company but asset_cash (Bank & Cash)
    accounts are explicitly blocked from being shared across companies.

    We therefore always search within the target company's own accounts only
    (company_ids contains company) rather than finding any account with that
    code.  This means PMU and each PIU each get their own account record for
    the same code — which is correct: every company must have its own chart.

    Idempotency: calling this a second time for the same company returns the
    existing record unchanged.
    """
    Account = env["account.account"].with_company(company)
    existing = Account.search(
        [("code", "=", code), ("company_ids", "in", [company.id])],
        limit=1,
    )
    if existing:
        return existing
    vals = {
        "code": code,
        "name": name,
        "account_type": account_type,
        "company_ids": [(6, 0, [company.id])],
    }
    if currency:
        vals["currency_id"] = currency.id
    return Account.create(vals)



def ensure_bank_journal(env, company, *, name, short_code, default_account, currency=None):
    """Create a per-company bank journal wired to a specific default GL account."""
    Journal = env["account.journal"].with_company(company)
    existing = Journal.search(
        [("name", "=", name), ("company_id", "=", company.id)], limit=1,
    )
    if existing:
        if not existing.default_account_id:
            existing.default_account_id = default_account
        return existing
    vals = {
        "name": name,
        "code": short_code[:5].upper(),
        "type": "bank",
        "company_id": company.id,
        "default_account_id": default_account.id,
    }
    if currency:
        vals["currency_id"] = currency.id
    return Journal.create(vals)


def ensure_exchange_difference_journal(env, company):
    """Native Odoo doesn't auto-create the exchange journal — do it once here."""
    if company.currency_exchange_journal_id:
        return company.currency_exchange_journal_id
    Journal = env["account.journal"].with_company(company)
    journal = Journal.search(
        [("company_id", "=", company.id), ("type", "=", "general"),
         ("name", "=", "Exchange Difference")], limit=1,
    )
    if not journal:
        journal = Journal.create({
            "name": "Exchange Difference",
            "code": "EXCH",
            "type": "general",
            "company_id": company.id,
        })
    company.currency_exchange_journal_id = journal
    return journal


def setup_pmu_funder_accounts(env, company):
    """One-time PMU configuration.

    Creates, for each funder (ADB / IFAD / GON):
      - USD Designated Account (bank journal + GL, currency-locked to USD)
      - BDT Project Account (bank journal + GL)
      - BDT Due-from-PIU clearing GL account (partner-reconciled at post time)

    Also activates USD/BDT currencies and wires the Exchange Difference
    journal so USD→BDT conversion works in Phase 3.
    """
    usd = get_currency(env, "USD")
    bdt = get_currency(env, "BDT")  # noqa: F841 — kept to force activation

    for funder in FUNDER_CODES:
        da_account = ensure_account(
            env, company,
            code=FUNDER_ACCOUNT_CODES["designated"][funder],
            name=f"Designated Account - {funder} (USD)",
            account_type="asset_cash",
            currency=usd,
        )
        ensure_bank_journal(
            env, company,
            name=f"PMU {funder} DA (USD)",
            short_code=_PMU_DA_CODES[funder],
            default_account=da_account,
            currency=usd,
        )
        pa_account = ensure_account(
            env, company,
            code=FUNDER_ACCOUNT_CODES["project"][funder],
            name=f"Project Account - {funder} (BDT)",
            account_type="asset_cash",
        )
        ensure_bank_journal(
            env, company,
            name=f"PMU {funder} PA (BDT)",
            short_code=_PMU_PA_CODES[funder],
            default_account=pa_account,
        )
        ensure_account(
            env, company,
            code=FUNDER_ACCOUNT_CODES["due_from"][funder],
            name=f"Due from PIU - {funder}",
            account_type="asset_current",
        )

        # Phase 2: credit side of the ADB disbursement receipt entry.
        ensure_account(
            env, company,
            code=FUNDER_ACCOUNT_CODES["donor_advance"][funder],
            name=f"Donor Advance Payable - {funder}",
            account_type="liability_current",
        )

    ensure_exchange_difference_journal(env, company)


def setup_piu_funder_accounts(env, company, district_code):
    """Per-PIU configuration.

    Creates, for each funder:
      - BDT Project Account (bank journal + GL)
      - BDT Due-to-PMU clearing GL account (partner-reconciled)

    Also calls setup_piu_gob_accounts() to create the GOB journal and tax
    records needed for VAT + AIT contractor payment splitting.
    """
    for funder in FUNDER_CODES:
        pa_account = ensure_account(
            env, company,
            code=FUNDER_ACCOUNT_CODES["piu_project"][funder],
            name=f"Project Account - {funder} (BDT)",
            account_type="asset_cash",
        )
        ensure_bank_journal(
            env, company,
            name=f"{district_code} {funder} PA (BDT)",
            short_code=f"{district_code}{funder}",
            default_account=pa_account,
        )
        ensure_account(
            env, company,
            code=FUNDER_ACCOUNT_CODES["due_to"][funder],
            name=f"Due to PMU - {funder}",
            account_type="liability_current",
        )

    setup_piu_gob_accounts(env, company, district_code)


def setup_piu_gob_accounts(env, company, district_code):
    """Create GOB (Government) accounts, journal, and tax records for a PIU.

    Creates (all idempotent):
      - 129101  AIT Payable           (liability_current)
      - 129201  VAT Input Tax         (asset_current)        Dr. side of VAT
      - 129202  VAT Payable           (liability_current)    Cr. side of VAT
      - 129301  GOB Cash Account      (asset_cash)           iBAS++ treasury
      - Journal: '{district_code} GOB' (bank type, default=129301)
      - Tax: 'VAT 15%'  — balanced (two repartition lines, zero AP impact)
      - Tax: 'AIT 10% (Withholding)' — negative (-10%), reduces vendor AP

    VAT design: two repartition lines (+100% VAT Input Tax, -100% VAT Payable)
    cancel each other in terms of AP impact, while creating the correct Dr/Cr
    GL entries.  AP to vendor remains = base − AIT only.
    """
    ait_payable = ensure_account(
        env, company,
        code=GOB_ACCOUNT_CODES["ait_payable"],
        name="AIT Payable",
        account_type="liability_current",
    )
    vat_input = ensure_account(
        env, company,
        code=GOB_ACCOUNT_CODES["vat_input_tax"],
        name="VAT Input Tax",
        account_type="asset_current",
    )
    vat_payable = ensure_account(
        env, company,
        code=GOB_ACCOUNT_CODES["vat_payable"],
        name="VAT Payable",
        account_type="liability_current",
    )
    gob_cash = ensure_account(
        env, company,
        code=GOB_ACCOUNT_CODES["gob_cash"],
        name="GOB Cash Account",
        account_type="asset_cash",
    )
    ensure_bank_journal(
        env, company,
        name=f"{district_code} GOB",
        short_code=_piu_gob_journal_code(district_code),
        default_account=gob_cash,
    )

    # Fetch the GOB analytic account (created by analytic_plans_data.xml).
    gob_analytic = env["account.analytic.account"].search(
        [("name", "=", "GOB"), ("plan_id.name", "=", "Funder")], limit=1,
    )
    gob_dist = {str(gob_analytic.id): 100.0} if gob_analytic else {}

    _ensure_tax_vat(env, company, vat_input, vat_payable, gob_dist)
    _ensure_tax_ait(env, company, ait_payable, gob_dist)


def _ensure_tax_vat(env, company, vat_input_account, vat_payable_account, gob_dist):
    """Create the balanced VAT 15% purchase tax for this PIU company (idempotent).

    Two repartition lines of equal and opposite sign mean the tax has zero net
    effect on vendor AP while correctly recording Dr. VAT Input Tax / Cr. VAT Payable.
    """
    Tax = env["account.tax"].with_company(company)
    existing = Tax.search(
        [("name", "=", "VAT 15%"), ("company_id", "=", company.id),
         ("type_tax_use", "=", "purchase")], limit=1,
    )
    if existing:
        return existing

    return Tax.create({
        "name": "VAT 15%",
        "type_tax_use": "purchase",
        "amount_type": "percent",
        "amount": 15.0,
        "company_id": company.id,
        "invoice_repartition_line_ids": [
            # Base line (required by Odoo, no account, used to compute tax amount)
            (0, 0, {"repartition_type": "base", "factor_percent": 100}),
            # Dr. VAT Input Tax (expense, GOB analytic)
            (0, 0, {
                "repartition_type": "tax",
                "factor_percent": 100,
                "account_id": vat_input_account.id,
                "analytic_distribution": gob_dist,
            }),
            # Cr. VAT Payable — negative factor cancels AP impact
            (0, 0, {
                "repartition_type": "tax",
                "factor_percent": -100,
                "account_id": vat_payable_account.id,
                "analytic_distribution": gob_dist,
            }),
        ],
        "refund_repartition_line_ids": [
            (0, 0, {"repartition_type": "base", "factor_percent": 100}),
            (0, 0, {
                "repartition_type": "tax",
                "factor_percent": 100,
                "account_id": vat_input_account.id,
                "analytic_distribution": gob_dist,
            }),
            (0, 0, {
                "repartition_type": "tax",
                "factor_percent": -100,
                "account_id": vat_payable_account.id,
                "analytic_distribution": gob_dist,
            }),
        ],
    })


def _ensure_tax_ait(env, company, ait_payable_account, gob_dist):
    """Create the AIT 10% withholding purchase tax (idempotent).

    Negative amount (-10%) reduces the move total, decreasing vendor AP by
    10% of the base and crediting AIT Payable (a government liability).
    """
    Tax = env["account.tax"].with_company(company)
    existing = Tax.search(
        [("name", "=", "AIT 10% (Withholding)"), ("company_id", "=", company.id),
         ("type_tax_use", "=", "purchase")], limit=1,
    )
    if existing:
        return existing

    return Tax.create({
        "name": "AIT 10% (Withholding)",
        "type_tax_use": "purchase",
        "amount_type": "percent",
        "amount": -10.0,
        "company_id": company.id,
        "invoice_repartition_line_ids": [
            (0, 0, {"repartition_type": "base", "factor_percent": 100}),
            (0, 0, {
                "repartition_type": "tax",
                "factor_percent": 100,
                "account_id": ait_payable_account.id,
                "analytic_distribution": gob_dist,
            }),
        ],
        "refund_repartition_line_ids": [
            (0, 0, {"repartition_type": "base", "factor_percent": 100}),
            (0, 0, {
                "repartition_type": "tax",
                "factor_percent": 100,
                "account_id": ait_payable_account.id,
                "analytic_distribution": gob_dist,
            }),
        ],
    })
