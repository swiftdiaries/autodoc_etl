# autodoc_etl design

Financial PDFs have a long tail of layouts. A fixed pipeline (ghostfin's split → classify → extract → validate) fits the
common shape and breaks on the rest. autodoc_etl lets an agent look at each document and write the pipeline for it,
then run that pipeline durably inside a sandbox.

## Usage sketch

```ts
const app = await openAutodoc({
  storage: await openNodeSqliteStorage("./autodoc.sqlite"),
  sandboxes: [gondolinProvider(), localProvider],
  defaultSandbox: "gondolin",
  models,
  agentModel: { provider: "anthropic", modelId: "claude-sonnet-5-5" },
  workRoot: "./work",
});

const job = await app.submit({ pdfPath: "./fund_q3.pdf", target: "holdings", requestId: "fund_q3" }, context);
const result = await job.wait(context);   // HoldingsResult, accepted by validate
await app.close(context);
```

Inside the job, the agent writes a codemode script per attempt, for example:

```js
const doc = await tools.inspect_pdf({});
const candidates = doc.pages.filter((p) => p.head.some((l) => /schedule of investments/i.test(l)));
const soi = await tools.llm_filter({ items: candidates.map((p) => `page:${p.n}`), prompt: "Is this page part of the Schedule of Investments?" });
const tableRefs = doc.pages.filter((p) => soi.includes(`page:${p.n}`)).flatMap((p) => p.tables.map((t) => t.ref));
const rows = await tools.llm_map({ items: tableRefs, schema: "holding_rows", hints: ["Column 3 is shares"], glean: 1 });
const holdings = rows.filter(Array.isArray).flat();   // each row carries source and Money parsed with the page's unit
const merged = await tools.llm_resolve({ items: holdings, prompt: "Same holding split across pages?", blockBy: "company_name" });
const [t] = await tools.llm_map({ items: [tableRefs.at(-1)], schema: "totals" });
const totals = { soiPages: soi.map((p) => p.n), totalCost: t.totalCost, totalFairValue: t.totalFairValue };
const { accepted, issues } = await tools.emit_result({ target: "holdings", result: { holdings: merged, totals } });
text(accepted ? "accepted" : issues);
```

## Layers

1. **Harness** (`src/harness.ts`). One pi-durable Harness over SQLite and one conversation per document. The creating
   commit writes an `autodoc.job` doc that names the PDF, the target, and the sandbox spec. `requestId` makes
   resubmission idempotent, and `harness.resume()` finishes any job a crash interrupted.
2. **Agent loop**. The model is offered one tool, `codemode`, plus a prompt section with the op algebra, the target
   schema, and the top-k stored pipelines from similar documents. It inspects, writes a script, reads the issues, and
   revises. The run ends when the model answers. The host's `wait()` then reads the Job doc: no accepted result means
   it submits a revision prompt as a new input (request id `<id>/rev<n>`) and counts it in `Job.revisions`, up to
   `maxRevisions`. An `onYield` hook cannot own this: its continuation runs in a successor generation task, so a
   hook memo never counts past one, and hooks have no document writes.
3. **Ops** (`src/ops/`), callable only from scripts (`callers: ["tools"]`):
   - **Doc ops** run Python in the sandbox and return refs, not content: `inspect_pdf`, `peek` (bounded), `render_page`,
     `py`.
   - **LLM ops** resolve refs on the host: `llm_map` (with optional gleaning rounds), `llm_filter`, `llm_reduce`,
     `llm_resolve`. Each item goes through `callModel`, which checks the conversation's `autodoc.llm-cache` doc first.
   - **Check ops** use no model: `validate` and `emit_result`.
   - **Extraction prompts belong to the host.** `llm_map` with `holding_rows`, `fund_rows`, `totals` or `fund_totals`
     sends the fixed prompt in `EXTRACT_PROMPTS` plus the script's optional `hints` (column notes, trimmed, deduped and
     sorted), and rejects a `prompt`. A script is select, extract, clean, emit: revisions change the pure-JS select and
     clean code around an unchanging extract call, so they reread nothing. Other schemas take the script's `prompt`.
   - **Numbers never come from the model.** The model copies cells as printed (`*_raw` strings); `llm_map` with the
     `holding_rows` or `totals` schema parses them into Money on the host with the page's unit from `inspect_pdf`,
     so "(1,234)" under "(in thousands)" becomes whole dollars without a model or a script touching the digits.
     `await parseMoney(raw, unit)` is also a codemode global for cells the ops did not parse; it is async because
     codemode globals are journaled host round trips, which is also why the ops do the bulk of the parsing.
