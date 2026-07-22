"""Phase 0 (skeleton) + Phase 2 (fund receipt) + Phase 4.5 (typing + FIFO).

State machine:  draft -> submitted -> approved -> funds_received (or cancelled)

WA types (Phase 4.5):
  - advance:        first receipt for a (funder, project); user enters amount.
  - replenishment:  reimbursement for BDT already spent; amount auto-computed
                    from lged.funder.bdt.consumption records in [date_from, date_to]
                    that are not yet linked to another Replenishment WA.
  - direct:         (Phase 8 placeholder) ADB pays international contractors
                    directly; blocked on create for now.

Phase 2 hooks: move_id -> the posted bank receipt entry created by the
receipt wizard.

Phase 4.5 hooks: tranche_id -> the tranche created by the receipt wizard
(one per successful receipt, regardless of WA type); consumption_ids -> for
Replenishment WAs, the consumptions summed to produce requested_amount.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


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
    wa_type = fields.Selection(
        [("advance", "Advance"),
         ("replenishment", "Replenishment"),
         ("direct", "Direct")],
        string="WA Type", required=True, default="advance", tracking=True,
        help="Advance: planned spend (user-entered amount). "
             "Replenishment: reimbursement for BDT spent (auto-computed from FIFO). "
             "Direct: ADB pays international contractors directly (Phase 8; not yet supported).",
    )
    date = fields.Date(
        string="Application Date", required=True,
        default=fields.Date.context_today, tracking=True,
    )
    date_from = fields.Date(
        string="Coverage From", required=True, tracking=True,
        default=fields.Date.context_today,
        help="Start of the period this WA covers. For Replenishment: the earliest "
             "payment_date included in auto-calc.",
    )
    date_to = fields.Date(
        string="Coverage To", required=True, tracking=True,
        default=fields.Date.context_today,
        help="End of the period this WA covers. For Replenishment: the latest "
             "payment_date included in auto-calc.",
    )
    company_id = fields.Many2one(
        "res.company", string="PMU Company", required=True,
        default=lambda self: self.env.company, tracking=True,
    )
    funder_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Funder", required=True, tracking=True,
        domain="[('plan_id.name', '=', 'Funder'), ('name', 'in', ['ADB', 'IFAD', 'GON'])]",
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
        help="Populated automatically when the receipt wizard posts the bank entry.",
    )
    usd_bdt_rate_at_receipt = fields.Float(
        string="USD -> BDT Rate at Receipt",
        digits=(12, 6), copy=False, tracking=True,
        help="The rate the user entered on the receipt wizard. Captured onto the "
             "resulting tranche and used forever after for FIFO valuation.",
    )

    # ------------------------------------------------------------------ #
    # Phase 2/4.5 links                                                    #
    # ------------------------------------------------------------------ #

    move_id = fields.Many2one(
        "account.move", string="Bank Receipt Entry", copy=False, readonly=True,
        help="The posted journal entry created when ADB's disbursement was confirmed.",
    )
    tranche_id = fields.Many2one(
        "lged.funder.bdt.tranche", string="BDT Tranche", copy=False, readonly=True,
        help="The tranche created by this WA's fund receipt.",
    )
    consumption_ids = fields.One2many(
        "lged.funder.bdt.consumption", "replenished_by_wa_id",
        string="Consumptions covered by this WA",
        help="For Replenishment WAs: the consumptions summed to compute requested_amount.",
    )
    consumption_count = fields.Integer(compute="_compute_consumption_count")

    @api.depends("consumption_ids")
    def _compute_consumption_count(self):
        for wa in self:
            wa.consumption_count = len(wa.consumption_ids)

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
    # Constraints                                                          #
    # ------------------------------------------------------------------ #

    @api.constrains("date_from", "date_to")
    def _check_date_range(self):
        for wa in self:
            if wa.date_from and wa.date_to and wa.date_from > wa.date_to:
                raise ValidationError(_(
                    "WA %s: Coverage From must be on or before Coverage To."
                ) % wa.name)

    @api.constrains("wa_type")
    def _check_direct_not_supported(self):
        for wa in self:
            if wa.wa_type == "direct":
                raise ValidationError(_(
                    "Direct WAs are reserved for Phase 8 (ADB paying international "
                    "contractors directly) and are not yet supported."
                ))

    # ------------------------------------------------------------------ #
    # Onchange: for replenishment, auto-compute amount                     #
    # ------------------------------------------------------------------ #

    @api.onchange("wa_type", "funder_analytic_account_id",
                  "project_analytic_account_id", "date_from", "date_to")
    def _onchange_replenishment_auto_calc(self):
        """When a Replenishment WA has enough data, refresh the amount + consumption preview."""
        for wa in self:
            if (wa.wa_type == "replenishment"
                    and wa.funder_analytic_account_id
                    and wa.project_analytic_account_id
                    and wa.date_from and wa.date_to):
                wa._compute_replenishment_amount()

    def action_recompute_replenishment(self):
        """Button: manually re-run the auto-calc (in case consumptions changed)."""
        for wa in self:
            if wa.wa_type != "replenishment":
                raise UserError(_("Recompute is only available for Replenishment WAs."))
            if wa.state not in ("draft",):
                raise UserError(_("Only Draft Replenishment WAs can be recomputed."))
            wa._compute_replenishment_amount()

    def _compute_replenishment_amount(self):
        """Sum unclaimed consumptions in [date_from, date_to] and set requested_amount."""
        for wa in self:
            Consumption = self.env["lged.funder.bdt.consumption"]
            rows = Consumption.search([
                ("funder_analytic_account_id", "=", wa.funder_analytic_account_id.id),
                ("project_analytic_account_id", "=", wa.project_analytic_account_id.id),
                ("payment_date", ">=", wa.date_from),
                ("payment_date", "<=", wa.date_to),
                ("replenished_by_wa_id", "=", False),
            ])
            wa.requested_amount = sum(rows.mapped("usd_equivalent"))
            # We do NOT assign consumption_ids yet — that happens on funds_received
            # (see _link_consumptions_to_this_wa). Storing at draft time would
            # falsely mark rows as replenished before the WA is submitted.

    def _link_consumptions_to_this_wa(self):
        """Called from the receipt wizard when a Replenishment reaches funds_received.
        Marks the summed consumptions as replenished by this WA so future
        Replenishment auto-calcs don't double-count them.
        """
        for wa in self:
            if wa.wa_type != "replenishment":
                continue
            Consumption = self.env["lged.funder.bdt.consumption"].sudo()
            rows = Consumption.search([
                ("funder_analytic_account_id", "=", wa.funder_analytic_account_id.id),
                ("project_analytic_account_id", "=", wa.project_analytic_account_id.id),
                ("payment_date", ">=", wa.date_from),
                ("payment_date", "<=", wa.date_to),
                ("replenished_by_wa_id", "=", False),
            ])
            rows.write({"replenished_by_wa_id": wa.id})

    # ------------------------------------------------------------------ #
    # State-transition actions                                             #
    # ------------------------------------------------------------------ #

    def action_submit(self):
        for wa in self:
            if wa.state != "draft":
                raise UserError(_("Only draft Withdrawal Applications can be submitted."))
        self.write({"state": "submitted"})

    def action_approve(self):
        for wa in self:
            if wa.state != "submitted":
                raise UserError(_("Only submitted Withdrawal Applications can be approved."))
        self.write({"state": "approved"})

    def action_reset_to_draft(self):
        self.write({"state": "draft"})

    def action_cancel(self):
        self.write({"state": "cancelled"})

    # ------------------------------------------------------------------ #
    # Phase 2: open receipt wizard                                        #
    # ------------------------------------------------------------------ #

    def action_open_receipt_wizard(self):
        self.ensure_one()
        if self.state != "approved":
            raise UserError(_("Only Approved Withdrawal Applications can confirm a receipt."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Confirm Fund Receipt"),
            "res_model": "lged.wa.receipt.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_withdrawal_application_id": self.id},
        }

    def action_open_bank_receipt_move(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Bank Receipt Entry"),
            "res_model": "account.move",
            "res_id": self.move_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_tranche(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("BDT Tranche"),
            "res_model": "lged.funder.bdt.tranche",
            "res_id": self.tranche_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_consumptions(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Consumptions covered by %s") % self.name,
            "res_model": "lged.funder.bdt.consumption",
            "view_mode": "list,form",
            "domain": [("replenished_by_wa_id", "=", self.id)],
        }
