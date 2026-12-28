# autodoc_etl

Turns financial PDFs into structured JSON. An agent writes an extraction script for each document's layout and revises
it until the result passes validation.

```sh
npm ci
export AUTODOC_ANTHROPIC_API_KEY=...   # your key; the run costs money
node scripts/run-eval.ts --docs synth-14
```

Needs Node.js 23.6 or later, [uv](https://docs.astral.sh/uv/), and Python 3.

See [how to use it](docs/index.md) and [how it works](docs/design.md).

## Credits

The LLM operators are modeled on [DocETL](https://github.com/ucbepic/docetl) (Shankar et al., PVLDB 18(9), 2025,
[arXiv:2410.12189](https://arxiv.org/abs/2410.12189)). See the [full citation](docs/index.md#credits).
