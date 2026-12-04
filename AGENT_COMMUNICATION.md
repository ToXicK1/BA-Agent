# Agent communication

Agents never call each other. The engine passes typed messages and stores each one, so every run can be inspected under Agent activity.

## Task

A row in `agent_tasks`:

| Field | Meaning |
|---|---|
| `id`, `run_id`, `project_id` | identity and scope |
| `key` | name in the plan, unique within the run |
| `kind`, `parent_id` | `work`, or `review` of another task |
| `agent_key`, `objective` | who does what |
| `inputs` | focus codes, document type, document passages |
| `output_schema` | Pydantic contract the answer must match |
| `depends_on`, `condition` | edges of the graph, and "only if task X produced at least N of field Y" |
| `status` | pending, running, succeeded, failed, skipped, cancelled, needs_information |
| `validation_status` | pending, passed, passed_with_issues, unreviewed, failed, not_required |
| `attempt`, `revision` | bounded loop counters |
| `output`, `committed`, `review`, `error` | result, stored records, review, reason of failure |

## Envelopes

Rows in `agent_messages`: `sender`, `recipient`, `type`, `task_id`, `payload`.

`delegate` (supervisor to specialist), `result`, `failure`, `review_request`, `review_result`, `revision_request`, `assessment` (the supervisor's check and any follow-up tasks).

## Flow

```mermaid
sequenceDiagram
  participant E as Engine
  participant S as Lead BA
  participant A as Specialist
  participant V as Validation agent
  participant C as Committer
  E->>S: request, project state, roster
  S-->>E: ExecutionPlan
  E->>E: validate (agents, loops, limits)
  E->>A: objective, relevant records, passages, upstream results
  A-->>E: typed output
  E->>E: schema and deterministic checks
  E->>V: evidence and output (if review is required)
  V-->>E: approve, or revise with fixes
  E->>A: revision request (bounded)
  E->>C: accepted output
  C->>C: permissions, links, quotes, approval state
  E->>S: results, failures, stored codes
  S-->>E: reply, assessments, optional follow-up (bounded)
```

## Drafts and references

New items carry a temporary `ref` (R1, US1). Other items in the same answer point to it through `derives_from` and `depends_on`. The committer replaces refs with codes (FR-001), and dependent tasks receive those codes. A draft that nearly repeats an existing record is merged into it. `update_code` proposes a change: drafts are updated, approved records get a modification request.

## Sources

Material is given in blocks with a ref: `M1` the BA's message, `S1` document passages, `W1` retrieved web pages. A citation is a ref and an exact quote. The platform searches for the quote in that block and stores whether it was found. Decisions, recorded answers and test results need a found quote.

## Bounds

| Limit | Default |
|---|---|
| tasks in a run, in parallel | 12, 3 |
| answers per revision, revisions | 2 to 3, 1 |
| follow-up rounds | 1, with at most 3 tasks |
| plan attempts | 3 |
| run time, run tokens | 30 minutes, 400,000 |
| retries on provider errors | 2, then the fallback model |

## Failure and recovery

- A failed task does not stop independent tasks. Its dependents are skipped with the reason.
- `needs_information` means a gate stopped the task before any model call, with a list of what is missing.
- If the reviewer fails, the work is `unreviewed`, never `passed`.
- Review issues the author could not fix become open findings.
- Failures shown beside the reply come from stored state, so the model cannot leave them out.
- Each run holds a lease renewed every 15 seconds. If the worker dies, another continues from the finished tasks, at most three times.
- Cancelling discards results that arrive late. Retrying repeats only what did not succeed.
