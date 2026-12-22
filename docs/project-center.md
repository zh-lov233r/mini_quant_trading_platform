# Project Center and Paper Deployments

[中文](project-center.zh-CN.md) | [Documentation index](README.md)

Projects organize long-term goals, research, strategy references, Paper deployments and lessons. Strategy families and versions remain independent library assets; multiple projects can reference an exact version. A project neither owns nor copies strategy parameters.

The project tree shows regular projects and lets you expand several at once. Choose **New conversation in this project** beside a project to start there. **New conversation** at the top starts independently. You can move that work into an active project during discussion or after topic creation. Each independent conversation has a private internal record, unavailable as a target for project management, project strategy links or Paper deployments. Moving a conversation preserves history, strategy versions, approvals, backtests and deployments. See [research projects](research-experiments.md#research-projects).

## Workspace

Project tabs provide overview, research, strategies, Paper, knowledge and settings. The overview reads persisted server state for attention and progressing topics, conclusions, executable versions, Paper status, computation and token usage, and pending knowledge. Lists are paginated with complete counts. Unknown usage is not zero; results from different windows, universes or costs are not reranked together.

Strategies are grouped by family with exact versions. Manual references record a baseline, optimization, comparison or outcome purpose, a note and revision. Research sources, formal adoption and Paper references are derived relationships; removing a manual reference does not remove them or delete the strategy. Versions created or adopted in a project still enter the global strategy library. Strategy usage links back to projects and deployments.

## Paper Drafts and Ownership

One Portfolio represents one deployment and belongs to at most one project; a project may own several Portfolios. Accounts can serve multiple projects. Actual cash, orders, positions and reconciliation remain coordinated by account. Project allocations are not independent broker accounts.

Creating a Portfolio only saves a `draft`; its allocations are `draft` with auto-run disabled and no broker call. Project preparation selects an account, exact strategy versions and allocation parameters. The existing explicitly labeled activate-and-run action retains its separate authorization and data/reconciliation gates. Changing a strategy family's current version does not upgrade a deployment.

Existing Portfolios start unassigned. Initial assignment can preserve their current state. Transferring or removing an existing owner requires an inactive deployment without unfinished execution, pending orders or local positions in that Portfolio. Concurrent updates check the previous project ID. Ownership writes do not cancel orders, liquidate positions or run strategies.

New runs freeze project, Portfolio and strategy-version identities at execution. Historical runs are not attributed retroactively using today's owner, and remain accessible in Portfolio history. Archiving a project with active deployments is rejected with links to those deployments.

## Relationships

```mermaid
flowchart TB
    project["Project workspace"] --> topics["Topics, plans, experiments and conclusions"]
    project --> links["Exact strategy version references"]
    links --> library["Independent strategy families and versions"]
    project --> paper["Paper Portfolio: one project owner"]
    account["Shared Paper account"] --> paper
    paper --> allocations["Fixed versions and capital allocations"]
    allocations --> library
    topics --> drafts["Extraction jobs and pending knowledge"]
    files["Original documents and reading ranges"] --> drafts
    drafts -->|"Human review"| knowledge["Global knowledge library"]
    knowledge -->|"Retrieve and freeze exact revisions"| topics
```

## APIs and Schema Deployment

Project strategies use `/api/research/projects/{id}/strategies`, defaulting to 20 families per page. Adding a reference specifies an exact version and purpose; editing and removal include the reference revision. Deployments use `/api/research/projects/{id}/paper`. Global Portfolio lists filter by project or unassigned state; `PATCH /api/strategy-portfolios/{id}/project` checks the previous owner.

Project filters for knowledge items, extraction jobs and historical candidates accept only regular projects. Independent research yields `null` for the candidate’s `project_id` and for `source_project_id` on extraction jobs and knowledge items. The original topic remains traceable. Moving it later preserves the saved knowledge provenance.

Check the project and task draft schemas first using the [conversation query and membership upgrade](research-operations.md#conversation-query-and-membership-upgrade). Project Center also needs project strategy references, the Portfolio project field and draft state, and [knowledge library](knowledge-library.md) persistence. There is no Alembic workflow or schema mutation on startup or read. Stop relevant workers, verify the exact connection and counts read-only, back up and rehearse recovery, then obtain authorization before applying changes.

```bash
make project-center-schema
make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--sql
# Apply only after target, backup and deployment authorization are verified
make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--apply
```

The script uses backend `DATABASE_URL` and reports database, schema, port, existing counts and new structure. It neither assigns old Portfolios, backfills returns nor deletes records. Validate in isolation before daily deployment; restore verified backups rather than deleting references or raw market data manually. See [research operations](research-operations.md) for execution boundaries.
