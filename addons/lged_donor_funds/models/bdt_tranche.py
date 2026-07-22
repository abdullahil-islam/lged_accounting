"""Phase 4.5 — FIFO BDT tranche ledger.

Two models make replenishment WAs auditable and honest about historical rates:

- ``lged.funder.bdt.tranche`` — one record per USD receipt (Advance or
  Replenishment). Stores the immutable USD amount, USD->BDT rate at receipt,
  resulting BDT amount, and a ``remaining_bdt`` counter decremented as
  consumptions eat into it. Ordered by ``receipt_date`` for FIFO.

- ``lged.funder.bdt.consumption`` — one record per (paid AP line, tranche)
  pair. Created by the payment post hook when a PIU vendor payment is
  reconciled. ``bdt_consumed`` is the BDT taken from that specific tranche;
  ``usd_equivalent`` is the historical-rate USD value = bdt_consumed / rate.

FIFO scope is ``(funder, project, pmu_company)`` — funders never share a
stack; projects never share a stack; and although tranches live at PMU,
consumption originates in PIU vendor payments so we resolve the PMU as
``piu.parent_id``.

Both models are system-managed: created via ``sudo()`` from the receipt
wizard and payment hook; even managers only get read access from the UI
(the ACLs enforce this).
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero


class FunderBdtTranche(models.Model):
    _name = "lged.funder.bdt.tranche"
    _description = "LGED BDT Tranche (FIFO ledger, per funder+project at PMU)"
    _order = "receipt_date asc, id asc"

    name = fields.Char(
        required=True, copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("lged.funder.bdt.tranche"),
    )
    funder_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Funder", required=True, index=True,
        domain="[('plan_id.name', '=', 'Funder'), ('name', 'in', ['ADB', 'IFAD', 'GON'])]",
    )
    project_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Project", required=True, index=True,
        domain="[('plan_id.name', '=', 'Project')]",
    )
    pmu_company_id = fields.Many2one(
        "res.company", string="PMU Company", required=True, index=True,
        help="The PMU company where this BDT tranche is held. Must have parent_id=False.",
    )
    receipt_date = fields.Date(
        required=True, index=True,
        help="Date USD was received from ADB — the FIFO ordering key.",
    )
    usd_amount = fields.Monetary(
        required=True, currency_field="usd_currency_id",
        help="USD received on this tranche. Immutable after creation.",
    )
    usd_bdt_rate = fields.Float(
        string="USD -> BDT Rate",
        required=True, digits=(12, 6),
        help="Historical conversion rate captured at receipt time. Immutable. "
             "Used forever after for FIFO valuation of BDT sourced from this tranche.",
    )
    bdt_amount = fields.Monetary(
        compute="_compute_bdt_amount", store=True,
        currency_field="bdt_currency_id",
    )
    remaining_bdt = fields.Monetary(
        currency_field="bdt_currency_id",
        help="BDT still available. Decremented by consumptions; restored on reversal.",
    )
    consumption_ids = fields.One2many(
        "lged.funder.bdt.consumption", "tranche_id", string="Consumptions",
    )
    source_wa_id = fields.Many2one(
        "lged.withdrawal.application", string="Source WA",
        required=True, ondelete="restrict",
    )
    state = fields.Selection(
        [("open", "Open"), ("depleted", "Depleted")],
        compute="_compute_state", store=True,
    )
    usd_currency_id = fields.Many2one(
        "res.currency", compute="_compute_currencies", store=False,
    )
    bdt_currency_id = fields.Many2one(
        "res.currency", compute="_compute_currencies", store=False,
    )

    # ------------------------------------------------------------------ #
    # Computes                                                             #
    # ------------------------------------------------------------------ #

    @api.depends("usd_amount", "usd_bdt_rate")
    def _compute_bdt_amount(self):
        for t in self:
            t.bdt_amount = t.usd_amount * t.usd_bdt_rate

    @api.depends("remaining_bdt", "bdt_amount")
    def _compute_state(self):
        for t in self:
            t.state = "depleted" if float_is_zero(
                t.remaining_bdt, precision_rounding=(t.bdt_currency_id.rounding or 0.01)
            ) else "open"

    def _compute_currencies(self):
        usd = self.env.ref("base.USD", raise_if_not_found=False)
        bdt = self.env.ref("base.BDT", raise_if_not_found=False)
        for t in self:
            t.usd_currency_id = usd
            t.bdt_currency_id = bdt

    # ------------------------------------------------------------------ #
    # Constraints — immutability of rate/amount after creation             #
    # ------------------------------------------------------------------ #

    def write(self, vals):
        # remaining_bdt is mutable (consumption/reversal). rate/usd_amount are not.
        immutable = {"usd_amount", "usd_bdt_rate", "receipt_date",
                     "funder_analytic_account_id", "project_analytic_account_id",
                     "pmu_company_id", "source_wa_id"}
        touched = immutable.intersection(vals)
        if touched and any(t.consumption_ids for t in self):
            raise UserError(_(
                "Cannot modify tranche fields %s once consumptions exist. "
                "Cancel dependent payments/WAs first or create a corrective entry."
            ) % ", ".join(sorted(touched)))
        return super().write(vals)

    # ------------------------------------------------------------------ #
    # FIFO consumption engine                                              #
    # ------------------------------------------------------------------ #

    @api.model
    def _consume_fifo(self, *, funder, project, pmu_company, bdt_amount,
                     payment, move_line):
        """Consume ``bdt_amount`` BDT FIFO from open tranches for
        (funder, project, pmu_company). Creates Consumption rows and
        decrements ``remaining_bdt``.

        Raises UserError if the stack is short — surfaces the data-integrity
        issue at the point of payment posting.
        """
        Consumption = self.env["lged.funder.bdt.consumption"].sudo()
        bdt = self.env.ref("base.BDT", raise_if_not_found=False)
        rounding = bdt.rounding if bdt else 0.01

        remaining = bdt_amount
        tranches = self.sudo().search([
            ("funder_analytic_account_id", "=", funder.id),
            ("project_analytic_account_id", "=", project.id),
            ("pmu_company_id", "=", pmu_company.id),
            ("state", "=", "open"),
        ], order="receipt_date asc, id asc")

        for tranche in tranches:
            if float_compare(remaining, 0.0, precision_rounding=rounding) <= 0:
                break
            available = tranche.remaining_bdt
            if float_compare(available, 0.0, precision_rounding=rounding) <= 0:
                continue
            take = min(available, remaining)
            Consumption.create({
                "tranche_id": tranche.id,
                "payment_id": payment.id,
                "move_line_id": move_line.id,
                "funder_analytic_account_id": funder.id,
                "project_analytic_account_id": project.id,
                "payment_date": payment.date,
                "bdt_consumed": take,
            })
            tranche.remaining_bdt = available - take
            remaining -= take

        if float_compare(remaining, 0.0, precision_rounding=rounding) > 0:
            raise UserError(_(
                "Insufficient BDT tranches for funder '%(funder)s' / project '%(project)s' "
                "at PMU '%(pmu)s': short by %(short)s BDT. "
                "Ensure the corresponding fund receipt (Advance or Replenishment WA) "
                "has been posted before this payment."
            ) % {
                "funder": funder.name, "project": project.name,
                "pmu": pmu_company.name, "short": remaining,
            })

    @api.model
    def _reverse_consumptions_for_payment(self, payment):
        """Undo all consumptions tied to a payment being reversed/unreconciled."""
        Consumption = self.env["lged.funder.bdt.consumption"].sudo()
        rows = Consumption.search([("payment_id", "=", payment.id)])
        for row in rows:
            if row.replenished_by_wa_id:
                # This consumption was already reimbursed by a Replenishment.
                # Reversing it would corrupt Replenishment history.
                raise UserError(_(
                    "Consumption %(cons)s for payment %(pay)s was included in Replenishment "
                    "WA %(wa)s. Reversing it would falsify a submitted WA. "
                    "Cancel the WA first or post a corrective entry instead."
                ) % {
                    "cons": row.id, "pay": payment.name,
                    "wa": row.replenished_by_wa_id.name,
                })
            row.tranche_id.remaining_bdt = row.tranche_id.remaining_bdt + row.bdt_consumed
        rows.unlink()


class FunderBdtConsumption(models.Model):
    _name = "lged.funder.bdt.consumption"
    _description = "LGED BDT Tranche Consumption (payment -> tranche link)"
    _order = "payment_date desc, id desc"

    tranche_id = fields.Many2one(
        "lged.funder.bdt.tranche", required=True, ondelete="restrict", index=True,
    )
    payment_id = fields.Many2one(
        "account.payment", required=True, ondelete="restrict", index=True,
    )
    move_line_id = fields.Many2one(
        "account.move.line", required=True, index=True,
        help="The AP line reconciled by the payment.",
    )
    funder_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Funder", required=True, index=True,
    )
    project_analytic_account_id = fields.Many2one(
        "account.analytic.account", string="Project", required=True, index=True,
    )
    payment_date = fields.Date(required=True, index=True)
    bdt_consumed = fields.Monetary(
        required=True, currency_field="bdt_currency_id",
    )
    usd_equivalent = fields.Monetary(
        compute="_compute_usd_equivalent", store=True,
        currency_field="usd_currency_id",
        help="BDT consumed valued at the tranche's historical rate.",
    )
    replenished_by_wa_id = fields.Many2one(
        "lged.withdrawal.application", string="Replenished by",
        index=True, ondelete="restrict",
        help="Set when this consumption has been included in a submitted "
             "Replenishment WA. Prevents double-counting.",
    )
    usd_currency_id = fields.Many2one(
        "res.currency", compute="_compute_currencies", store=False,
    )
    bdt_currency_id = fields.Many2one(
        "res.currency", compute="_compute_currencies", store=False,
    )

    @api.depends("bdt_consumed", "tranche_id.usd_bdt_rate")
    def _compute_usd_equivalent(self):
        for c in self:
            rate = c.tranche_id.usd_bdt_rate or 0.0
            c.usd_equivalent = (c.bdt_consumed / rate) if rate else 0.0

    def _compute_currencies(self):
        usd = self.env.ref("base.USD", raise_if_not_found=False)
        bdt = self.env.ref("base.BDT", raise_if_not_found=False)
        for c in self:
            c.usd_currency_id = usd
            c.bdt_currency_id = bdt
