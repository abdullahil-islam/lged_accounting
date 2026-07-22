"""Phase 4.6 — Vendor contracts with per-funder contribution split.

Every PIU vendor bill must reference an active ``lged.contract`` for the
same (partner, PIU). The contract's ``funder_contribution_ids`` define
how each bill's net cost splits across funders — validated to sum to 100%
(zero-percentage funders allowed, so a contract can explicitly show that
a funder does not contribute).

Contracts are PIU-scoped: ``company_id.parent_id`` must be set (i.e. it
must be a child company, not PMU). Signed by the PIU with local vendors.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class LgedContract(models.Model):
    _name = "lged.contract"
    _description = "LGED Vendor Contract"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, id desc"

    # ------------------------------------------------------------------ #
    # Core fields                                                          #
    # ------------------------------------------------------------------ #

    name = fields.Char(
        string="Contract Reference", required=True, copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("lged.contract"),
    )
    partner_id = fields.Many2one(
        "res.partner", string="Vendor", required=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="PIU Company", required=True, tracking=True,
        default=lambda self: self.env.company,
        help="The PIU that signed this contract. Must be a child company.",
    )
    date_from = fields.Date(
        string="Validity From", required=True, tracking=True,
    )
    date_to = fields.Date(
        string="Validity To", required=True, tracking=True,
    )
    project_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Project",
        domain="[('plan_id.name', '=', 'Project')]",
        tracking=True,
        help="Optional: if set, bills against this contract are pinned to this project. "
             "If unset, the project is entered per-bill.",
    )
    funder_contribution_ids = fields.One2many(
        "lged.contract.funder.contribution", "contract_id",
        string="Funder Contributions",
    )
    state = fields.Selection(
        [("draft", "Draft"),
         ("active", "Active"),
         ("terminated", "Terminated")],
        default="draft", copy=False, tracking=True,
    )
    notes = fields.Text()

    # ------------------------------------------------------------------ #
    # Reverse links + computed usage                                       #
    # ------------------------------------------------------------------ #

    bill_ids = fields.One2many(
        "account.move", "lged_contract_id", string="Bills",
    )
    bill_count = fields.Integer(compute="_compute_bill_count")
    total_billed = fields.Monetary(
        compute="_compute_total_billed", currency_field="currency_id",
    )
    currency_id = fields.Many2one(
        "res.currency", compute="_compute_currency", store=False,
    )

    def _compute_currency(self):
        for c in self:
            c.currency_id = c.company_id.currency_id

    @api.depends("bill_ids")
    def _compute_bill_count(self):
        for c in self:
            c.bill_count = len(c.bill_ids)

    @api.depends("bill_ids.state", "bill_ids.amount_total_signed")
    def _compute_total_billed(self):
        for c in self:
            posted = c.bill_ids.filtered(lambda b: b.state == "posted")
            c.total_billed = sum(posted.mapped("amount_total_signed"))

    # ------------------------------------------------------------------ #
    # Constraints                                                          #
    # ------------------------------------------------------------------ #

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for c in self:
            if c.date_from and c.date_to and c.date_from > c.date_to:
                raise ValidationError(_(
                    "Contract %s: Validity From must be on or before Validity To."
                ) % c.name)

    @api.constrains("company_id")
    def _check_piu_company(self):
        for c in self:
            if c.company_id and not c.company_id.parent_id:
                raise ValidationError(_(
                    "Contract %(name)s: company '%(comp)s' is not a PIU "
                    "(it has no parent company). Contracts must be signed at PIU level."
                ) % {"name": c.name, "comp": c.company_id.name})

    @api.constrains("state", "funder_contribution_ids")
    def _check_percentages_sum(self):
        """When active, the sum of funder percentages must be exactly 100 (+-0.01)."""
        for c in self:
            if c.state != "active":
                continue
            if not c.funder_contribution_ids:
                raise ValidationError(_(
                    "Contract %s: cannot activate without funder contributions."
                ) % c.name)
            total = sum(c.funder_contribution_ids.mapped("percentage"))
            if float_compare(total, 100.0, precision_digits=2) != 0:
                raise ValidationError(_(
                    "Contract %(name)s: funder percentages must sum to 100%%, got %(total).2f%%."
                ) % {"name": c.name, "total": total})

    # ------------------------------------------------------------------ #
    # State transitions                                                    #
    # ------------------------------------------------------------------ #

    def action_activate(self):
        for c in self:
            if c.state != "draft":
                raise UserError(_("Only Draft contracts can be activated."))
            # Sum constraint is enforced via @api.constrains on state change.
            c.state = "active"

    def action_terminate(self):
        for c in self:
            if c.state != "active":
                raise UserError(_("Only Active contracts can be terminated."))
            c.state = "terminated"

    def action_reset_to_draft(self):
        for c in self:
            if c.bill_ids:
                raise UserError(_(
                    "Cannot reset contract %s to draft: %d bill(s) reference it."
                ) % (c.name, len(c.bill_ids)))
            c.state = "draft"

    # ------------------------------------------------------------------ #
    # Helpers used by bill posting + payment guard                         #
    # ------------------------------------------------------------------ #

    def funder_pct(self, funder_code):
        """Return the % contribution for a funder code (ADB/IFAD/GON) as a float.
        Returns 0.0 if the funder is not listed in the contract.
        """
        self.ensure_one()
        for line in self.funder_contribution_ids:
            if line.funder_analytic_account_id.name == funder_code:
                return line.percentage
        return 0.0

    # ------------------------------------------------------------------ #
    # Smart button                                                         #
    # ------------------------------------------------------------------ #

    def action_open_bills(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Bills against contract %s") % self.name,
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("lged_contract_id", "=", self.id)],
        }


class LgedContractFunderContribution(models.Model):
    _name = "lged.contract.funder.contribution"
    _description = "LGED Contract Funder Contribution"
    _order = "sequence, id"

    sequence = fields.Integer(default=10)
    contract_id = fields.Many2one(
        "lged.contract", required=True, ondelete="cascade", index=True,
    )
    funder_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Funder", required=True,
        domain="[('plan_id.name', '=', 'Funder'), ('name', 'in', ['ADB', 'IFAD', 'GON'])]",
    )
    percentage = fields.Float(
        string="%", required=True, digits=(5, 2),
        help="Contribution percentage (0.00 - 100.00). Zero allowed to make "
             "explicit that a funder does not contribute.",
    )

    _sql_constraints = [
        ("unique_funder_per_contract",
         "UNIQUE(contract_id, funder_analytic_account_id)",
         "A funder may appear at most once per contract."),
        ("percentage_range",
         "CHECK(percentage >= 0.0 AND percentage <= 100.0)",
         "Percentage must be between 0 and 100."),
    ]
