"""Phase 4 — Payment journal guard for PIU funder-restricted disbursements.

Extends account.payment.register so that when a PIU user registers payment
against a vendor bill that has lged_funder_id set, the payment is blocked
if the chosen payment journal does not match the funder.

Odoo 19 note: account.payment.register uses 'line_ids' (Many2many of
account.move.line) instead of the old 'move_ids'. The related account.move
records are accessed via line_ids.move_id.

The check lives in _create_payments() — the last point before account.payment
records are created — so it covers both UI and programmatic payment registration.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError


class AccountPaymentRegisterLged(models.TransientModel):
    _inherit = "account.payment.register"

    # ------------------------------------------------------------------ #
    # Computed funder context pulled from the bills being paid             #
    # ------------------------------------------------------------------ #

    lged_funder_id = fields.Many2one(
        "account.analytic.account",
        string="LGED Funder (from bill)",
        compute="_compute_lged_funder_id",
        store=False,
        help="Auto-detected from the vendor bill(s) being paid. "
             "When set, only the matching funder PA journal is valid.",
    )
    lged_funder_code = fields.Char(
        compute="_compute_lged_funder_id",
        store=False,
    )

    @api.depends("line_ids")
    def _compute_lged_funder_id(self):
        """Detect the LGED funder from the move lines being paid.

        In Odoo 19, account.payment.register holds account.move.line records
        in 'line_ids'. The parent account.move (the bill) is reached via
        line_ids.move_id, from which we read lged_funder_id.
        """
        for wiz in self:
            # Collect the distinct moves (bills) being paid.
            moves = wiz.line_ids.mapped("move_id")
            funders = moves.mapped("lged_funder_id").filtered(bool)
            if len(funders) == 1:
                wiz.lged_funder_id = funders
                wiz.lged_funder_code = funders.name
            else:
                wiz.lged_funder_id = False
                wiz.lged_funder_code = ""

    # ------------------------------------------------------------------ #
    # Override _create_payments to enforce funder-journal match           #
    # ------------------------------------------------------------------ #

    def _create_payments(self):
        """Block payment creation if the journal does not match the bill funder."""
        for wiz in self:
            if not wiz.lged_funder_id:
                # No LGED funder on these bills — standard Odoo flow.
                continue
            funder_code = wiz.lged_funder_code
            journal_name = wiz.journal_id.name or ""
            if funder_code not in journal_name:
                raise UserError(
                    wiz.env._(
                        "Payment journal mismatch:\n"
                        "  Bill funder   : %s\n"
                        "  Journal chosen: %s\n\n"
                        "Only a '%s PA (BDT)' journal may be used to pay this bill. "
                        "Please change the journal before registering payment.",
                        funder_code, journal_name, funder_code,
                    )
                )
        return super()._create_payments()