4. **Sandbox** (`src/sandbox/`). A `SandboxProvider` returns a `Sandbox` that can only `exec(argv)` with the workspace
   mounted. Gondolin first; Docker and other microVMs implement the same two methods.

## Decisions

**Code ops are not tools.** [DocETL](index.md#credits) needs `map`/`filter`/`reduce` operators because its pipelines are YAML. Here the
pipeline is a JavaScript program, so `Array.map`, `filter`, and `reduce` are the code ops, at no tool-call or journal
cost. Tools exist only for work QuickJS cannot do: native PDF libraries, the model, and Python.

**Content moves by reference.** Arguments and results of every nested call are committed and copied through the VM. A
200-page document passed inline would be stored several times and fill `pi.live`. Doc ops write to `artifacts/` and
return refs (`page:12`, `table:12:0`) with short summaries. LLM ops load the content on the host. The script sees
content only through `peek`, which is capped.

**Revisions are cheap because of our cache, not codemode's journal.** Codemode's journal and keyed nested calls make a
script survive a crash, but their results are deleted when the script settles (`durable/src/codemode/codemode.ts`).
The agent's next script would pay for every model call again. The `autodoc.llm-cache` doc outlives scripts and is keyed
by hash(model, prompt, schema, item ref), where the prompt is the host prompt plus hints for extraction schemas. A model call is at-least-once: a crash between response and commit pays twice.

**`emit_result` saves the result; it can't end the run.** A nested call's result carries no `control`, so
`terminate` from inside a script never reaches the generation. The stop rule is the host's `wait()` loop described
above: the run ends when the model answers, and the host decides whether to send it back.

**Validation checks completeness, not only consistency.** Within-row checks (FV − cost = UGL, subtotals) pass on an
empty or truncated result. `validate` also reconciles emitted rows against facts the rows can't fake. The sums must
match the printed grand totals, every SOI page must contribute rows, the row count must be near the SOI tables'
candidate count from `inspect_pdf`, and the grand fair value must reconcile to partners' capital.

**Every value carries provenance.** Money is `{ value, raw }`, and each holding has `source: { page, table, row }`. A
wrong number traces to its cell, and the eval scores parsing separately from locating.

**Narrow sandbox seam, one path namespace.** pi-durable's `ExecutionEnv` has about 25 methods, and our ops need one:
run a program. Files live on the host side of the mount (`RealFSProvider` for Gondolin, a bind mount for Docker), so a
provider never implements a filesystem. Every path an op takes or returns is relative to the workspace. Providers
rewrite guest paths in output. There is no shell tool. The `SandboxRegistry` keeps one sandbox per job, does not cache a
failed open, and caps concurrent opens, since `resume()` after a crash restarts every in-flight job at once.

**Two sandboxes, two jobs.** QuickJS isolates the composition: a script can only call tools. The VM isolates
execution: PDF parsers and agent-written Python, with no network unless the spec grants hosts. Model calls run on the
host, so API keys never enter the VM.

**Credentials stay on the host, and WIF is a mode, not a store.** `--auth env|pi|wif` picks where pi-ai finds them.
`env` reads `AUTODOC_ANTHROPIC_API_KEY` (`src/auth/env.ts`) and hides the generic `ANTHROPIC_*` variables, so autodoc's
key is not the one every other Anthropic-aware tool on the machine picks up, and a global key is never billed instead.
`wif` is Anthropic workload identity federation: an OIDC JWT from the CI or cluster issuer, in the file named by
`ANTHROPIC_IDENTITY_TOKEN_FILE`, is exchanged at `/v1/oauth/token` for a short-lived access token. pi-ai already does
the exchange through the Anthropic SDK (file re-read per exchange, refresh before expiry, in memory only), but ranks it
below API keys. `src/auth/wif.ts` fails early on missing variables and hides every other credential variable, so the
mode never falls back to a key. It is not a `CredentialStore`: the federated token is not an `sk-ant-oat` token, so
pi-ai would send it as `x-api-key`. The identity is whatever the issuer's JWT carries; nothing here is issuer-specific.

**LP schedules are their own target, `fund_positions`.** A pension plan's private-markets summary lists one row per
fund commitment (commitment, contributed, distributions, NAV, total value, net IRR), not one row per portfolio company,
so forcing it into `holdings` would invent an instrument and lose half the columns. Its cells are `Figure`
(`{value: number | null, raw}`), not `Money`: a schedule prints `NM` or `N/A` where a value is not meaningful, and
`null` keeps that apart from a printed zero (a money dash stays 0, as in `parseMoney`). `Money` stays non-null, so
holdings code never handles a state holdings never have. IRR is in percent points, as printed, so exact comparison sees
no float noise. `checkFundPositions` reconciles like `checkHoldings`: NAV (or commitment, on a performance table)
against the printed total, every schedule page contributing rows, the row count against `inspect_pdf`, and a high issue
when more than 10% of a money column is null, so nulls cannot dodge the sum. Per-target checks and prompt guides live
in tables typed `satisfies Record<Target, ...>`, so a new target fails to compile until it is handled.

**A request may name one fund, and that fund is part of the job's identity.** Master-feeder and umbrella documents hold
several funds' statements in one PDF. `JobRequest.fund` names the fund to extract and `lookThrough: true` asks for the
master fund's holdings behind a feeder instead of the feeder's single "investment in master fund" line. Both are
canonicalised once at `submit` (a blank fund and `lookThrough: false` are dropped), stored on the Job doc only when set,
rendered by one `describeTask` into both the kickoff message and the system prompt, and appended to the request key
only when set. So two funds of one PDF under one requestId are two jobs with two workspaces, while every request
without them keeps the key and workspace directory it always had. `target` stays a conflict-checked attribute rather
than part of the key, as before. Validation does not read either field; the eval's ground truth (`meta.task`) decides
which schedule is right.

**Cost is attributed per op.** pi-durable counts usage per tool name. Batch ops report usage tagged with the op in
`details`, and `callModel` appends `{ op, key, item, usage }` to `artifacts/trace.jsonl`. That file also serves as the
review trace for a bad extraction after its script is gone.

## Candidates considered

- **A. Agent emits DocETL YAML, run by the Python DocETL runner in the sandbox.** It reuses ghostfin's prompts and
  operators directly. The real cost is losing per-call replay and the shared cache, and adding a language boundary to
  every revision. Its "can't branch" weakness is smaller than it looks, since ghostfin pre-classifies pages. What A has
  that B must copy: DocETL's gleaning and resolve operators, now `llm_map({ glean })` and `llm_resolve`.
- **B. Agent writes a codemode script over typed op tools (chosen).** The pipeline can branch per page. Crash replay
  comes from codemode, revisions are cheap through the cache, and the op surface is small.

## Long tail: pipeline reuse

A script that `emit_result` accepts is stored with its document's profile. A new document gets the top-k stored scripts
by `layoutSimilarity` (`src/domain.ts`) as examples in its prompt section. The agent adapts them instead of starting
from nothing. An exact-match signature would miss the same fund's report next quarter when it gains a page. A learned
router waits until the eval corpus can train and judge one.

A stored script is text a PDF had a hand in, so the library is a prompt-injection surface. The boundaries that hold are
the library's `scope` (a job only sees scripts from its own scope) and the fact that a script can only call our tools.
Stripping comments, refusing scripts with more than a few thousand characters of string literals, and fencing each
example with a per-render nonce only shrink the payload a document can carry; they are not the defence.

## Tracing

Library code (`src/telemetry.ts`, `src/trace-hooks.ts`, and the spans in `harness.ts`, `ops/llm-ops.ts`, `ops/doc-ops.ts`)
builds LangSmith runs through the `langsmith` SDK's `RunTree`, and does nothing until `scripts/run-eval.ts` installs a
client through `src/telemetry-setup.ts`. It waits for pending runs before exit, on success and on error. `Span` in
`telemetry.ts` is the seam: callers start, annotate and end spans, and only that file touches `RunTree`.

One trace per job: `job` > `agent turn n` > (`agent model call`, `codemode script` > `tool <op>` > (`llm <op>`,
`sandbox <op>`)). The seams are `submit`/`wait` (job span, revision count, total cost), the Harness `GenerationTask` and
`ToolTask` hooks (turns, model calls, scripts), a wrapper over each op's `execute`, `callModel` (cache hit or miss,
tokens, cost), and `runOp` around `Sandbox.exec` (op, provider, exit code). Runs carry LangSmith's run types (`chain`,
`tool`, `llm`), `ls_provider` and `ls_model_name` so it prices tokens, and `autodoc.*` metadata (`doc_id`, `request_id`,
`scope_hash`, `target`, `revision`, `usd_cost`, `cache.hit`). Token counts are `usage_metadata` on model-call runs only,
so a backend does not count them twice. A failed run sets `error`.

