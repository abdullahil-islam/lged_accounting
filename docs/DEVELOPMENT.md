# Local Development Setup

This repo holds only the custom addon (`addons/lged_donor_funds`) — Odoo 19
Enterprise itself is not vendored here, since Enterprise addons require a
valid license and aren't redistributable.

## Prerequisites

- Docker and Docker Compose.
- A licensed checkout of the Odoo 19 Enterprise addons (e.g. from your
  Odoo.sh subscription or the private `odoo/enterprise` GitHub repo).

## Steps

1. Copy `.env.example` to `.env` and set `ODOO_ENTERPRISE_PATH` to the local
   path of your Odoo 19 Enterprise addons checkout.
2. Start the stack:
   ```
   docker compose up
   ```
3. Open http://localhost:8069 and create a database. On the "Apps" screen,
   install the **LGED Donor Fund Tracking** module (search for
   `lged_donor_funds`).
4. Under **LGED Donor Funds > Configuration > PIU Company Setup**, upload a
   CSV (`district_code,district_name` columns) to bulk-create the 42 PIU
   companies as children of the current (PMU) company.

## Running without Enterprise (community-only sanity checks)

For quick syntax/install checks of the custom module against the Community
edition (no Enterprise-only features like Studio/Consolidation), you can
drop the `enterprise` volume mount from `docker-compose.yml` and use the
stock `odoo:19` image as-is — the module only depends on the `account` and
`analytic` Community modules.

## Module layout

```
addons/lged_donor_funds/
├── models/                  # lged.withdrawal.application, lged.fund.release
├── wizards/                 # CSV-driven PIU company setup wizard
├── data/                    # Funder/Project analytic plans, sequences
├── security/                # ir.model.access.csv
└── views/                   # form/list views, menu
```
