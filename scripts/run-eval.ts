/**
 * Run corpus documents through autodoc and score them.
 *
 *   node scripts/run-eval.ts --docs synth-01 [--docs cn-02] [options]
 *
 * Options (defaults in brackets):
 *   --docs <prefix>          ground-truth case id prefix (evals/synth/gt/<id>.json); repeatable; [every case]
 *   --agent-model <p/m>      [anthropic/claude-sonnet-5-5]
 *   --extract-model <p/m>    [anthropic/claude-haiku-5-5]
 *   --auth env|pi|wif        AUTODOC_ANTHROPIC_API_KEY (generic ANTHROPIC_* variables are ignored), pi's auth store, or
 *                            Anthropic workload identity federation [env]. wif reads ANTHROPIC_FEDERATION_RULE_ID,
 *                            ANTHROPIC_ORGANIZATION_ID, ANTHROPIC_IDENTITY_TOKEN_FILE, and optionally
 *                            ANTHROPIC_SERVICE_ACCOUNT_ID and ANTHROPIC_WORKSPACE_ID, and ignores API keys.
 *   --sandbox local|gondolin [local]
 *   --image <ref>            Gondolin image ref or asset dir
 *   --work <dir>             [work]; the SQLite session lives at <work>/autodoc.sqlite
 *   --pred <dir>             [evals/synth/pred]
 *   --max-revisions <n>      [3]
 *   --concurrency <n>        model requests in flight per LLM op [4]
 *   --parallel <n>           documents in flight [1]
 *   --trace / --no-trace     Runs traced to LangSmith through its SDK. Default: on when LANGSMITH_API_KEY is set.
 *                            LANGSMITH_PROJECT [autodoc-etl-eval], LANGSMITH_ENDPOINT, and AUTODOC_TRACE_CONTENT
 *                            tune it: off [default] records no prompts or outputs, masked records structure with strings
 *                            and numbers replaced by hashed placeholders, 1/full records document text (masked in production).
 *   --no-score               skip score.py
 *   --experiment <id>        experiment id tagged on every trace and written to each run.json [exp-<utc time>-<hex>]
 */
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { parseArgs } from "node:util";
import { join, resolve } from "node:path";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import { builtinModels } from "@earendil-works/pi-ai/providers/all";
import { openNodeSqliteStorage } from "@earendil-works/pi-durable/storage/sqlite/node";
import { autodocEnvAuthContext } from "../src/auth/env.ts";
import { piAuthStore } from "../src/auth/pi-auth.ts";
import { wifAuthContext } from "../src/auth/wif.ts";
import { makeTask, type Target } from "../src/domain.ts";
import { type Autodoc, type JobStats, jobDirName, openAutodoc } from "../src/harness.ts";
import { pool } from "../src/ops/llm-ops.ts";
import { traceCounts } from "../src/ops/workspace.ts";
import { gondolinProvider } from "../src/sandbox/gondolin.ts";
import { localProvider } from "../src/sandbox/local.ts";
import { resolveTraceConfig, startTracing } from "../src/telemetry-setup.ts";

const ROOT = new URL("../", import.meta.url);
const CORPUS = resolve(ROOT.pathname, "evals/synth/corpus");
const GT = resolve(ROOT.pathname, "evals/synth/gt");

const { values } = parseArgs({
	options: {
		docs: { type: "string", multiple: true, default: [] },
		"agent-model": { type: "string", default: "anthropic/claude-sonnet-5-5" },
		"extract-model": { type: "string", default: "anthropic/claude-haiku-5-5" },
		auth: { type: "string", default: "env" },
		sandbox: { type: "string", default: "local" },
		image: { type: "string" },
		work: { type: "string", default: "work" },
		pred: { type: "string", default: "evals/synth/pred" },
		"max-revisions": { type: "string", default: "3" },
		concurrency: { type: "string", default: "4" },
		parallel: { type: "string", default: "1" },
		"no-score": { type: "boolean", default: false },
		trace: { type: "boolean" },
		"no-trace": { type: "boolean" },
		experiment: { type: "string" },
	},
});

function modelRef(spec: string): { provider: string; modelId: string } {
	const slash = spec.indexOf("/");
	if (slash === -1) throw new Error(`model must be provider/id, got ${spec}`);
	return { provider: spec.slice(0, slash), modelId: spec.slice(slash + 1) };
}

type RunRecord = JobStats & { latencyMs: number; error?: string };

interface Case {
	id: string;
	pdf: string;
	target: Target;
	fund?: string;
	lookThrough?: boolean;
}

/** A ground-truth file names its PDF and, when the task is not plain holdings, the target and fund to extract. */
async function readCase(file: string): Promise<Case> {
	const { meta } = JSON.parse(await readFile(join(GT, file), "utf8")) as {
		meta: { pdf: string; task?: { target: Target; fund?: string; look_through?: boolean } };
	};
	const { target = "holdings", fund, look_through: lookThrough } = meta.task ?? {};
	return { id: file.replace(/\.json$/, ""), pdf: join(CORPUS, meta.pdf), target, ...(fund === undefined ? {} : { fund }), ...(lookThrough === undefined ? {} : { lookThrough }) };
}

/** Tags every trace of this run and lands in each run.json, so predictions, scores and traces join on it. */
const EXPERIMENT = values.experiment ?? `exp-${new Date().toISOString().replace(/[-:]/g, "").replace(/\..*/, "")}-${randomBytes(2).toString("hex")}`;

