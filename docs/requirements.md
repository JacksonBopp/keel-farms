# Project Requirements (from sponsor form)

Source: USF CIS-4910 Senior Project sponsor form, Keel Farms Inc.
Sponsor contacts: Clay Keel, Wendy Camacho.

## Scope

1. Discovery and requirements gathering with the company (current workflow,
   systems, team roles, business goals).
2. Review available APIs/data export methods from QuickBooks, Mobisoft CRM,
   and any other selected systems.
3. Create a data model combining internal business data with useful public
   information.
4. Build a rules-based and/or AI-assisted recommendation engine for
   assigning sales visits, deliveries, and event opportunities.
5. Build a simple dashboard/reporting view for managers to review
   recommendations and see why they were suggested.
6. Core use cases:
   - Recommend daily routing/assignment of field team members.
   - Identify customers/territories needing more attention.
   - Suggest brand ambassador events/sampling activations based on delivery
     locations and sales performance.
7. Documentation: system design, integrations, assumptions, security
   considerations, next steps for future expansion.

## Deliverables

- Working prototype
- Architecture overview
- API/data integration approach
- Recommendation logic
- User workflow examples
- Presentation of findings and business value
- Assessment of what's needed to move to full production use

## Discovery findings (kickoff meeting, 2026-09-03)

Primary contact for automation/service programs: Wendy Camacho.

### Business structure

- Three-tier alcohol distribution: Producer (Florida Berry Wines) →
  Wholesaler (6 Star Beverage, built in-house by Keel Farms) → Retailer
  (varies).
- 1,200 customers, ~5,000 "sell spots" (exact definition still TBD --
  follow up next meeting).
- 35 full-time / 135 part-time staff in full season.
- Also uses Toast for registers/restaurant service -- scope relevance
  (wine distribution vs. a separate part of the business) still TBD.

### The core problem

Not just routing -- also prospect targeting. ~25,000 alcohol retail
accounts exist in Florida; Keel Farms needs to identify which are worth
pursuing (a high sale-to-stop ratio matters for a small business) within
roughly a **50-mile radius of their home base**. They want to both work
their existing ranked accounts and explore new accounts that "profile"
well.

**Update (2026-09-06):** found a real, free, public source for this --
Florida's DBPR publishes the state's alcoholic beverage license data as
a daily-updated CSV extract (retail licenses specifically, ~50k rows
statewide). See docs/architecture.md's "Prospect data sources" section
for the actual integration; it's live and pluggable (add/remove sources
from the dashboard), not just a one-off import. Doesn't replace the
sponsor's own instinct/local knowledge about which accounts "profile"
well -- it's a data feed, not a judgment call.

### Field team

- 3 reps on the road:
  - 1 sales/upsell rep -- targets larger placements (e.g., a Walmart
    endcap). Fewer stops, higher value per stop.
  - 2 route/pedal reps -- deliver more, sell less per stop.
- 170 current delivery accounts, with historical data (see "Data
  availability" below for a caveat on how much history actually exists).

### Target metrics

- Average **$120 revenue per stop** (aggregate goal).
- Minimize stops where nothing sells ("zero-sale stops").
- End-to-end workflow goal: a manager spends about **30 minutes at the
  end of a period to generate routes for the next 1-2 weeks** -- this is
  a periodic batch planning tool, not real-time dispatch.

### Dashboard requirements (manager-facing)

- Alert when a location/account hasn't been profitable.
- Track average sales per stop, and rank accounts.
- Track how long a driver stays at an account (dwell time).
- Account for Florida seasonality (snowbird season, local events like the
  Strawberry Festival).
- Recommend/decide how often an account should be visited, based on data.
- Filters on time period.
- Individual driver performance visibility.
- Role-based access: admin vs. executive tiers; very few total users.

### Data availability (open question -- follow up 9/17)

- Mobisoft CRM: data only goes back to **2026** (this year).
- QuickBooks: data goes back to **pre-2025**.
- The 170 accounts are described as having "lots of historical data" --
  need to confirm where that history actually lives, since it doesn't
  fully line up with the CRM-only-has-2026-data note above.

### Integration priority

- **Mobisoft CRM access: no issue.** Prioritize this integration first.
- **QuickBooks access: sponsor flagged it as risky** ("errors we might
  make"). Treat as lower-priority/stretch; consider read-only exports
  instead of a live write-capable integration.

### Cadence

- Biweekly meetings going forward. Team writes status reports for the
  sponsor between meetings.
- Next meeting: **September 17, 2026, 11:30 AM**.
