"""Phase 0 (skeleton) + Phase 3 (dual-entry fund release) implementation.

State machine:  draft → confirmed (↔ cancelled)

Phase 3 adds:
  - pmu_move_id / piu_move_id: the two posted journal entries.
  - action_confirm(): atomically posts BOTH sides, tagged Funder + Project.
  - action_cancel(): reverses confirmed moves before flipping state.

PMU entry (source_company_id):
    Dr.  Due from PIU – {funder}        (109301/302/303)  [asset_current]
    Cr.  BDT Project Account – {funder} (109201/202/203)  [asset_cash]

PIU entry (destination_company_id, cross-company via sudo().with_company()):
    Dr.  BDT Project Account – {funder} (109201/202/203)  [asset_cash]
    Cr.  Due to PMU – {funder}          (209301/302/303)  [liability_current]

Both entries reference each other via `ref` and are linked to this record.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..wizards.setup_helpers import (
    FUNDER_CODES,
    FUNDER_ACCOUNT_CODES,
    build_analytic_distribution,
    get_account_by_code,
)


class FundRelease(models.Model):
    _name = "lged.fund.release"
    _description = "LGED Fund Release (PMU → PIU transfer)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    # ------------------------------------------------------------------ #
    # Core fields                                                          #
    # ------------------------------------------------------------------ #

    name = fields.Char(
        string="Reference", required=True, copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("lged.fund.release"),
    )
    date = fields.Date(
        string="Release Date", required=True,
        default=fields.Date.context_today, tracking=True,
    )
    withdrawal_application_id = fields.Many2one(
        "lged.withdrawal.application", string="Withdrawal Application",
        domain="[('funder_analytic_account_id', '=', funder_analytic_account_id),"
               " ('project_analytic_account_id', '=', project_analytic_account_id),"
               " ('state', '=', 'funds_received')]",
        help="The originating WA that authorises this PMU→PIU transfer. "
             "Filtered to the same (funder, project) since Replenishment WAs are per-project.",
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
    amount = fields.Monetary(
        string="Amount", required=True,
        currency_field="currency_id", tracking=True,
    )

    # ------------------------------------------------------------------ #
    # Phase 3: journal entry links                                         #
    # ------------------------------------------------------------------ #

    pmu_move_id = fields.Many2one(
        "account.move",
        string="PMU Journal Entry",
        copy=False,
        readonly=True,
        help="Dr. Due from PIU / Cr. BDT Project Account — posted in the PMU company.",
    )
    piu_move_id = fields.Many2one(
        "account.move",
        string="PIU Journal Entry",
        copy=False,
        readonly=True,
        help="Dr. BDT Project Account / Cr. Due to PMU — posted in the PIU company.",
    )

    # ------------------------------------------------------------------ #
    # Workflow                                                             #
    # ------------------------------------------------------------------ #

    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("confirmed", "Confirmed"),
            ("cancelled", "Cancelled"),
        ],
        string="Status", default="draft", copy=False, tracking=True,
    )
    notes = fields.Text(string="Notes")

    # ------------------------------------------------------------------ #
    # Constraints                                                          #
    # ------------------------------------------------------------------ #

    @api.constrains("source_company_id", "destination_company_id")
    def _check_companies_differ(self):
        for release in self:
            if release.source_company_id == release.destination_company_id:
                raise ValidationError(
                    self.env._("The source and destination company must be different.")
                )

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _get_funder_code(self):
        """Resolve and validate the funder code from the analytic account name."""
        funder_code = self.funder_analytic_account_id.name
        if funder_code not in FUNDER_CODES:
            raise UserError(
                self.env._(
                    "Unknown funder '%s'.  Expected one of: %s.",
                    funder_code, ", ".join(FUNDER_CODES),
                )
            )
        return funder_code

    def _find_bdt_pa_journal(self, company, funder_code):
        """Return the BDT Project Account bank journal for *funder_code* in *company*.

        The PMU journal is named  'PMU {funder} PA (BDT)'.
        PIU journals are named    '{district_code} {funder} PA (BDT)'.
        Searching by funder substring + type=bank + company covers both cases.
        """
        journal = (
            self.env["account.journal"]
            .with_company(company)
            .search(
                [
                    ("company_id", "=", company.id),
                    ("type", "=", "bank"),
                    ("name", "like", f"{funder_code} PA (BDT)"),
                ],
                limit=1,
            )
        )
        if not journal:
            raise UserError(
                self.env._(
                    "BDT Project Account journal for funder '%s' not found in company '%s'.  "
                    "Please run the company setup wizard first.",
                    funder_code, company.name,
                )
            )
        return journal

    def _require_account(self, company, account_type, funder_code):
        """Fetch a funder GL account or raise a clear UserError."""
        code = FUNDER_ACCOUNT_CODES[account_type][funder_code]
        account = get_account_by_code(self.env, company, code)
        if not account:
            raise UserError(
                self.env._(
                    "Account %s (%s – %s) not found in company '%s'.  "
                    "Please run the company setup wizard first.",
                    code, account_type, funder_code, company.name,
                )
            )
        return account

    def _build_move_lines(self, *, debit_account, credit_account, amount, name, analytic_dist):
        """Return the two Command.create dicts for a balanced journal entry."""
        return [
            fields.Command.create({
                "account_id": debit_account.id,
                "name": name,
                "debit": amount,
                "credit": 0.0,
                "analytic_distribution": analytic_dist,
            }),
            fields.Command.create({
                "account_id": credit_account.id,
                "name": name,
                "debit": 0.0,
                "credit": amount,
                "analytic_distribution": analytic_dist,
            }),
        ]

    def _post_move(self, *, company, journal, line_vals, ref):
        """Create and post a journal entry in the given company context."""
        move = (
            self.env["account.move"]
            .sudo()
            .with_company(company)
            .create({
                "move_type": "entry",
                "journal_id": journal.id,
                "date": self.date,
                "company_id": company.id,
                "ref": ref,
                "line_ids": line_vals,
            })
        )
        move.action_post()
        return move

    # ------------------------------------------------------------------ #
    # State-transition actions                                             #
    # ------------------------------------------------------------------ #

    def action_confirm(self):
        """Post the PMU and PIU journal entries for each draft fund release."""
        for release in self:
            if release.state != "draft":
                raise UserError(
                    self.env._("Only Draft fund releases can be confirmed.")
                )

            funder_code = release._get_funder_code()
            pmu = release.source_company_id
            piu = release.destination_company_id
            amount = release.amount
            ref = release.name

            analytic_dist = build_analytic_distribution(
                release.funder_analytic_account_id,
                release.project_analytic_account_id,
            )
            line_name = (
                f"Fund Release {ref} – {funder_code} – "
                f"{pmu.name} → {piu.name}"
            )

            # ---- PMU side ------------------------------------------------
            # Dr. Due from PIU – {funder}  (109301/302/303)
            # Cr. BDT Project Account      (109201/202/203)
            pmu_journal = release._find_bdt_pa_journal(pmu, funder_code)
            pmu_due_from = release._require_account(pmu, "due_from", funder_code)
            pmu_pa = release._require_account(pmu, "project", funder_code)

            pmu_move = release._post_move(
                company=pmu,
                journal=pmu_journal,
                line_vals=release._build_move_lines(
                    debit_account=pmu_due_from,
                    credit_account=pmu_pa,
                    amount=amount,
                    name=line_name,
                    analytic_dist=analytic_dist,
                ),
                ref=ref,
            )

            # ---- PIU side (cross-company) ---------------------------------
            # Dr. BDT Project Account – {funder}  (119201/202/203)  [PIU-specific range]
            # Cr. Due to PMU  – {funder}           (209301/302/303)
            piu_journal = release._find_bdt_pa_journal(piu, funder_code)
            piu_pa = release._require_account(piu, "piu_project", funder_code)
            piu_due_to = release._require_account(piu, "due_to", funder_code)

            piu_move = release._post_move(
                company=piu,
                journal=piu_journal,
                line_vals=release._build_move_lines(
                    debit_account=piu_pa,
                    credit_account=piu_due_to,
                    amount=amount,
                    name=line_name,
                    analytic_dist=analytic_dist,
                ),
                ref=ref,
            )

            release.write({
                "state": "confirmed",
                "pmu_move_id": pmu_move.id,
                "piu_move_id": piu_move.id,
            })

    def action_cancel(self):
        """Cancel the fund release, reversing any posted journal entries."""
        for release in self:
            if release.state == "cancelled":
                continue

            if release.state == "confirmed":
                # Reverse both moves before flipping state.
                moves_to_reverse = (release.pmu_move_id | release.piu_move_id).filtered(
                    lambda m: m.state == "posted"
                )
                if moves_to_reverse:
                    reversal_vals = [{"date": fields.Date.context_today(self)}] * len(moves_to_reverse)
                    moves_to_reverse.sudo()._reverse_moves(reversal_vals, cancel=True)

            release.write({"state": "cancelled"})

    # ------------------------------------------------------------------ #
    # Smart button navigation                                              #
    # ------------------------------------------------------------------ #

    def action_open_pmu_move(self):
        """Open the PMU side journal entry (smart button)."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "PMU Journal Entry",
            "res_model": "account.move",
            "res_id": self.pmu_move_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_piu_move(self):
        """Open the PIU side journal entry (smart button)."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "PIU Journal Entry",
            "res_model": "account.move",
            "res_id": self.piu_move_id.id,
            "view_mode": "form",
            "target": "current",
        }
