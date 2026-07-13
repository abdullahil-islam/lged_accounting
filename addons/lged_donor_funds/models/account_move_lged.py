"""Phase 4 — PIU contractor/supplier vendor bill — analytic tagging.

Extends account.move (vendor bills) with LGED funder/project fields.

Standard Odoo accounting flow for PIU contractor payments:

  1. Vendor Bill  — posted via a PURCHASE-type journal (auto-created per
                    company by Odoo).  The LGED Funder + Project fields on
                    the bill tag all invoice lines with the correct analytic
                    distribution at post time.

  2. Payment     — registered via a BANK-type journal (the funder's BDT
                    Project Account, e.g. 'DHK ADB PA (BDT)').  The
                    account.payment.register override in account_payment_lged.py
                    blocks payment if the chosen journal does not match the
                    funder set on the bill.

Why we do NOT auto-set the bill journal to the BDT PA journal:
  Odoo enforces that vendor bills (in_invoice) must use a journal of type
  'purchase'.  The BDT PA journals are type 'bank'.  Trying to set the bill
  journal to a bank journal raises "Cannot create a purchase document in a
  non purchase journal".  The funder-journal enforcement is therefore
  deferred entirely to payment time (account_payment_lged.py).
"""

from odoo import api, fields, models

from ..wizards.setup_helpers import build_analytic_distribution


class AccountMoveLged(models.Model):
    _inherit = "account.move"

    # ------------------------------------------------------------------ #
    # LGED-specific fields (vendor bills in PIU companies)                #
    # ------------------------------------------------------------------ #

    lged_funder_id = fields.Many2one(
        "account.analytic.account",
        string="LGED Funder",
        domain="[('plan_id.name', '=', 'Funder')]",
        tracking=True,
        copy=False,
        help="Donor funder whose BDT Project Account will fund this payment. "
             "Tags all invoice lines with the funder analytic on post. "
             "The matching BDT PA journal must be chosen when registering payment.",
    )
    lged_project_id = fields.Many2one(
        "account.analytic.account",
        string="LGED Project",
        domain="[('plan_id.name', '=', 'Project')]",
        tracking=True,
        copy=False,
        help="Project analytic account for Funder × Project reporting.",
    )
    lged_is_piu = fields.Boolean(
        string="Is PIU Company",
        compute="_compute_lged_is_piu",
        store=False,
        help="True when the bill's company is a PIU (has a parent company).",
    )

    # ------------------------------------------------------------------ #
    # Compute                                                              #
    # ------------------------------------------------------------------ #

    @api.depends("company_id")
    def _compute_lged_is_piu(self):
        for move in self:
            move.lged_is_piu = bool(move.company_id.parent_id)

    # ------------------------------------------------------------------ #
    # Onchange — analytic propagation only (no journal auto-set)          #
    # ------------------------------------------------------------------ #

    @api.onchange("lged_funder_id")
    def _onchange_lged_funder_id(self):
        """Propagate funder analytic to existing lines when funder is chosen.

        Deliberately does NOT auto-set the bill journal — vendor bills must
        stay on a purchase-type journal (Odoo's standard requirement).
        Payment journal enforcement happens in account.payment.register.
        """
        self._lged_propagate_analytic_to_lines()

    @api.onchange("lged_project_id")
    def _onchange_lged_project_id(self):
        """Re-propagate analytic when the project changes."""
        self._lged_propagate_analytic_to_lines()

    # ------------------------------------------------------------------ #
    # Analytic propagation helper                                          #
    # ------------------------------------------------------------------ #

    def _lged_propagate_analytic_to_lines(self):
        """Push funder + project analytic distribution onto all invoice lines."""
        if not self.lged_funder_id:
            return
        dist = build_analytic_distribution(self.lged_funder_id, self.lged_project_id)
        for line in self.invoice_line_ids:
            line.analytic_distribution = dist

    # ------------------------------------------------------------------ #
    # Override action_post — propagate analytics before posting           #
    # ------------------------------------------------------------------ #

    def action_post(self):
        """Propagate Funder + Project analytic to product lines; tag tax lines with GOB."""
        gob_analytic = None
        for move in self:
            if (
                move.move_type in ("in_invoice", "in_receipt")
                and move.lged_funder_id
                and move.company_id.parent_id
            ):
                # 1. Funder + Project → all product/expense lines.
                move._lged_propagate_analytic_to_lines()
                # 2. GOB analytic → tax lines (VAT Input Tax, AIT Payable).
                if gob_analytic is None:
                    gob_analytic = self.env["account.analytic.account"].search(
                        [("name", "=", "GOB"), ("plan_id.name", "=", "Funder")],
                        limit=1,
                    )
                if gob_analytic:
                    gob_dist = {str(gob_analytic.id): 100.0}
                    tax_lines = move.line_ids.filtered(
                        lambda l: l.display_type == "tax"
                        and not l.analytic_distribution
                    )
                    tax_lines.write({"analytic_distribution": gob_dist})
        return super().action_post()


class AccountMoveLineLged(models.Model):
    """Auto-populate analytic on new vendor bill lines in PIU companies.

    When the user selects the LGED Funder on a vendor bill and then adds
    invoice lines, the funder + project analytic is automatically applied
    to each new product line via the create() override.

    This covers the gap left by _onchange_lged_funder_id (which only
    propagates to lines that already exist at the moment the funder is
    selected).  The action_post() override in AccountMoveLged remains as a
    final guarantee that all lines carry the correct analytic before posting.
    """

    _inherit = "account.move.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            move = line.move_id
            # Only act on PIU vendor bill product lines that have no analytic yet.
            if (
                move.lged_funder_id
                and move.move_type in ("in_invoice", "in_receipt")
                and move.company_id.parent_id
                and line.display_type == "product"
                and not line.analytic_distribution
            ):
                line.analytic_distribution = build_analytic_distribution(
                    move.lged_funder_id,
                    move.lged_project_id,
                )
        return lines
