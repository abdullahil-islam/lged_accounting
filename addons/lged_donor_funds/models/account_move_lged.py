"""Phase 4.6 — Contract-based PIU vendor bill + per-funder AP split.

Extends account.move for PIU vendor bills (in_invoice / in_receipt) with a
required contract link (lged.contract). On post the system:

  1. Tags expense/product lines with a **multi-funder** analytic distribution
     built from the contract's funder_contribution_ids
     (e.g. {ADB: 40, IFAD: 25, GON: 35, Project: 100}).
  2. Tags tax lines (VAT, AIT) with the GOB analytic account (100%) —
     government tax obligations are separate from donor project spend.
  3. **Splits the vendor payable line into N lines**, one per non-zero
     funder in the contract, each carrying 100% of that funder's analytic
     and 100% Project. Zero-percentage funders produce no AP line.
     Amount per line = bill_net * funder_pct.

     "bill_net" here is the actual amount the vendor will be paid, i.e.
     what Odoo computed as the payable balance (base + VAT + AIT, where
     AIT is negative). Splitting proportionally on that balance keeps the
     total unchanged.

  4. Logs a non-blocking warning on chatter if the bill's invoice_date is
     outside the contract's validity window (BR-12).

The previous single-funder lged_funder_id field is REMOVED (Phases 0-4
are on internal testing; no production data — clean break).
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero


class AccountMoveLged(models.Model):
    _inherit = "account.move"

    # ------------------------------------------------------------------ #
    # LGED-specific fields                                                #
    # ------------------------------------------------------------------ #

    lged_contract_id = fields.Many2one(
        "lged.contract",
        string="LGED Contract",
        tracking=True,
        copy=False,
        domain="[('company_id', '=', company_id), ('partner_id', '=', partner_id), ('state', '=', 'active')]",
        help="Active contract governing this bill's funder split. Required for PIU vendor bills.",
    )
    lged_project_id = fields.Many2one(
        "account.analytic.account",
        string="LGED Project",
        domain="[('plan_id.name', '=', 'Project')]",
        tracking=True,
        copy=False,
        help="Project analytic account. Defaulted from the contract if it pins one; "
             "else entered per-bill.",
    )
    lged_is_piu = fields.Boolean(
        string="Is PIU Company",
        compute="_compute_lged_is_piu", store=False,
        help="True when the bill's company is a PIU (has a parent company).",
    )
    lged_project_locked = fields.Boolean(
        compute="_compute_lged_project_locked", store=False,
        help="True when the contract pins a project (form makes lged_project_id readonly).",
    )

    # ------------------------------------------------------------------ #
    # Computes                                                             #
    # ------------------------------------------------------------------ #

    @api.depends("company_id")
    def _compute_lged_is_piu(self):
        for move in self:
            move.lged_is_piu = bool(move.company_id.parent_id)

    @api.depends("lged_contract_id.project_analytic_account_id")
    def _compute_lged_project_locked(self):
        for move in self:
            move.lged_project_locked = bool(
                move.lged_contract_id
                and move.lged_contract_id.project_analytic_account_id
            )

    # ------------------------------------------------------------------ #
    # Onchange                                                             #
    # ------------------------------------------------------------------ #

    @api.onchange("lged_contract_id")
    def _onchange_lged_contract_id(self):
        for move in self:
            contract = move.lged_contract_id
            if not contract:
                continue
            if move.partner_id and contract.partner_id != move.partner_id:
                # Reset — partner mismatch shouldn't happen given domain, defensive.
                move.lged_contract_id = False
                return {"warning": {
                    "title": _("Contract partner mismatch"),
                    "message": _("Contract %s is for %s, not %s.") % (
                        contract.name, contract.partner_id.display_name,
                        move.partner_id.display_name),
                }}
            if contract.project_analytic_account_id:
                move.lged_project_id = contract.project_analytic_account_id
            move._lged_propagate_analytic_to_lines()

    @api.onchange("lged_project_id")
    def _onchange_lged_project_id(self):
        for move in self:
            move._lged_propagate_analytic_to_lines()

    @api.onchange("invoice_date")
    def _onchange_invoice_date_vs_contract(self):
        for move in self:
            contract = move.lged_contract_id
            if not (contract and move.invoice_date):
                continue
            if move.invoice_date < contract.date_from or move.invoice_date > contract.date_to:
                return {"warning": {
                    "title": _("Invoice date outside contract validity"),
                    "message": _(
                        "Invoice date %(inv)s is outside contract %(name)s validity "
                        "(%(from)s to %(to)s). This is allowed but flagged for review."
                    ) % {
                        "inv": move.invoice_date, "name": contract.name,
                        "from": contract.date_from, "to": contract.date_to,
                    },
                }}

    # ------------------------------------------------------------------ #
    # Analytic propagation                                                #
    # ------------------------------------------------------------------ #

    def _lged_build_contract_distribution(self):
        """Build the multi-funder + project analytic distribution from the contract."""
        self.ensure_one()
        if not (self.lged_contract_id and self.lged_project_id):
            return {}
        dist = {str(self.lged_project_id.id): 100.0}
        for line in self.lged_contract_id.funder_contribution_ids:
            if float_is_zero(line.percentage, precision_digits=2):
                continue
            dist[str(line.funder_analytic_account_id.id)] = line.percentage
        return dist

    def _lged_propagate_analytic_to_lines(self):
        """Push the contract-based multi-funder distribution onto product lines."""
        self.ensure_one()
        dist = self._lged_build_contract_distribution()
        if not dist:
            return
        for line in self.invoice_line_ids:
            if line.display_type in (False, "product"):
                line.analytic_distribution = dist

    # ------------------------------------------------------------------ #
    # Constraints                                                          #
    # ------------------------------------------------------------------ #

    @api.constrains("lged_contract_id", "move_type", "state", "company_id")
    def _check_piu_bill_requires_contract(self):
        for move in self:
            # Only enforce for posted PIU vendor bills.
            if move.state != "posted":
                continue
            if move.move_type not in ("in_invoice", "in_receipt"):
                continue
            if not move.company_id.parent_id:
                # PMU bills (non-PIU) — contract not required.
                continue
            if not move.lged_contract_id:
                raise ValidationError(_(
                    "PIU vendor bill %s cannot be posted without an active LGED Contract."
                ) % move.display_name)
            if not move.lged_project_id:
                raise ValidationError(_(
                    "PIU vendor bill %s cannot be posted without an LGED Project."
                ) % move.display_name)

    # ------------------------------------------------------------------ #
    # Override action_post — rewrite analytics + split AP                 #
    # ------------------------------------------------------------------ #

    def action_post(self):
        """Before posting a PIU vendor bill with a contract, rewrite analytics
        and split the AP line by funder. Then delegate to super()."""
        for move in self:
            if not (
                move.state == "draft"
                and move.move_type in ("in_invoice", "in_receipt")
                and move.company_id.parent_id
                and move.lged_contract_id
            ):
                continue
            if not move.lged_project_id:
                raise UserError(_(
                    "PIU vendor bill %s requires an LGED Project before posting."
                ) % move.display_name)

            # 1. Propagate multi-funder distribution to expense lines.
            move._lged_propagate_analytic_to_lines()

            # 2. Tag tax lines with GOB (100%).
            gob_analytic = self.env["account.analytic.account"].search(
                [("name", "=", "GOB"), ("plan_id.name", "=", "Funder")], limit=1,
            )
            if gob_analytic:
                gob_dist = {str(gob_analytic.id): 100.0}
                tax_lines = move.line_ids.filtered(
                    lambda l: l.display_type == "tax" and not l.analytic_distribution
                )
                if tax_lines:
                    tax_lines.write({"analytic_distribution": gob_dist})

            # 3. Split the single AP line into per-funder lines.
            move._lged_split_payable_lines()

            # 4. Warn if invoice_date is outside contract validity.
            move._lged_warn_if_out_of_validity()

        return super().action_post()

    # ------------------------------------------------------------------ #
    # AP split                                                             #
    # ------------------------------------------------------------------ #

    def _lged_split_payable_lines(self):
        """Replace the single vendor-payable line with N lines, one per non-zero funder.
        Runs pre-post while the move is still in draft (Odoo forbids editing lines
        after posting)."""
        self.ensure_one()
        ap_lines = self.line_ids.filtered(
            lambda l: l.account_id.account_type == "liability_payable"
        )
        if not ap_lines:
            return  # nothing to split
        if len(ap_lines) != 1:
            # Already split somehow (shouldn't happen on a fresh draft).
            return

        original = ap_lines[0]
        total_balance = original.balance  # negative for a vendor bill (credit)
        total_amount_currency = original.amount_currency
        currency = original.currency_id or self.currency_id
        rounding = currency.rounding if currency else 0.01

        contribs = self.lged_contract_id.funder_contribution_ids.filtered(
            lambda c: not float_is_zero(c.percentage, precision_digits=2)
        )
        if not contribs:
            raise UserError(_("Contract %s has no non-zero funder contributions.") % self.lged_contract_id.name)

        # Build new-line vals, letting the LAST line absorb rounding residue.
        new_vals = []
        allocated_balance = 0.0
        allocated_currency = 0.0
        contribs_list = list(contribs)
        for idx, c in enumerate(contribs_list):
            pct = c.percentage / 100.0
            is_last = idx == len(contribs_list) - 1
            if is_last:
                share_balance = total_balance - allocated_balance
                share_currency = total_amount_currency - allocated_currency
            else:
                share_balance = currency.round(total_balance * pct) if currency else total_balance * pct
                share_currency = currency.round(total_amount_currency * pct) if currency else total_amount_currency * pct
                allocated_balance += share_balance
                allocated_currency += share_currency
            new_vals.append({
                "move_id": self.id,
                "account_id": original.account_id.id,
                "partner_id": original.partner_id.id,
                "name": f"{original.name or ''} [{c.funder_analytic_account_id.name} {c.percentage:.2f}%]",
                "balance": share_balance,
                "amount_currency": share_currency,
                "currency_id": currency.id if currency else False,
                "date_maturity": original.date_maturity,
                "analytic_distribution": {
                    str(c.funder_analytic_account_id.id): 100.0,
                    str(self.lged_project_id.id): 100.0,
                },
                "display_type": original.display_type or False,
            })

        # Remove the original before creating replacements to avoid transient
        # imbalance detection by Odoo's create hooks.
        original_id = original.id
        AccountMoveLine = self.env["account.move.line"].with_context(
            check_move_validity=False
        )
        # Delete original first
        AccountMoveLine.browse(original_id).unlink()
        # Create replacements
        for vals in new_vals:
            AccountMoveLine.create(vals)

    def _lged_warn_if_out_of_validity(self):
        self.ensure_one()
        contract = self.lged_contract_id
        inv_date = self.invoice_date or self.date
        if not (contract and inv_date):
            return
        if inv_date < contract.date_from or inv_date > contract.date_to:
            self.message_post(body=_(
                "<strong>Warning:</strong> invoice date %(inv)s is outside contract "
                "%(name)s validity (%(from)s to %(to)s)."
            ) % {
                "inv": inv_date, "name": contract.name,
                "from": contract.date_from, "to": contract.date_to,
            })


class AccountMoveLineLged(models.Model):
    """Auto-populate analytic on new PIU vendor bill product lines from the contract."""

    _inherit = "account.move.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            move = line.move_id
            if (
                move.lged_contract_id
                and move.lged_project_id
                and move.move_type in ("in_invoice", "in_receipt")
                and move.company_id.parent_id
                and line.display_type in (False, "product")
                and not line.analytic_distribution
            ):
                line.analytic_distribution = move._lged_build_contract_distribution()
        return lines