async function runOne(app: Autodoc, doc: Case, pred: string, work: string, scope: string): Promise<RunRecord> {
	const { id } = doc;
	const context = BACKGROUND_CONTEXT;
	const started = Date.now();
	const job = await app.submit({ pdfPath: doc.pdf, target: doc.target, fund: doc.fund, lookThrough: doc.lookThrough, requestId: id, scope, labels: { experiment_id: EXPERIMENT } }, context);
	let error: string | undefined;
	try {
		const result = await job.wait(context);
		await writeFile(join(pred, `${id}.${doc.target}.json`), JSON.stringify(result, null, 1));
	} catch (caught) {
		error = caught instanceof Error ? caught.message : String(caught);
	}
	const stats = await job.stats(context);
	const trace = await readFile(join(work, jobDirName(scope, id, makeTask(doc)), "artifacts", "trace.jsonl"), "utf8").catch(() => "");
	const calls = traceCounts(trace.split("\n").filter((line) => line !== "").map((line) => JSON.parse(line) as { item: unknown; cached: boolean }));
	const record: RunRecord = { ...stats, latencyMs: Date.now() - started, ...(error === undefined ? {} : { error }) };
	await writeFile(join(pred, `${id}.run.json`), JSON.stringify({ experiment_id: EXPERIMENT, ...(job.traceId === undefined ? {} : { trace_id: job.traceId }), usd_cost: stats.usdCost, latency_ms: record.latencyMs, turns: stats.turns, scripts: stats.scripts, paid_calls: calls.paidCalls, cache_hits: calls.cacheHits, rereads: calls.rereads, ...(error === undefined ? {} : { error }) }, null, 1));
	console.log(`${id}: ${error === undefined ? "accepted" : `FAILED ${error}`} in ${(record.latencyMs / 1000).toFixed(0)}s, ${stats.turns} turns, ${stats.scripts} scripts, ${calls.paidCalls} paid calls (${calls.rereads} rereads), $${stats.usdCost.toFixed(4)}`);
	return record;
}

async function main(): Promise<void> {
	const traceFlag = values.trace === true ? true : values["no-trace"] === true ? false : undefined;
	const tracing = startTracing(resolveTraceConfig(process.env, traceFlag));
	try {
		await run();
	} finally {
		await tracing.shutdown().catch((error: unknown) => console.error(`trace export failed: ${error instanceof Error ? error.message : error}`));
	}
}

async function run(): Promise<void> {
	const agentModel = modelRef(values["agent-model"]);
	const extractModel = modelRef(values["extract-model"]);
	if (values.auth !== "env" && values.auth !== "pi" && values.auth !== "wif") throw new Error(`--auth must be env, pi or wif, got ${values.auth}`);
	const models = builtinModels(values.auth === "pi" ? { credentials: piAuthStore() } : values.auth === "wif" ? { authContext: wifAuthContext() } : { authContext: autodocEnvAuthContext() });
	for (const ref of [agentModel, extractModel]) {
		if (models.getModel(ref.provider, ref.modelId) === undefined) throw new Error(`unknown model ${ref.provider}/${ref.modelId}`);
	}
	const available = await models.getAvailable(undefined, { signal: undefined });
	if (!available.some((model) => model.provider === agentModel.provider)) {
		throw new Error(`no credentials for provider ${agentModel.provider} (auth=${values.auth}); set AUTODOC_ANTHROPIC_API_KEY, pass --auth pi, or pass --auth wif with the ANTHROPIC_FEDERATION_RULE_ID, ANTHROPIC_ORGANIZATION_ID and ANTHROPIC_IDENTITY_TOKEN_FILE variables`);
	}

	const prefixes = values.docs;
	const files = (await readdir(GT)).filter((name) => name.endsWith(".json") && (prefixes.length === 0 || prefixes.some((prefix) => name.startsWith(prefix)))).sort();
	if (files.length === 0) throw new Error(`no ground-truth cases match ${prefixes.join(", ")}`);
	const docs = await Promise.all(files.map(readCase));

	const work = resolve(values.work);
	const pred = resolve(values.pred);
	await mkdir(work, { recursive: true });
	await mkdir(pred, { recursive: true });

	const sandboxes = values.sandbox === "gondolin" ? [gondolinProvider(values.image === undefined ? {} : { imagePath: values.image })] : [localProvider];
	const app = await openAutodoc(
		{
			storage: await openNodeSqliteStorage(join(work, "autodoc.sqlite")),
			models,
			sandboxes,
			defaultSandbox: values.sandbox,
			agentModel,
			extractModel,
			workRoot: work,
			maxRevisions: Number(values["max-revisions"]),
			concurrency: Number(values.concurrency),
		},
		BACKGROUND_CONTEXT,
	);
	try {
		const records = await pool(docs, Number(values.parallel), (doc) => runOne(app, doc, pred, work, "synth"));
		const failed = records.filter((record) => record.error !== undefined).length;
		console.log(`${EXPERIMENT}: ${docs.length} docs, ${failed} failed, $${records.reduce((sum, record) => sum + record.usdCost, 0).toFixed(4)} total`);
	} finally {
		await app.close(BACKGROUND_CONTEXT);
	}

	if (!values["no-score"]) {
		const score = spawnSync("python3", [resolve(ROOT.pathname, "evals/synth/score.py"), "--gt", GT, "--pred", pred, "--out", join(pred, "report.json")], { stdio: "inherit" });
		if (score.status !== 0) throw new Error(`score.py exited ${score.status}`);
	}
}

main().catch((error: unknown) => {
	// SessionFailed and friends carry the real failure in `cause`; print the chain, not just the wrapper.
	for (let link: unknown = error; link !== undefined; link = link instanceof Error ? link.cause : undefined) {
		console.error(link instanceof Error ? `${link.name}: ${link.message}` : link);
	}
	process.exit(1);
});
