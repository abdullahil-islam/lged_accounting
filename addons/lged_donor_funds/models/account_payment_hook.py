"""Phase 4.5 — Payment post hook for FIFO tranche consumption.

Extends account.payment so that when a payment is posted (and therefore
reconciled with a PIU vendor bill's split AP line), the FIFO engine is
called to consume the corresponding BDT amount from the tranche stack
for that (funder, project, PMU) tuple.

Reversal handling: overriding action_draft (unreconcile) restores the
tranche remaining_bdt via _reverse_consumptions_for_payment.

Funder is extracted from the reconciled AP line's analytic_distribution
(one of ADB / IFAD / GON keys, since bill posts split the AP by funder).
Project is likewise extracted from the same distribution.
PMU is derived as line.company_id.parent_id (payment happens in PIU).
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..wizards.setup_helpers import FUNDER_CODES


class AccountPaymentLgedHook(models.Model):
    _inherit = "account.payment"

    def action_post(self):
        res = super().action_post()
        for pay in self:
            try:
                pay._lged_trigger_fifo_consumption()
            except UserError:
                raise
            except Exception:
                # Never mask super() success on FIFO trigger failures — but log.
                pay.message_post(body=_(
                    "FIFO consumption trigger raised an unexpected error. "
                    "Please check the BDT tranche ledger."
                ))
        return res

    def action_draft(self):
        """Undo FIFO consumptions before returning the payment to draft."""
        for pay in self:
            self.env["lged.funder.bdt.tranche"].sudo()._reverse_consumptions_for_payment(pay)
        return super().action_draft()

    # ------------------------------------------------------------------ #
    # Internal                                                             #
    # ------------------------------------------------------------------ #

    def _lged_trigger_fifo_consumption(self):
        """For each reconciled AP line whose bill has a contract, consume tranches."""
        self.ensure_one()
        # Reconciled AP lines paid by this payment: walk the payment's move_line_ids,
        # filter to those that are payable-type and reconciled.
        ap_lines = self.move_id.line_ids.filtered(
            lambda l: l.account_id.account_type == "liability_payable"
        )
        # We want the bill-side AP lines this payment cleared, not the payment's
        # own counterpart AP line. The bill AP line is the "matched" side of
        # partial reconciliations linked to this payment.
        bill_ap_lines = self._lged_get_reconciled_bill_ap_lines()

        Tranche = self.env["lged.funder.bdt.tranche"].sudo()

        for line in bill_ap_lines:
            move = line.move_id
            if not move.lged_contract_id:
                continue  # not a contract-governed bill
            # Only PIU vendor bills consume tranches.
            if not (move.move_type in ("in_invoice", "in_receipt")
                    and move.company_id.parent_id):
                continue

            funder = self._lged_extract_funder(line.analytic_distribution)
            project = self._lged_extract_project(line.analytic_distribution)
            if not funder or not project:
                # Line missing the expected analytic tags — skip and warn.
                move.message_post(body=_(
                    "FIFO skipped: AP line missing funder or project analytic tag."
                ))
                continue

            pmu_company = move.company_id.parent_id
            # amount consumed = the reconciled portion. For a fully-paid
            # single-payment bill, |line.balance| works. If partial reconciliation
            # is in play, use the sum of the partials tied to this payment.
            bdt_consumed = self._lged_amount_reconciled_from_payment(line)
            if bdt_consumed <= 0:
                continue

            Tranche._consume_fifo(
                funder=funder,
                project=project,
                pmu_company=pmu_company,
                bdt_amount=bdt_consumed,
                payment=self,
                move_line=line,
            )

    def _lged_get_reconciled_bill_ap_lines(self):
        """Return the AP move_lines from the *bill* side that this payment reconciled."""
        self.ensure_one()
        payment_lines = self.move_id.line_ids.filtered(
            lambda l: l.account_id.account_type == "liability_payable"
        )
        bill_lines = self.env["account.move.line"]
        for pline in payment_lines:
            # Partial reconciliations link a debit line to a credit line.
            # From the payment's AP line (opposite side of bill's AP), walk both
            # matched_debit_ids and matched_credit_ids to find bill AP lines.
            partials = pline.matched_debit_ids | pline.matched_credit_ids
            for partial in partials:
                candidate = partial.debit_move_id if partial.debit_move_id != pline else partial.credit_move_id
                if candidate and candidate.move_id.move_type in ("in_invoice", "in_receipt"):
                    bill_lines |= candidate
        return bill_lines

    def _lged_amount_reconciled_from_payment(self, bill_line):
        """Sum of partial reconciliation amounts on ``bill_line`` that originated from this payment."""
        self.ensure_one()
        payment_lines = self.move_id.line_ids.filtered(
            lambda l: l.account_id.account_type == "liability_payable"
        )
        total = 0.0
        for pline in payment_lines:
            partials = pline.matched_debit_ids | pline.matched_credit_ids
            for partial in partials:
                other = partial.debit_move_id if partial.debit_move_id != pline else partial.credit_move_id
                if other == bill_line:
                    # partial.amount is in company currency (positive).
                    total += partial.amount
        return total

    def _lged_extract_funder(self, distribution):
        if not distribution:
            return self.env["account.analytic.account"]
        Analytic = self.env["account.analytic.account"]
        for key in distribution:
            acc = Analytic.browse(int(key))
            if acc.exists() and acc.plan_id.name == "Funder" and acc.name in FUNDER_CODES:
                return acc
        return Analytic

    def _lged_extract_project(self, distribution):
        if not distribution:
            return self.env["account.analytic.account"]
        Analytic = self.env["account.analytic.account"]
        for key in distribution:
            acc = Analytic.browse(int(key))
            if acc.exists() and acc.plan_id.name == "Project":
                return acc
        return Analytic
