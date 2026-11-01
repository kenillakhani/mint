# 0009: Company ecosystem graph

**Status:** accepted, 2026-11-01

## Context
The only verified edges are NSE industry memberships (ADR 0004). They are too coarse to answer the question
"who else moves when Jio grows?". That question needs company-to-company edges: tower and fibre suppliers,
contractors, lessors, lenders, distributors and customers, plus competitors and substitutes (the negative side).
No free, structured source of Indian supplier/customer relationships exists. Annual-report related-party notes
and filings mention some, but in unstructured form.

## Decision
- **One AI task per company, `company_graph`** (prompt `ai/prompts/company_graph.v<N>.md`). It returns aliases,
  business units and categorical links: relation, sign, importance (core / significant / minor), confidence
  (high / medium / low), a one-line mechanism and data gaps. The AI produces no numbers. Deterministic maps in
  code turn the categories into stored values: importance 0.9 / 0.6 / 0.3, confidence 0.8 / 0.6 / 0.35.
- **Inputs are grounded and untrusted text is fenced:**
  - name, NSE industry and same-industry peers (for names and symbols);
  - the latest filed segment mix (consolidated preferred);
  - the last 40 non-routine announcements, inside `<untrusted>`.
- **Output is checked** by schema validation and post-validation. Placeholder links, self-links and fewer than
  3 links are rejected (seen in the v1 pilot). A rejected output is retried once.
- **Resolution is deterministic, and the AI never mints identifiers:**
  - A claimed NSE symbol counts only if it is in the security master (`securities`, else `instruments` plus
    recent bhavcopy symbols), after `symbol_changes`.
  - Otherwise the normalised name is matched exactly, in this order: master names (with and without
    parenthesised parts), existing graph organisations / units, then known aliases. Ambiguity is not guessed.
  - Anything still unmatched becomes `org:<slug>`, typed private / foreign / government. A failed symbol claim
    is kept in `attrs.claimed_symbol`.
  - Composite counterparties ("A / B") are skipped.
  - Units become `business_unit` entities, namespaced by parent unless the name starts with the parent's first
    word. They link to the parent with `subsidiary_of`. A listed unit is its `NSE:` company.
- **Canonical edges** go into the existing `relationships` table as `hypothesis` rows, created by
  `ai:<provider>/<model>/company_graph.<v>`:
  - flow relations run from the provider to the receiver (supplies, provides_technology / logistics,
    builds_for, leases_to, lends_to, distributes_for, invests_in);
  - symmetric relations (competes_with, substitutes, partners_with) store the two ids sorted.
  - `impact_direction` is the AI's sign: does a business up-move on the focus side help or hurt the other side.
- **Corroboration, not overwrite:**
  - `merge_relationship` unions evidence by `ref = focus:<entity id>`. Confidence and importance are the
    maximum over the evidence, and conflicting signs become `mixed`.
  - Corroboration is the number of distinct focus refs. Example: Indus Towers → Vodafone Idea is proposed
    independently by the INDUSTOWER, IDEA and BHARTIARTL builds.
  - Rebuilding a focus withdraws only that focus's evidence, from any company-graph version. It recomputes the
    edge from what remains, deletes edges left empty, prunes orphan `org:` entities, and replaces only the
    aliases that earlier company-graph builds contributed.
- **Aliases** are stored on the focus entity (`attrs.aliases`) for news tagging. Names of other listed
  companies, separately listed units and commentary are dropped. `upsert_entity` now merges attrs, so a
  re-seed from instruments keeps them.
- **The AI call holds no DuckDB lock.** `run_task(con=None)` opens short connections for the cache lookup and
  the log. Batch builds run the AI calls in threads and write serially, in market-cap order, so resolution is
  deterministic.

## Alternatives considered
- **Mining related-party notes and annual reports first.** These are more verifiable but cover only related
  parties and need PDF parsing. They are a later step to *verify* AI edges, not a replacement.
- **Letting the AI return symbols as identifiers.** Rejected. The v1 pilot shows the model gives wrong or
  renamed symbols (VODAIDEA, TATAMOTORS), so identifiers must come from the master.
- **Numeric confidence from the model.** Rejected. Categories with fixed maps keep the AI from producing
  stored numbers.

## Consequences and known limits
- Every edge is an unverified hypothesis drawn from the model's background knowledge. Nothing is promoted to
  `verified` without a sourced document.
- The model's knowledge has a cutoff. Recent events reach it only through the announcements excerpt (for
  example, the Jio Platforms listing, which resolved to `NSE:JPL`).
- Links sometimes name a segment that was not declared as a unit. These are attached to the parent and the
  build records a warning.
- `impact()` follows the single best path per node. Opposing paths are not netted: Jio→Indus is a positive
  tenancy edge, but the competitor→Airtel→Indus path is negative. The UI should show the path.
- Cost is about $0.05–0.08 per company (sonnet via the Claude CLI), roughly 25 s per call; 4 workers do 8
  companies in about 60 s.
