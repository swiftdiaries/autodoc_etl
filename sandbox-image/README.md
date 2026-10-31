# Sandbox image

Guest image for the doc ops: Alpine with python3, pymupdf and pdfplumber, and `ops/*.py` at `/opt/autodoc`. The TS
doc ops run `python3 /opt/autodoc/<op>.py '<json args>'` with the job workspace mounted at `/workspace` as the cwd.

## Ops

| op | args | writes | prints |
|---|---|---|---|
| `inspect_pdf.py` | `{}` | `artifacts/profile.json`, `artifacts/page-<n>.txt`, `artifacts/table-<n>-<i>.json` | `DocProfile` |
| `render_page.py` | `{"page": n, "dpi"?: 150}` | `artifacts/image-<n>.png` | `"image:<n>"` |
| `py.py` | `{"job": "artifacts/py-<id>.json"}` (the host writes `{code, items}` there, refs resolved) | nothing | `RESULT` as JSON |

`autodoc_ops.py` holds the shared helpers (unit detection, numeric-cell test, artifact paths) and must sit beside the
ops. Each op declares its dependencies inline (PEP 723), which is how the local provider runs them: it rewrites
`python3 /opt/autodoc/<op>.py` to `uv run --quiet --script sandbox-image/ops/<op>.py`, so a host needs only `uv`.
`peek` has no Python side; the host reads the artifacts directly.

## Building the Gondolin image

Gondolin 0.14 builds images from a JSON config inside a container (docker or podman on macOS). The `rootfs` option of
`VM.create` is a mount mode, not an image; the image goes in `sandbox.imagePath`, which `gondolinProvider({ imagePath })`
sets.

    npx gondolin build --init-config > sandbox-image/build-config.json

Edit `alpine.rootfsPackages` to `["python3", "py3-pip", "py3-pymupdf"]` and add a post-install step that installs
`pdfplumber` (`pip install --break-system-packages pdfplumber`) and copies `ops/` to `/opt/autodoc`; the generated
config documents the hook field names for the installed version. Then:

    npx gondolin build --config sandbox-image/build-config.json --tag autodoc:latest
    node scripts/run-eval.ts --docs synth-01 --sandbox gondolin --image autodoc:latest

Images are cached under `~/.cache/gondolin/images/`. The first boot of the default `alpine-base:latest` image downloads
about 200MB from GitHub (the registry at `raw.githubusercontent.com/earendil-works/gondolin`); that image has no
python3, so the doc ops need the custom one above. On macOS the krun runner in
`@earendil-works/gondolin-krun-runner-darwin-arm64` is signed with the hypervisor entitlement; select it with
`GONDOLIN_VMM=krun` or `gondolinProvider({ vmm: "krun" })`.
