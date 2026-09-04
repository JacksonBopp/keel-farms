# Discovery Questions — Keel Farms

For meetings with Clay Keel / Wendy Camacho. Goal: understand current
workflow, systems, and constraints well enough to define the data model and
recommendation logic in [architecture.md](architecture.md).

**Status after the 2026-09-03 kickoff:** most of the questions below were
answered at a high level -- see
[requirements.md](requirements.md#discovery-findings-kickoff-meeting-2026-09-03)
for what we learned. Kept here for reference and because several answers
raised new, more specific follow-ups, listed at the bottom under
"Follow-ups for 9/17."

## Business & workflow

- Walk us through a typical week for the sales/delivery team today — how are
  visits, deliveries, and routes currently planned and assigned?
- Who makes these assignment/routing decisions today, and what do they base
  them on?
- How many field staff are there, and what are their roles (sales, delivery,
  brand ambassador, hybrid)? The sponsor form mentions a team of four.
- What does a "good day" vs. a "bad day" look like for routing/assignments?
  What goes wrong today that this tool should prevent?
- What are the current pain points that made you want this project?
- Are there business rules that must always be followed (e.g. certain
  customers only visited by certain staff, delivery time windows, territory
  boundaries)?

## QuickBooks

- Which QuickBooks product/plan (Online vs. Desktop)?
- What data do you need from it — customers, invoices, sales history,
  products, something else?
- Who is the QuickBooks account admin who can grant API/developer access?
- Any existing exports/reports we could see as a starting point?

## Mobisoft CRM

- What data lives in Mobisoft (customers, opportunities, visit history,
  contact info)?
- Does Mobisoft have an API, or only manual export (CSV, etc.)?
- Who administers Mobisoft and can grant us access or exports?

## Delivery & routing

- How are delivery routes currently planned (manually, spreadsheet, another
  tool)?
- What's the geographic area covered? Any territory divisions already in
  place?
- What vehicle/driver constraints exist (capacity, schedule, working hours)?
- How far in advance are routes planned — daily, weekly?

## Sales & customer data

- What defines a "high-value" customer or "needs more attention" territory
  in your own terms?
- What does an "open opportunity" look like in your sales process?
- Is there historical data (how far back) we could use to validate
  recommendations?

## Event / activation use case

- Who currently decides where sampling events, activations, or brand
  ambassador visits happen, and what do they base it on?
- What makes a location/time a good candidate for an event (foot traffic,
  local events, weather, etc.)?
- How far in advance are these planned?

## Public data sources

- Are there specific public data sources you already use or trust (local
  event calendars, weather, demographic data, business listings)?
- Any data sources to avoid (cost, licensing, reliability concerns)?

## Data & security

- What data is sensitive and needs special handling (customer PII, financial
  data, employee data)?
- Are there compliance requirements we should know about?
- Where should the prototype run — cloud, on-prem, or doesn't matter for a
  proof-of-concept?
- Who should have access to the dashboard, and does it need login/auth for
  the prototype phase?

## Success criteria & scope

- What would make this project a success from your side by the end of the
  semester?
- Of the three core use cases (daily routing, territory attention,
  event/activation suggestions), is one more important to get right than
  the others?
- Is there a go/no-go decision point for moving this from prototype to real
  production use? What would that require?
- Who is the point of contact for ongoing questions during the semester —
  Clay, Wendy, or someone else on staff?

## Logistics

- How often can we meet/check in during the semester?
- Any systems or scheduling constraints on when we can get API
  access/credentials set up?

## Follow-ups for 9/17 (raised by the 9/3 kickoff notes)

- What exactly is a "sell spot" (of the ~5,000 mentioned)? Is it a shelf
  placement, a product listing, something else?
- Is Toast relevant to this project at all, or is it a separate part of
  the business (e.g. tasting room/restaurant) with no bearing on wine
  distribution/routing?
- Mobisoft only has 2026 data, but the 170 delivery accounts are said to
  have "lots of historical data" -- where does that history actually
  live? QuickBooks? Manual spreadsheets?
- Can we see the actual spreadsheets being used manually today?
- Is there an existing source for the ~25,000 Florida alcohol accounts
  (e.g. the state's ABT license database), or would we need to build that
  list from public records ourselves?
- What makes a prospective retailer worth pursuing, in Clay's own words --
  size, location, existing brand mix, foot traffic?
- Is the Walmart endcap goal a live, specific negotiation, or an example
  of the type of account the sales rep chases?
- Can we get sandbox/developer credentials for QuickBooks and Mobisoft
  instead of production access, given the "errors we might make" concern?
- Can we use anonymized or synthetic data for development throughout, and
  only use real data for a final demo?
