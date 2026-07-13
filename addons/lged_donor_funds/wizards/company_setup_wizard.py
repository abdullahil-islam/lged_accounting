import base64
import csv
import io

from odoo import fields, models
from odoo.exceptions import UserError

from .setup_helpers import FUNDER_CODES, setup_piu_funder_accounts


class CompanySetupWizard(models.TransientModel):
    _name = "lged.company.setup.wizard"
    _description = "Bulk-create PIU companies under a PMU company from a CSV list"

    pmu_company_id = fields.Many2one(
        "res.company", string="PMU Company", required=True,
        default=lambda self: self.env.company,
        help="Parent company that the newly created PIU companies will report under.",
    )
    csv_file = fields.Binary(string="PIU List (CSV)", required=True)
    csv_filename = fields.Char(string="Filename")
    create_funder_journals = fields.Boolean(
        string="Create funder accounts & journals", default=True,
        help="For each PIU, create one BDT Project Account (journal + GL) per "
             "funder (ADB/IFAD/GON) and the matching Due-to-PMU clearing "
             "accounts, so project funds stay structurally segregated.",
    )
    grant_user_ids = fields.Many2many(
        "res.users", string="Grant access to these users",
        help="These users (e.g. PMU finance/audit roles) will be given access "
             "to every PIU company created by this run.",
    )
    result_message = fields.Text(string="Result", readonly=True)

    def _parse_csv(self):
        """Expected columns: district_code,district_name (header row required)."""
        if not self.csv_file:
            raise UserError(self.env._("Please attach a CSV file first."))
        raw = base64.b64decode(self.csv_file)
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for line_no, row in enumerate(reader, start=2):
            code = (row.get("district_code") or "").strip()
            name = (row.get("district_name") or "").strip()
            if not code or not name:
                raise UserError(
                    self.env._(
                        "Row %(line)s is missing district_code or district_name.",
                        line=line_no,
                    )
                )
            rows.append((code, name))
        if not rows:
            raise UserError(self.env._("The CSV file has no data rows."))
        return rows

    def action_import(self):
        self.ensure_one()
        rows = self._parse_csv()
        Company = self.env["res.company"]

        created, skipped = [], []
        for district_code, district_name in rows:
            company_name = f"LGED PIU - {district_name}"
            existing = Company.search(
                [("name", "=", company_name), ("parent_id", "=", self.pmu_company_id.id)],
                limit=1,
            )
            if existing:
                skipped.append(company_name)
                if self.create_funder_journals:
                    # Idempotent: fills in anything missing on a prior PIU.
                    setup_piu_funder_accounts(self.env, existing, district_code)
                continue

            company = Company.create({
                "name": company_name,
                "parent_id": self.pmu_company_id.id,
                "currency_id": self.pmu_company_id.currency_id.id,
            })
            created.append(company_name)

            if self.create_funder_journals:
                setup_piu_funder_accounts(self.env, company, district_code)

            if self.grant_user_ids:
                self.grant_user_ids.write({"company_ids": [(4, company.id)]})

        self.result_message = self.env._(
            "Created %(created)s compan(y/ies): %(created_names)s.\n"
            "Skipped %(skipped)s already-existing compan(y/ies): %(skipped_names)s.\n"
            "Funder accounts configured for: %(funders)s.",
            created=len(created),
            created_names=", ".join(created) or "-",
            skipped=len(skipped),
            skipped_names=", ".join(skipped) or "-",
            funders=", ".join(FUNDER_CODES),
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
