"""Phase 4.6 — Proportional per-funder payment guard.

When registering payment for one or more PIU vendor bills that carry a
lged_contract_id, the guard enforces:

  1. All bills in the batch share the same contract (else UserError).
  2. The chosen journal maps to a funder (via substring match against
     ADB / IFAD / GON in the journal name).
  3. That funder has non-zero contribution % in the contract.
  4. The payment amount equals the sum, across bills, of that funder's
     split AP amount — i.e. sum(bill_net * funder_pct).

Odoo 19 note: account.payment.register uses 'line_ids' (Many2many of
account.move.line) as the reconcilable-lines context. The parent bill(s)
are reached via line_ids.move_id.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_is_zero

from ..wizards.setup_helpers import FUNDER_CODES


class AccountPaymentRegisterLged(models.TransientModel):
    _inherit = "account.payment.register"

    # ------------------------------------------------------------------ #
    # Computed context pulled from the bills                              #
    # ------------------------------------------------------------------ #

    lged_contract_id = fields.Many2one(
        "lged.contract",
        string="LGED Contract (from bill)",
        compute="_compute_lged_contract_id", store=False,
        help="The single contract shared by all bills being paid. "
             "If bills disagree, this is False and payment is blocked.",
    )
    lged_funder_code = fields.Char(
        compute="_compute_lged_funder_code", store=False,
        help="Funder code (ADB / IFAD / GON) detected from the chosen journal's name.",
    )
    lged_expected_amount = fields.Monetary(
        string="Expected Amount",
        compute="_compute_lged_expected_amount", store=False,
        currency_field="currency_id",
        help="What this journal is supposed to pay = sum(bill_net * funder_pct).",
    )

    # ------------------------------------------------------------------ #
    # Computes                                                             #
    # ------------------------------------------------------------------ #

    @api.depends("line_ids")
    def _compute_lged_contract_id(self):
        for wiz in self:
            moves = wiz.line_ids.mapped("move_id")
            contracts = moves.mapped("lged_contract_id").filtered(bool)
            wiz.lged_contract_id = contracts if len(contracts) == 1 else False

    @api.depends("journal_id")
    def _compute_lged_funder_code(self):
        for wiz in self:
            name = wiz.journal_id.name or ""
            match = [code for code in FUNDER_CODES if code in name]
            wiz.lged_funder_code = match[0] if len(match) == 1 else ""

    @api.depends("line_ids", "lged_contract_id", "lged_funder_code")
    def _compute_lged_expected_amount(self):
        for wiz in self:
            wiz.lged_expected_amount = wiz._lged_compute_expected_amount()

    def _lged_compute_expected_amount(self):
        """Sum, across the bills being paid, of the AP line whose analytic
        distribution matches the detected funder. This is the amount only
        that funder's journal is allowed to pay."""
        self.ensure_one()
        if not (self.lged_contract_id and self.lged_funder_code):
            return 0.0
        funder = self.env["account.analytic.account"].search(
            [("name", "=", self.lged_funder_code), ("plan_id.name", "=", "Funder")],
            limit=1,
        )
        if not funder:
            return 0.0
        funder_key = str(funder.id)
        expected = 0.0
        for line in self.line_ids:
            dist = line.analytic_distribution or {}
            if funder_key in dist:
                # AP lines are credit-side; balance is negative. Return positive amount.
                expected += abs(line.amount_residual or line.balance)
        return expected

    # ------------------------------------------------------------------ #
    # Guard override                                                       #
    # ------------------------------------------------------------------ #

    def _create_payments(self):
        for wiz in self:
            # Detect: are there any contract-governed bills in this batch?
            moves = wiz.line_ids.mapped("move_id")
            contracts = moves.mapped("lged_contract_id").filtered(bool)
            if not contracts:
                continue  # No LGED contract in play — standard Odoo flow.
            if len(contracts) > 1:
                raise UserError(_(
                    "Cannot register payment for bills that reference multiple contracts. "
                    "Bills selected reference: %s"
                ) % ", ".join(contracts.mapped("name")))

            contract = contracts
            if not wiz.lged_funder_code:
                raise UserError(_(
                    "Journal '%s' does not match any funder (ADB / IFAD / GON). "
                    "Please choose a funder-tagged bank journal."
                ) % (wiz.journal_id.name or ""))

            pct = contract.funder_pct(wiz.lged_funder_code)
            if float_is_zero(pct, precision_digits=2):
                raise UserError(_(
                    "Journal '%(journal)s' is for %(funder)s, which contributes 0%% "
                    "to contract %(contract)s. Choose a different journal."
                ) % {
                    "journal": wiz.journal_id.name,
                    "funder": wiz.lged_funder_code,
                    "contract": contract.name,
                })

            expected = wiz.lged_expected_amount
            rounding = wiz.currency_id.rounding if wiz.currency_id else 0.01
            if float_compare(wiz.amount, expected, precision_rounding=rounding) != 0:
                raise UserError(_(
                    "Journal '%(journal)s' may pay only %(funder)s's share of contract "
                    "%(contract)s: expected %(exp).2f, got %(got).2f."
                ) % {
                    "journal": wiz.journal_id.name,
                    "funder": wiz.lged_funder_code,
                    "contract": contract.name,
                    "exp": expected,
                    "got": wiz.amount,
                })
        return super()._create_payments()
