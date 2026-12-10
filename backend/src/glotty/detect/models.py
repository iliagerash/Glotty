"""
Native-language models that score a text: how likely a native writer is to
have written it. The detector compares a learner's text with the same text
with one form swapped (glotty.detect.pairs). Ported from tools/lm-score/score.py,
whose scores the frozen rule was set on.
"""

import re
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ModelRef:
    kind: Literal["causal", "mlm"]
    # Hugging Face model id and the exact revision (commit) the rule was measured with.
    name: str
    revision: str

    @property
    def slug(self) -> str:
        """The name tools/lm-score used for this model's score cache, e.g. causal_Qwen_Qwen2.5_1.5B."""
        return re.sub(r"[^A-Za-z0-9.]+", "_", f"{self.kind}:{self.name}").strip("_")


def pick_device(want: str = "auto") -> str:
    import torch

    if want != "auto":
        return want
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _dtype(torch, name: str, device: str):
    if name == "auto":
        return torch.float16 if device in ("cuda", "mps") else torch.float32
    return getattr(torch, name)


class Causal:
    """log P(text) as the sum of next-token log-probabilities, from a document start."""

    def __init__(self, ref: ModelRef, device: str = "cpu", dtype: str = "auto"):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch, self.device = torch, device
        self.tok = AutoTokenizer.from_pretrained(ref.name, revision=ref.revision)
        self.model = (
            AutoModelForCausalLM.from_pretrained(ref.name, revision=ref.revision, dtype=_dtype(torch, dtype, device))
            .to(device)
            .eval()
        )
        # Start every text with a document boundary, so its first word is scored too.
        self.start = self.tok.bos_token_id if self.tok.bos_token_id is not None else self.tok.eos_token_id

    def score(self, texts: list[str]) -> list[float]:
        torch = self.torch
        ids = [[self.start] + self.tok(t, add_special_tokens=False)["input_ids"] for t in texts]
        n = max(len(x) for x in ids)
        pad = self.tok.pad_token_id if self.tok.pad_token_id is not None else self.start
        input_ids = torch.tensor([x + [pad] * (n - len(x)) for x in ids], device=self.device)
        mask = torch.tensor([[1] * len(x) + [0] * (n - len(x)) for x in ids], device=self.device)
        with torch.no_grad():
            logits = self.model(input_ids=input_ids, attention_mask=mask).logits[:, :-1].float()
        logp = torch.log_softmax(logits, dim=-1).gather(-1, input_ids[:, 1:].unsqueeze(-1)).squeeze(-1)
        return (logp * mask[:, 1:]).sum(dim=1).tolist()


class MLM:
    """
    Pseudo-log-likelihood: the sum over tokens of log P(token | the rest), each
    masked in turn, one text at a time as tools/lm-score did. `cross_text=True`
    puts the masked copies of every text in a call into shared forward passes
    (padded, with an attention mask): the same scores (within 2e-5 nats) and
    2.9x faster on the Mac's CPU, but 7% slower on the server's 16 vCPUs
    (`glotty detector speed`, 2026-10-24: 7.38 against 6.88 s per response), so
    it is off by default.
    """

    def __init__(
        self, ref: ModelRef, device: str = "cpu", dtype: str = "auto", batch: int = 256, cross_text: bool = False
    ):
        import torch
        from transformers import AutoModelForMaskedLM, AutoTokenizer

        self.torch, self.device, self.batch, self.cross_text = torch, device, batch, cross_text
        self.tok = AutoTokenizer.from_pretrained(ref.name, revision=ref.revision)
        self.model = (
            AutoModelForMaskedLM.from_pretrained(ref.name, revision=ref.revision, dtype=_dtype(torch, dtype, device))
            .to(device)
            .eval()
        )

    def _ids(self, text: str):
        return self.tok(text, return_tensors="pt", truncation=True, max_length=512)["input_ids"][0]

    def score_one(self, text: str) -> float:
        torch = self.torch
        ids = self._ids(text)
        special = set(self.tok.all_special_ids)
        positions = [i for i in range(len(ids)) if ids[i].item() not in special]
        total = 0.0
        for start in range(0, len(positions), 64):
            chunk = positions[start : start + 64]
            masked = ids.repeat(len(chunk), 1)
            for row, pos in enumerate(chunk):
                masked[row, pos] = self.tok.mask_token_id
            with torch.no_grad():
                logits = self.model(input_ids=masked.to(self.device)).logits.float()
            logp = torch.log_softmax(logits[torch.arange(len(chunk)), chunk], dim=-1)
            total += logp[torch.arange(len(chunk)), ids[chunk].to(self.device)].sum().item()
        return total

    def score(self, texts: list[str]) -> list[float]:
        if not self.cross_text:
            return [self.score_one(t) for t in texts]
        torch = self.torch
        special = set(self.tok.all_special_ids)
        encoded = [self._ids(t) for t in texts]
        # One row per (text, masked position).
        rows = [(k, i) for k, ids in enumerate(encoded) for i in range(len(ids)) if ids[i].item() not in special]
        totals = [0.0] * len(texts)
        pad = self.tok.pad_token_id
        for start in range(0, len(rows), self.batch):
            chunk = rows[start : start + self.batch]
            width = max(len(encoded[k]) for k, _ in chunk)
            input_ids = torch.full((len(chunk), width), pad, dtype=torch.long)
            mask = torch.zeros((len(chunk), width), dtype=torch.long)
            for r, (k, i) in enumerate(chunk):
                n = len(encoded[k])
                input_ids[r, :n] = encoded[k]
                input_ids[r, i] = self.tok.mask_token_id
                mask[r, :n] = 1
            positions = torch.tensor([i for _, i in chunk])
            targets = torch.tensor([encoded[k][i].item() for k, i in chunk])
            with torch.no_grad():
                logits = self.model(input_ids=input_ids.to(self.device), attention_mask=mask.to(self.device)).logits
            logp = torch.log_softmax(logits[torch.arange(len(chunk)), positions.to(self.device)].float(), dim=-1)
            picked = logp[torch.arange(len(chunk)), targets.to(self.device)].tolist()
            for (k, _), v in zip(chunk, picked, strict=True):
                totals[k] += v
        return totals


def load_scorer(ref: ModelRef, device: str = "cpu", dtype: str = "auto") -> Causal | MLM:
    return Causal(ref, device, dtype) if ref.kind == "causal" else MLM(ref, device, dtype)
