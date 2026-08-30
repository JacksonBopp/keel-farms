# Architecture Overview

## Goal

Prototype an AI-assisted workflow tool for Keel Farms that recommends daily
sales/delivery routing and staff assignments, and surfaces event/activation
opportunities, by combining internal business data with public data sources.

## Components

- **backend/** — FastAPI service. Owns integrations with QuickBooks and
  Mobisoft CRM, the data model, and the recommendation engine.
- **frontend/** — React + TypeScript dashboard for managers to review
  recommendations and see the reasoning behind them.
- **Database** — PostgreSQL, storing normalized customer, delivery, staff,
  and territory data pulled from source systems.

## Data flow (planned)

1. Pull customer/sales/invoice data from QuickBooks and CRM data from
   Mobisoft via their APIs.
2. Normalize into a shared data model (customers, opportunities, deliveries,
   staff, territories).
3. Enrich with selected public data (geography, local events, weather,
   demographics) as needed for routing/activation use cases.
4. Recommendation engine produces daily routing/assignment suggestions and
   event/activation candidates, with the reasoning behind each.
5. Dashboard displays recommendations for manager review.

## Open questions (to resolve during discovery with Keel Farms)

- QuickBooks and Mobisoft API access/credentials and available data exports.
- Which public data sources are actually useful (events, weather, demographics).
- Number and roles of field staff to plan for (spec mentions 3-4 field team
  members plus a fifth support role).
- Security/compliance requirements around customer and business data.