Content is off by default: prompts, model output and scripts record only `*.size` and `*.sha` metadata.
`AUTODOC_TRACE_CONTENT` picks how much more a run records in `inputs.input` and `outputs.output` (job request and result,
model messages, script code, tool arguments and results) and in `error`:

- unset, `0` or `off`: none. The error is its name only.
- `masked`: structure without data. Object keys, array lengths, booleans and null stay; each string becomes
  `«str:<length>:<sha8>»` and each number `«num»`, so equal values match across runs but nothing is readable. An error reads
  `<ErrorName>: «str:<length>:<sha8>»`. Depth and node count are capped. Use this for production traces of private
  documents.
- `1` or `full`: raw values. When `AUTODOC_ENV` or `NODE_ENV` is `production`, `full` is downgraded to `masked` with a
  one-time stderr warning.
- anything else is treated as `masked`, with a one-time stderr warning.

The mode is read on every call. Token usage (`usage_metadata`) and metadata are not content and are never masked.
Credentials are never recorded.

Configuration: `LANGSMITH_API_KEY` enables tracing; `LANGSMITH_PROJECT` (default `autodoc-etl-eval`) and
`LANGSMITH_ENDPOINT` (the API base, for the EU or a self-hosted instance) tune it. `--trace` / `--no-trace` override.

Each run-eval invocation has an experiment id (`--experiment`, default `exp-<UTC time>-<hex>`). `JobRequest.labels` puts it
on the job run as metadata `experiment_id` and the tag `experiment_id:<id>`, so LangSmith filters a run's
traces by it; labels are not part of job identity. `JobHandle.traceId` is the job run's trace id (a UUID), written with the
experiment id to `<doc>.run.json`, copied by score.py into `report.json`, and shown in the review UI.

## Evals

The corpus comes first. `evals/synth/` generates synthetic ASC 946 fund statements across house styles, hierarchies,
number formats, lengths, and scanned variants, with ground truth in this repo's `HoldingsResult` shape. It scores row
precision and recall, field and numeric accuracy, provenance, completeness, and reconciliation, along with cost,
latency, turns, and scripts per document. Each score is broken down by variation dimension, since long-tail robustness
is the claim under test. Real reports with row-level labels come next.

## Open questions

- Gondolin rootfs contents: `pymupdf` and `pdfplumber` are small; `docling` pulls torch and may not fit a fast-boot
  image. Start without docling; add a heavier variant if table quality needs it.
- Gleaning and `llm_resolve` cost: measure on the corpus before making them defaults.
