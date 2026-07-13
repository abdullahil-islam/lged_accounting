"""Phase 2 — ADB fund receipt confirmation wizard.

When ADB disburses USD into a PMU Designated Account the user triggers this
wizard from the Withdrawal Application form.  The wizard:

1. Pre-fills the receiving bank journal (PMU {FUNDER} DA (USD)) and the
   requested amount so the user only needs to confirm or override.
2. Creates a posted journal entry:
       Dr. USD Designated Account – {funder}   (109101/102/103)
       Cr. Donor Advance Payable  – {funder}   (209101/102/103)
   Both lines carry Funder + Project analytic tags.
3. Writes move_id, received_amount and state='funds_received' on the WA.
"""

from odoo import api, fields, models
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
        "lged.withdrawal.application",
        string="Withdrawal Application",
        required=True,
        readonly=True,
    )
    receipt_date = fields.Date(
        string="Receipt Date",
        required=True,
        default=fields.Date.context_today,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="withdrawal_application_id.currency_id",
        readonly=True,
        string="Currency",
    )
    received_amount = fields.Monetary(
        string="Received Amount",
        required=True,
        currency_field="currency_id",
        help="Actual USD amount credited to the Designated Account.  "
             "Pre-filled from the WA's requested amount; adjust if ADB "
             "disbursed a different figure.",
    )
    bank_journal_id = fields.Many2one(
        "account.journal",
        string="Designated Account Journal",
        required=True,
        help="The USD bank journal for this funder in the PMU company.  "
             "Auto-populated from the WA's funder; change only if needed.",
    )
    narration = fields.Char(
        string="Entry Narration",
        help="Optional free-text note posted on the journal entry.",
    )

    # ------------------------------------------------------------------ #
    # Defaults / onchange                                                  #
    # ------------------------------------------------------------------ #

    @api.onchange("withdrawal_application_id")
    def _onchange_withdrawal_application_id(self):
        wa = self.withdrawal_application_id
        if not wa:
            return
        self.received_amount = wa.requested_amount
        # Auto-locate the funder's USD DA journal in the PMU company.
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
        """Create the bank receipt journal entry and finalise the WA."""
        self.ensure_one()
        wa = self.withdrawal_application_id

        if wa.state != "approved":
            raise UserError(
                self.env._("Only Approved Withdrawal Applications can have a receipt confirmed.")
            )

        funder_code = wa.funder_analytic_account_id.name
        if funder_code not in FUNDER_CODES:
            raise UserError(
                self.env._("Unknown funder '%s'.  Expected one of: %s.", funder_code, ", ".join(FUNDER_CODES))
            )

        company = wa.company_id

        # --- Resolve GL accounts -------------------------------------------
        da_code = FUNDER_ACCOUNT_CODES["designated"][funder_code]
        adv_code = FUNDER_ACCOUNT_CODES["donor_advance"][funder_code]

        da_account = get_account_by_code(self.env, company, da_code)
        donor_advance_account = get_account_by_code(self.env, company, adv_code)

        if not da_account:
            raise UserError(
                self.env._(
                    "USD Designated Account (%s) not found for company '%s'.  "
                    "Please run the PMU Setup Wizard first.",
                    da_code, company.name,
                )
            )
        if not donor_advance_account:
            raise UserError(
                self.env._(
                    "Donor Advance Payable account (%s) not found for company '%s'.  "
                    "Please run the PMU Setup Wizard first.",
                    adv_code, company.name,
                )
            )

        if not self.bank_journal_id:
            raise UserError(
                self.env._("Please select the bank journal for the Designated Account.")
            )

        # --- Build analytic distribution (Odoo 19 multi-plan JSON field) ---
        analytic_dist = build_analytic_distribution(
            wa.funder_analytic_account_id,
            wa.project_analytic_account_id,
        )

        line_name = self.narration or f"ADB Fund Receipt – {funder_code} – {wa.name}"

        # --- Create and post the journal entry in PMU company context -------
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

        move = (
            self.env["account.move"]
            .sudo()
            .with_company(company)
            .create(move_vals)
        )
        move.action_post()

        # --- Update the WA --------------------------------------------------
        wa.write({
            "state": "funds_received",
            "received_amount": self.received_amount,
            "move_id": move.id,
        })

        return {"type": "ir.actions.act_window_close"}
