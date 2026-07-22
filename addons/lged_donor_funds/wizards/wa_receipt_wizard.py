"""Phase 2 (base) + Phase 4.5 (rate + tranche creation).

On confirmation the wizard:
1. Posts a bank receipt entry Dr. USD Designated Account / Cr. Donor Advance
   Payable, tagged Funder + Project.
2. Creates a lged.funder.bdt.tranche capturing the user-entered
   USD -> BDT rate, so future FIFO valuation uses this rate for BDT
   sourced from this receipt.
3. Writes move_id, tranche_id, usd_bdt_rate_at_receipt, received_amount,
   state=funds_received on the WA.
4. For Replenishment WAs, links the covered consumptions to this WA so
   they cannot be double-counted by a future Replenishment.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .setup_helpers import (
    FUNDER_CODES,
    FUNDER_ACCOUNT_CODES,
    build_analytic_distribution,
    get_account_by_code,
)


class WaReceiptWizard(models.TransientModel):
    _name = "lged.wa.receipt.wizard"
    _description = "Confirm ADB Fund Receipt for a Withdrawal Application"

    # ------------------------------------------------------------------ #
    # Fields                                                               #
    # ------------------------------------------------------------------ #

    withdrawal_application_id = fields.Many2one(
        "lged.withdrawal.application", string="Withdrawal Application",
        required=True, readonly=True,
    )
    receipt_date = fields.Date(
        string="Receipt Date", required=True, default=fields.Date.context_today,
    )
    currency_id = fields.Many2one(
        "res.currency", related="withdrawal_application_id.currency_id",
        readonly=True, string="Currency",
    )
    received_amount = fields.Monetary(
        string="Received Amount (USD)", required=True,
        currency_field="currency_id",
        help="Actual USD amount credited to the Designated Account.",
    )
    usd_bdt_rate = fields.Float(
        string="USD -> BDT Rate", required=True, digits=(12, 6),
        help="Rate at which USD is being converted to BDT. Captured onto the "
             "resulting tranche and used forever for FIFO valuation of BDT "
             "sourced from this receipt.",
    )
    bank_journal_id = fields.Many2one(
        "account.journal", string="Designated Account Journal", required=True,
        help="The USD bank journal for this funder in the PMU company.",
    )
    narration = fields.Char(string="Entry Narration")

    # ------------------------------------------------------------------ #
    # Onchange defaults                                                    #
    # ------------------------------------------------------------------ #

    @api.onchange("withdrawal_application_id")
    def _onchange_withdrawal_application_id(self):
        wa = self.withdrawal_application_id
        if not wa:
            return
        self.received_amount = wa.requested_amount
        funder_code = wa.funder_analytic_account_id.name
        journal = self.env["account.journal"].with_company(wa.company_id).search(
            [
                ("company_id", "=", wa.company_id.id),
                ("name", "=", f"PMU {funder_code} DA (USD)"),
            ],
            limit=1,
        )
        self.bank_journal_id = journal

    # ------------------------------------------------------------------ #
    # Action                                                               #
    # ------------------------------------------------------------------ #

    def action_confirm_receipt(self):
        self.ensure_one()
        wa = self.withdrawal_application_id

        if wa.state != "approved":
            raise UserError(_("Only Approved Withdrawal Applications can have a receipt confirmed."))
        if wa.wa_type == "direct":
            raise UserError(_("Direct WAs are not supported yet (Phase 8)."))
        if self.usd_bdt_rate <= 0:
            raise UserError(_("USD -> BDT rate must be greater than zero."))
        if self.received_amount <= 0:
            raise UserError(_("Received amount must be greater than zero."))

        funder_code = wa.funder_analytic_account_id.name
        if funder_code not in FUNDER_CODES:
            raise UserError(_(
                "Unknown funder '%s'. Expected one of: %s.",
                funder_code, ", ".join(FUNDER_CODES),
            ))

        company = wa.company_id

        # --- Resolve GL accounts -------------------------------------------
        da_code = FUNDER_ACCOUNT_CODES["designated"][funder_code]
        adv_code = FUNDER_ACCOUNT_CODES["donor_advance"][funder_code]
        da_account = get_account_by_code(self.env, company, da_code)
        donor_advance_account = get_account_by_code(self.env, company, adv_code)
        if not da_account:
            raise UserError(_(
                "USD Designated Account (%s) not found for company '%s'. "
                "Please run the PMU Setup Wizard first.",
                da_code, company.name,
            ))
        if not donor_advance_account:
            raise UserError(_(
                "Donor Advance Payable account (%s) not found for company '%s'. "
                "Please run the PMU Setup Wizard first.",
                adv_code, company.name,
            ))
        if not self.bank_journal_id:
            raise UserError(_("Please select the bank journal for the Designated Account."))

        # --- Post the bank receipt entry -----------------------------------
        analytic_dist = build_analytic_distribution(
            wa.funder_analytic_account_id,
            wa.project_analytic_account_id,
        )
        line_name = self.narration or f"ADB Fund Receipt - {funder_code} - {wa.name}"

        move_vals = {
            "move_type": "entry",
            "journal_id": self.bank_journal_id.id,
            "date": self.receipt_date,
            "company_id": company.id,
            "ref": wa.name,
            "line_ids": [
                fields.Command.create({
                    "account_id": da_account.id,
                    "name": line_name,
                    "debit": self.received_amount,
                    "credit": 0.0,
                    "currency_id": wa.currency_id.id,
                    "analytic_distribution": analytic_dist,
                }),
                fields.Command.create({
                    "account_id": donor_advance_account.id,
                    "name": line_name,
                    "debit": 0.0,
                    "credit": self.received_amount,
                    "currency_id": wa.currency_id.id,
                    "analytic_distribution": analytic_dist,
                }),
            ],
        }
        move = self.env["account.move"].sudo().with_company(company).create(move_vals)
        move.action_post()

        # --- Create the BDT tranche (Phase 4.5) ---------------------------
        # NOTE: PMU is `company` here (WAs are created at PMU level and
        # PMU.parent_id is False). If the receipt company is somehow a child,
        # walk up to find the PMU root — should never happen but defensive.
        pmu_company = company if not company.parent_id else company.parent_id
        tranche = self.env["lged.funder.bdt.tranche"].sudo().create({
            "funder_analytic_account_id": wa.funder_analytic_account_id.id,
            "project_analytic_account_id": wa.project_analytic_account_id.id,
            "pmu_company_id": pmu_company.id,
            "receipt_date": self.receipt_date,
            "usd_amount": self.received_amount,
            "usd_bdt_rate": self.usd_bdt_rate,
            "remaining_bdt": self.received_amount * self.usd_bdt_rate,
            "source_wa_id": wa.id,
        })

        # --- Update the WA --------------------------------------------------
        wa.write({
            "state": "funds_received",
            "received_amount": self.received_amount,
            "usd_bdt_rate_at_receipt": self.usd_bdt_rate,
            "move_id": move.id,
            "tranche_id": tranche.id,
        })

        # --- For Replenishment: mark covered consumptions --------------------
        wa._link_consumptions_to_this_wa()

        return {"type": "ir.actions.act_window_close"}
