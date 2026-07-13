from odoo import fields, models

from .setup_helpers import FUNDER_CODES, setup_pmu_funder_accounts


class PmuSetupWizard(models.TransientModel):
    _name = "lged.pmu.setup.wizard"
    _description = "One-time PMU company configuration (funder journals + accounts + currencies)"

    pmu_company_id = fields.Many2one(
        "res.company", string="PMU Company", required=True,
        default=lambda self: self.env.company,
        help="The company that will act as PMU parent. Usually the currently "
             "active company. This wizard is idempotent — running it a second "
             "time only creates missing pieces.",
    )
    result_message = fields.Text(string="Result", readonly=True)

    def action_configure(self):
        self.ensure_one()
        setup_pmu_funder_accounts(self.env, self.pmu_company_id)
        self.result_message = self.env._(
            "PMU %(company)s configured for funders: %(funders)s.\n"
            "USD and BDT are active; each funder now has a USD Designated "
            "Account journal, a BDT Project Account journal, and a "
            "Due-from-PIU clearing account. The Exchange Difference journal "
            "is wired.",
            company=self.pmu_company_id.name,
            funders=", ".join(FUNDER_CODES),
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
