"""
Turns a training checkpoint from the Kaggle notebook (notebooks/train_evaluator_lora.ipynb)
into the adapter Cloudflare Workers AI takes: adapter_config.json + adapter_model.safetensors,
weights in float16 (half the size of the float32 checkpoint), model_type set for the base.

    pip install -r tools/lora/requirements.txt
    python tools/lora/export_adapter.py --checkpoint ~/Downloads/checkpoint-171 --out adapter

Then: npx wrangler ai finetune create @cf/qwen/qwen2.5-coder-32b-instruct <name> ./adapter
"""
import argparse
import json
import os
import shutil

import numpy as np
from safetensors.numpy import load_file, save_file

# Cloudflare's limits for LoRA adapters on Workers AI.
MAX_RANK, MAX_MB = 32, 300


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoint", required=True, help="checkpoint-N folder (or a saved adapter folder)")
    ap.add_argument("--out", default="adapter")
    ap.add_argument("--model-type", default="qwen2")
    ap.add_argument("--base", default="Qwen/Qwen2.5-Coder-32B-Instruct")
    args = ap.parse_args()

    src_w = os.path.join(args.checkpoint, "adapter_model.safetensors")
    src_c = os.path.join(args.checkpoint, "adapter_config.json")
    for f in (src_w, src_c):
        if not os.path.exists(f):
            raise SystemExit(f"missing {f}")
    os.makedirs(args.out, exist_ok=True)

    weights = load_file(src_w)
    dtypes = sorted({str(v.dtype) for v in weights.values()})
    half = {k: (v.astype(np.float16) if v.dtype == np.float32 else v) for k, v in weights.items()}
    bad = [k for k, v in half.items() if not np.isfinite(v.astype(np.float32)).all()]
    if bad:
        raise SystemExit(f"{len(bad)} tensors have inf/nan after float16 conversion, e.g. {bad[0]}")
    out_w = os.path.join(args.out, "adapter_model.safetensors")
    save_file(half, out_w, metadata={"format": "pt"})

    cfg = json.load(open(src_c))
    cfg["model_type"] = args.model_type
    cfg["base_model_name_or_path"] = args.base
    json.dump(cfg, open(os.path.join(args.out, "adapter_config.json"), "w"), indent=2)
    readme = os.path.join(args.checkpoint, "README.md")
    if os.path.exists(readme):
        shutil.copy(readme, args.out)

    mb = os.path.getsize(out_w) / 1e6
    print(f"{len(weights)} tensors ({', '.join(dtypes)} -> float16), {sum(v.size for v in weights.values()):,} parameters")
    print(f"rank {cfg.get('r')}, alpha {cfg.get('lora_alpha')}, targets {sorted(cfg.get('target_modules') or [])}")
    print(f"{out_w}: {mb:.1f} MB; model_type {cfg['model_type']}, base {cfg['base_model_name_or_path']}")
    if (cfg.get("r") or 0) > MAX_RANK or mb > MAX_MB:
        raise SystemExit(f"over Cloudflare's limits (rank <= {MAX_RANK}, <= {MAX_MB} MB)")
    print("within Cloudflare's limits")


if __name__ == "__main__":
    main()
