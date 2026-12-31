# How Fusion tracks planned work

[Current status and priorities](../REVIEW-GPT-6.3-astra.md) · [Shipped behaviour](../README.md)

Use one Markdown file per workstream. This directory explains how to maintain
those files; it is not another status board. `docs/` explains how to use features
that exist today. `archive/` preserves past decisions and test evidence.

## Adding or changing work

1. Choose a stable filename and milestone prefix. Do not renumber existing IDs.
2. Start with the template below. Link the plan from the root index. Keep notes
   required for review in Git, not only in a local `.hermes/plans/` file.
3. Keep one checklist in the plan. Link an issue for discussion or a PR for a
   reviewable change rather than copying the checklist into both. Separate
   repository PRs for coordinated work should link to each other.
4. In an implementation PR mark work **In review**, not **Merged**. Attach the
   verification scope and results. A merged plan alone never ships a feature.
5. On merge, confirm the final commit and record it in the next tracker update.
   Update the root summary if priorities changed. When a stream finishes, archive
   its decisions, fix incoming links and move current usage into the product docs.

Use **Proposed** for unapproved ideas, **Authorized** for agreed scope,
**In progress** for implementation, **In review** for an open implementation PR,
**Merged** for delivered work, **Gated** for work awaiting named evidence or a
specific decision, and **On hold** for deliberately paused work. A gate is not a
calendar deadline. Record who can lift it and what evidence they need.

## Copyable plan skeleton

```markdown
# Workstream name (XX)
Status: Proposed | Decision owner: maintainer | Baseline: <commit>

## Goal and non-goals
What changes for the user? What stays unchanged?

## Milestones
- [ ] XX-01 — Deliverable. Acceptance test: … Evidence: issue or PR link.

## Decision before proceeding
Condition, measurement and person approving the next milestone.

## Verification and recovery
Offline checks, sensitive inputs, failure cases and rollback strategy.
```
