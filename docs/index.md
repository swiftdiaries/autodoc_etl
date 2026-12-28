---
title: How to use autodoc_etl
---

# autodoc_etl

autodoc_etl turns financial PDFs into structured JSON. An agent looks at each document, writes an extraction script for
its layout, and revises the script until the result passes validation. Every number keeps the text as printed and the
page it came from.

This is a hobby project. It is not on npm, so you run it from a clone.

## Install

You need:

- Node.js 23.6 or later
- [uv](https://docs.astral.sh/uv/), which runs the Python PDF tools and installs their packages on first use
- Python 3, for the scorer
- An Anthropic API key

```sh
git clone https://github.com/swiftdiaries/autodoc_etl.git
cd autodoc_etl
npm ci
```

## Run a sample document

The repo includes synthetic fund reports with known answers. Run one:

```sh
export AUTODOC_ANTHROPIC_API_KEY=...   # your key
node scripts/run-eval.ts --docs synth-14
```

This calls the Claude API and costs money. The run prints the cost of each document. `--docs` matches a prefix of the
document id. **If you leave it out, every document in the corpus runs.**

Autodoc ignores the usual `ANTHROPIC_API_KEY` variable, so it never bills that key by accident.

The run writes these files to `evals/synth/pred/`:

| File | Contents |
|---|---|
| `<doc>.holdings.json` | The extracted result (the middle part is the target name) |
| `<doc>.run.json` | Cost, time, and number of model calls |
| `report.json` | Scores against the known answers |

To compare each PDF with its result in a browser, start the review page and open <http://127.0.0.1:8765/>:

```sh
uv run evals/synth/review/server.py
```

## Extract your own PDF

Save this as `extract.ts` in the root of the clone:

```ts
import { mkdir } from "node:fs/promises";
import { BACKGROUND_CONTEXT as context } from "@earendil-works/chord/context";
import { builtinModels } from "@earendil-works/pi-ai/providers/all";
import { openNodeSqliteStorage } from "@earendil-works/pi-durable/storage/sqlite/node";
import { autodocEnvAuthContext } from "./src/auth/env.ts";
import { openAutodoc } from "./src/harness.ts";
import { localProvider } from "./src/sandbox/local.ts";

await mkdir("work", { recursive: true });

const app = await openAutodoc(
  {
    storage: await openNodeSqliteStorage("work/my-docs.sqlite"),
    models: builtinModels({ authContext: autodocEnvAuthContext() }),
    sandboxes: [localProvider],
    defaultSandbox: "local",
    agentModel: { provider: "anthropic", modelId: "claude-sonnet-5-5" },
    extractModel: { provider: "anthropic", modelId: "claude-haiku-5-5" },
    workRoot: "work",
  },
  context,
);

try {
  const job = await app.submit(
    { pdfPath: "fund_q3.pdf", target: "holdings", requestId: "fund_q3" },
    context,
  );
  console.log(JSON.stringify(await job.wait(context), null, 2));
} finally {
  await app.close(context);
}
```

Then run it:

```sh
node extract.ts
```

`requestId` identifies the job. If you submit the same id again, you get the same job back, and a job that was
interrupted continues. Use a new id to extract a document again from the start.

**The `local` sandbox has no isolation.** The agent's Python runs on your machine as you. Use it only with PDFs you
trust. For other PDFs, use the Gondolin microVM sandbox, which needs an image you
[build yourself](https://github.com/swiftdiaries/autodoc_etl/blob/main/sandbox-image/README.md).

## Choose what to extract

Set `target` to one of these:

| Target | Extracts |
|---|---|
| `holdings` | The rows of a schedule of investments, with the printed totals |
| `fund_positions` | The rows of an investor's fund list: commitment, contributions, distributions, NAV, IRR |
| `fund_attrs` | Facts about the fund, as free-form keys. Nothing validates this target, so check the result yourself. |

If a PDF covers several funds, add `fund: "Name of the fund"`. For a feeder fund, add `lookThrough: true` to get the
master fund's holdings.

## Read the result

A `holdings` result looks like this:

```json
{
  "holdings": [
    {
      "company_name": "Example Co",
      "instrument_type": "Common stock",
      "fair_value": { "value": 1234000, "raw": "1,234" },
      "source": { "page": 5 }
    }
  ],
  "totals": {
    "soiPages": [5],
    "totalFairValue": { "value": 1234000, "raw": "1,234" }
  }
}
```

- `raw` is the text as printed. `value` is the number after units such as "(in thousands)" are applied.
- `source` is where the row was read. Pages count from 1.
- `soiPages` lists the pages that hold the schedule of investments.

If no result is accepted after three revisions, `job.wait` throws an error.

## Credits

The LLM operators (`llm_map`, `llm_filter`, `llm_reduce`, `llm_resolve`) are modeled on
[DocETL](https://github.com/ucbepic/docetl) from UC Berkeley's EPIC Data Lab. Gleaning, which asks the model again for
what it missed, and entity resolution both come from there. autodoc_etl is a separate project and does not include or
run DocETL. If you use these ideas in research, cite the DocETL paper ([arXiv](https://arxiv.org/abs/2410.12189)):

```bibtex
@article{shankar2025docetl,
  title={DocETL: Agentic Query Rewriting and Evaluation for Complex Document Processing},
  author={Shankar, Shreya and Chambers, Tristan and Shah, Tarak and Parameswaran, Aditya G and Wu, Eugene},
  journal={Proceedings of the VLDB Endowment},
  volume={18}, number={9}, pages={3035--3048}, year={2025}
}
```

## More

- [Design](design.md): how it works and why
- [Sample documents and scoring](https://github.com/swiftdiaries/autodoc_etl/blob/main/evals/synth/README.md)
- [All `run-eval` options](https://github.com/swiftdiaries/autodoc_etl/blob/main/scripts/run-eval.ts)
