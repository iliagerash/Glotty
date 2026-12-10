"""Checks on the model providers: which Workers AI models exist, and whether a model answers the explainer."""

import time

import httpx

from glotty.ai.config import resolve_model
from glotty.config import env


def list_cloudflare_models() -> list[str]:
    """This account's Workers AI text-generation models, one line each with their flags."""
    e = env()
    account, token = e.get("CLOUDFLARE_ACCOUNT_ID"), e.get("CLOUDFLARE_API_TOKEN")
    if not account or not token:
        raise RuntimeError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set")
    res = httpx.get(
        f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/models/search",
        params={"task": "Text Generation", "per_page": 200},
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
    )
    res.raise_for_status()
    lines = []
    for m in sorted(res.json()["result"], key=lambda m: m["name"]):
        props = {p["property_id"]: p["value"] for p in m.get("properties") or []}
        flags = [
            f"ctx={props['context_window']}" if props.get("context_window") else "",
            "tools" if props.get("function_calling") else "",
            "reasoning" if props.get("reasoning") else "",
            "beta" if props.get("beta") else "",
            f"deprecates={props['planned_deprecation_date']}" if props.get("planned_deprecation_date") else "",
        ]
        flags = [f for f in flags if f]
        lines.append(f"cloudflare:{m['name']}{f'  ({", ".join(flags)})' if flags else ''}")
    return lines


async def ping(models: list[str]) -> bool:
    """One explainer call per model (a tier or a ref); prints the result or the error. True if all answered."""
    from glotty.explain import ErrorToExplain, explain

    sample = ErrorToExplain(
        "es", "pret_imp", "Cuéntame qué hacías los veranos cuando eras niño.",
        "Cuando era niño, todos los veranos fui a la playa con mi familia.", "fui", "iba",
    )  # fmt: skip
    ok = True
    for model in models:
        ref = resolve_model(model).ref
        started = time.monotonic()
        try:
            e = await explain(sample, model)
            print(f"{ref}: {e.diagnosis_code} in {time.monotonic() - started:.1f}s; {e.explanation}")
        except Exception as err:  # noqa: BLE001 - a smoke test reports every model
            ok = False
            print(f"{ref}: FAILED after {time.monotonic() - started:.1f}s: {type(err).__name__}: {str(err)[:300]}")
    return ok
