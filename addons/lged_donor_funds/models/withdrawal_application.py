from odoo import api, fields, models
from odoo.exceptions import UserError


class WithdrawalApplication(models.Model):
    _name = "lged.withdrawal.application"
    _description = "LGED Withdrawal Application (WA)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    name = fields.Char(
        string="WA Reference", required=True, copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("lged.withdrawal.application"),
    )
    date = fields.Date(string="Application Date", required=True, default=fields.Date.context_today, tracking=True)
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
    requested_amount = fields.Monetary(string="Requested Amount", required=True, currency_field="currency_id", tracking=True)
    received_amount = fields.Monetary(
        string="Received Amount", currency_field="currency_id", copy=False,
        help="Filled in when the corresponding fund receipt is confirmed (Phase 2).",
    )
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

    def action_mark_funds_received(self):
        # Phase 2 will replace this with an action that links to the actual
        # bank receipt entry in the funder's Designated Account journal and
        # computes received_amount from it instead of a manual state flip.
        for wa in self:
            if wa.state != "approved":
                raise UserError(self.env._("Only approved Withdrawal Applications can be marked as funds received."))
        self.write({"state": "funds_received"})
