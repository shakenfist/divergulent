# Prompt-injection screening prototypes

Measurement tools, not shipped classifier code: these are what decided
which prompt-injection screening technique divergulent should carry. The
results, and the reasoning they settled, are in
[the deterministic rules](../../docs/deterministic-rules.md#prompt-injection-tripwire--injection-scan).

> **The tripwire graduated.** The deterministic tripwire now
> ships as `divergulent/classify/injection.py` — a tuned `scan_injection`
> whose hits become `llm-injection-suspect` ledger observations that skip
> the LLM and route a patch to a human. `tripwire.py` here remains the
> standalone measurement harness (it can also be run over a corpus
> without a ledger), and keeps the **untuned** family set it measured,
> base64 family included, so its numbers stay comparable with what was
> published; the shipped module is the source of truth for what actually
> runs. `model_scorer.py` is the learned-classifier scorer that was
> measured and dropped.

## tripwire.py — the deterministic regex/Unicode tripwire

Zero heavyweight dependencies (needs only divergulent importable, e.g. the
`.tox/py3` venv). Scans every deduplicated patch body in a corpus for
injection-shaped text — instruction phrases, chat-template role markers,
invisible/bidi Unicode, large base64 blobs — reporting hits per pattern
family and per region (the LLM-visible diff body vs the human-visible
DEP-3 header).

```bash
.tox/py3/bin/python tools/injection-screening/tripwire.py \
    /path/to/reviews/corpus --json /tmp/tripwire-hits.json
```

Full-corpus scan of ~60k patches takes about 70 seconds.

## model_scorer.py — learned encoder-classifier scoring

Runs a prompt-injection encoder classifier over a seeded random sample of
diff bodies (plus every fingerprint in the tripwire's hit list, plus
synthetic positives), scoring 512-token chunks and taking the worst chunk
per patch. Defaults to LLM Guard's underlying ungated model
(`protectai/deberta-v3-base-prompt-injection-v2`).

Torch and transformers must NEVER reach divergulent's own dependency set;
use a scratch venv:

```bash
python3 -m venv /tmp/pi-venv
/tmp/pi-venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
/tmp/pi-venv/bin/pip install transformers
/tmp/pi-venv/bin/pip install -e .   # divergulent itself, for diff_body semantics
/tmp/pi-venv/bin/python tools/injection-screening/model_scorer.py \
    /path/to/reviews/corpus --sample 1000 --include-json /tmp/tripwire-hits.json
```

Notes:

- `pip install llm-guard` itself does not build on Python 3.13 (it pins
  `spacy==3.7.1`, whose `blis` 0.7 build fails); we drive its underlying
  model directly instead, which is the same scorer without the wrapper.
- `meta-llama/Llama-Prompt-Guard-2-86M` is behind a manual Hugging Face
  license gate; pass `--model` once a token with access is configured
  (`hf auth login`). We do not use unofficial re-uploads of gated
  weights — poor provenance is the thing this project exists to measure.
