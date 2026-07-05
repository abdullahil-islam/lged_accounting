from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FundRelease(models.Model):
    _name = "lged.fund.release"
    _description = "LGED Fund Release (PMU -> PIU transfer)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    name = fields.Char(
        string="Reference", required=True, copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("lged.fund.release"),
    )
    date = fields.Date(string="Release Date", required=True, default=fields.Date.context_today, tracking=True)
    withdrawal_application_id = fields.Many2one(
        "lged.withdrawal.application", string="Withdrawal Application",
        domain="[('funder_analytic_account_id', '=', funder_analytic_account_id)]",
    )
    source_company_id = fields.Many2one(
        "res.company", string="From (PMU)", required=True,
        default=lambda self: self.env.company, tracking=True,
    )
    destination_company_id = fields.Many2one(
        "res.company", string="To (PIU)", required=True, tracking=True,
        domain="[('parent_id', '=', source_company_id)]",
    )
    funder_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Funder", required=True, tracking=True,
        domain="[('plan_id.name', '=', 'Funder')]",
    )
    project_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Project", required=True, tracking=True,
        domain="[('plan_id.name', '=', 'Project')]",
    )
    currency_id = fields.Many2one(
        "res.currency", string="Currency", required=True,
        default=lambda self: self.env.ref("base.BDT", raise_if_not_found=False),
    )
    amount = fields.Monetary(string="Amount", required=True, currency_field="currency_id", tracking=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("confirmed", "Confirmed"),
            ("cancelled", "Cancelled"),
        ],
        string="Status", default="draft", copy=False, tracking=True,
    )
    notes = fields.Text(string="Notes")

    @api.constrains("source_company_id", "destination_company_id")
    def _check_companies_differ(self):
        for release in self:
            if release.source_company_id == release.destination_company_id:
                raise ValidationError(self.env._("The source and destination company must be different."))

    def action_confirm(self):
        # Phase 3 will replace this with the dual-entry posting that debits
        # "Due from PIU (Funder)" on the PMU side and credits "Due to PMU
        # (Funder)" on the PIU side, both tagged with the funder/project
        # analytic accounts above.
        for release in self:
            if release.state != "draft":
                raise UserError(self.env._("Only draft fund releases can be confirmed."))
        self.write({"state": "confirmed"})

    def action_cancel(self):
        self.write({"state": "cancelled"})
