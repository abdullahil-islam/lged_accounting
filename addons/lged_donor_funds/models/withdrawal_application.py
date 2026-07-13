"""Phase 0 (skeleton) + Phase 2 (fund receipt) implementation.

State machine:  draft → submitted → approved → funds_received (↔ cancelled)

Phase 2 adds:
  - move_id: link to the posted bank receipt journal entry created by the
    WaReceiptWizard (replaces the old manual state-flip).
  - action_open_receipt_wizard(): opens lged.wa.receipt.wizard in a dialog.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError


class WithdrawalApplication(models.Model):
    _name = "lged.withdrawal.application"
    _description = "LGED Withdrawal Application (WA)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    # ------------------------------------------------------------------ #
    # Core fields                                                          #
    # ------------------------------------------------------------------ #

    name = fields.Char(
        string="WA Reference", required=True, copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("lged.withdrawal.application"),
    )
    date = fields.Date(
        string="Application Date", required=True,
        default=fields.Date.context_today, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="PMU Company", required=True,
        default=lambda self: self.env.company, tracking=True,
    )
    funder_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Funder", required=True, tracking=True,
        domain="[('plan_id.name', '=', 'Funder')]",
    )
    project_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Project", required=True, tracking=True,
        domain="[('plan_id.name', '=', 'Project')]",
    )
    tranche = fields.Char(string="Tranche Reference")
    currency_id = fields.Many2one(
        "res.currency", string="Currency", required=True,
        default=lambda self: self.env.ref("base.USD", raise_if_not_found=False),
    )
    requested_amount = fields.Monetary(
        string="Requested Amount", required=True,
        currency_field="currency_id", tracking=True,
    )
    received_amount = fields.Monetary(
        string="Received Amount", currency_field="currency_id", copy=False,
        help="Populated automatically when the receipt wizard posts the bank entry (Phase 2).",
    )

    # ------------------------------------------------------------------ #
    # Phase 2: bank receipt journal entry link                             #
    # ------------------------------------------------------------------ #

    move_id = fields.Many2one(
        "account.move",
        string="Bank Receipt Entry",
        copy=False,
        readonly=True,
        help="The posted journal entry created when ADB's disbursement was "
             "confirmed (Dr. Designated Account / Cr. Donor Advance Payable).",
    )

    # ------------------------------------------------------------------ #
    # Workflow                                                             #
    # ------------------------------------------------------------------ #

    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "Submitted to ADB"),
            ("approved", "Approved"),
            ("funds_received", "Funds Received"),
            ("cancelled", "Cancelled"),
        ],
        string="Status", default="draft", copy=False, tracking=True,
    )
    notes = fields.Text(string="Notes")

    # ------------------------------------------------------------------ #
    # State-transition actions                                             #
    # ------------------------------------------------------------------ #

    def action_submit(self):
        for wa in self:
            if wa.state != "draft":
                raise UserError(self.env._("Only draft Withdrawal Applications can be submitted."))
        self.write({"state": "submitted"})

    def action_approve(self):
        for wa in self:
            if wa.state != "submitted":
                raise UserError(self.env._("Only submitted Withdrawal Applications can be approved."))
        self.write({"state": "approved"})

    def action_reset_to_draft(self):
        self.write({"state": "draft"})

    def action_cancel(self):
        self.write({"state": "cancelled"})

    # ------------------------------------------------------------------ #
    # Phase 2: open receipt wizard (replaces the old manual state flip)   #
    # ------------------------------------------------------------------ #

    def action_open_receipt_wizard(self):
        """Open the WA Receipt Wizard to record the ADB disbursement."""
        self.ensure_one()
        if self.state != "approved":
            raise UserError(
                self.env._("Only Approved Withdrawal Applications can confirm a receipt.")
            )
        return {
            "type": "ir.actions.act_window",
            "name": "Confirm Fund Receipt",
            "res_model": "lged.wa.receipt.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_withdrawal_application_id": self.id},
        }

    def action_open_bank_receipt_move(self):
        """Open the linked bank receipt journal entry (smart button)."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Bank Receipt Entry",
            "res_model": "account.move",
            "res_id": self.move_id.id,
            "view_mode": "form",
            "target": "current",
        }
