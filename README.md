# autodoc_etl

Turns financial PDFs into structured JSON. An agent writes an extraction script for each document's layout and revises
it until the result passes validation.

```sh
npm ci
export AUTODOC_ANTHROPIC_API_KEY=...   # your key; the run costs money
node scripts/run-eval.ts --docs synth-14
```

Needs Node.js 23.6 or later, [uv](https://docs.astral.sh/uv/), and Python 3.

## Usage

Read the docs at **<https://swiftdiaries.github.io/autodoc_etl/>**:

- [Install](https://swiftdiaries.github.io/autodoc_etl/#install)
- [Run a sample document](https://swiftdiaries.github.io/autodoc_etl/#run-a-sample-document)
- [Extract your own PDF](https://swiftdiaries.github.io/autodoc_etl/#extract-your-own-pdf)
- [Choose what to extract](https://swiftdiaries.github.io/autodoc_etl/#choose-what-to-extract)
- [Read the result](https://swiftdiaries.github.io/autodoc_etl/#read-the-result)
- [How it works](https://swiftdiaries.github.io/autodoc_etl/design.html)

## Credits

The LLM operators are modeled on [DocETL](https://github.com/ucbepic/docetl) (Shankar et al., PVLDB 18(9), 2025,
[arXiv:2410.12189](https://arxiv.org/abs/2410.12189)). See the [full citation](https://swiftdiaries.github.io/autodoc_etl/#credits).
