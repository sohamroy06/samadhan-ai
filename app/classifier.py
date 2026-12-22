"""
classifier.py - Stage 1. Complaint/remark pair -> status and relevance, using an ensemble of fine-tuned
roberta-base models exported as int8 ONNX. CPU only. No PyTorch needed at serving time.

Model folder layout (copied from the Colab export):
    config.json                  model labels, input mode, max length and output settings
    seed0/ seed1/ seed2/         each: model_int8.onnx + tokenizer.json
    metadata.json                optional {"model_version": "..."}
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

LABELS = ["Completed", "In Progress", "Referred", "Unclear"]


def _softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(x, -80, 80)))


class StatusClassifier:
    def __init__(self, model_dir: Path, n_models: int | None = None, threads: int = 0, batch_size: int = 16):
        model_dir = Path(model_dir)
        cfg_file = model_dir / "config.json"
        if not cfg_file.exists():
            raise FileNotFoundError(
                f"No model found at {model_dir}. Copy the exported model folder there "
                "(config.json + seed0/ seed1/ seed2/)."
            )
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.labels: list[str] = cfg["labels"]
        if set(self.labels) != set(LABELS):
            raise ValueError(f"Model labels {self.labels} do not match expected {LABELS}.")
        self.max_len = int(cfg.get("max_len", 256))
        self.batch_size = batch_size
        self.input_mode = cfg.get("input_mode", "single")
        if self.input_mode not in ("single", "pair"):
            raise ValueError(f"Unsupported model input_mode: {self.input_mode!r}.")
        clip = cfg.get("clip", {})
        self.clip_grievance = int(clip.get("grievance", 700))
        self.clip_remark = int(clip.get("remark", 1200))
        self.relevance_threshold = (float(cfg["relevance_threshold"])
                                    if "relevance_threshold" in cfg else None)

        seeds = sorted(p.parent for p in model_dir.glob("seed*/model_int8.onnx"))
        if n_models:
            seeds = seeds[:n_models]
        if not seeds:
            raise FileNotFoundError(f"No seed*/model_int8.onnx found under {model_dir}.")

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.sessions = [ort.InferenceSession(str(d / "model_int8.onnx"), opts, providers=["CPUExecutionProvider"])
                         for d in seeds]
        configured_outputs = cfg.get("outputs", [])
        output_names = [output.name for output in self.sessions[0].get_outputs()]
        for session in self.sessions:
            session_output_names = [output.name for output in session.get_outputs()]
            if session_output_names != output_names:
                raise ValueError(f"Ensemble models expose inconsistent outputs: {session_output_names}.")
            output_count = len(output_names)
            expected = 2 if self.input_mode == "pair" else 1
            if output_count != expected:
                raise ValueError(
                    f"{self.input_mode!r} model must expose {expected} output(s), found {output_count}."
                )
            if self.input_mode == "pair":
                if len(configured_outputs) != 2 or any(name not in output_names for name in configured_outputs):
                    raise ValueError(
                        f"Pair model outputs {output_names} do not match configured outputs {configured_outputs}."
                    )
        self.status_output_index = (output_names.index(configured_outputs[0])
                                    if self.input_mode == "pair" else 0)
        self.relevance_output_index = (output_names.index(configured_outputs[1])
                                       if self.input_mode == "pair" else None)

        self.tokenizer = Tokenizer.from_file(str(seeds[0] / "tokenizer.json"))
        pad = next((t for t in ("<pad>", "[PAD]") if self.tokenizer.token_to_id(t) is not None), None)
        if pad is None:
            raise ValueError("Tokenizer has no <pad> / [PAD] token.")
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id(pad), pad_token=pad)
        self.tokenizer.enable_truncation(max_length=self.max_len)

        meta = model_dir / "metadata.json"
        self.version = (json.loads(meta.read_text(encoding="utf-8")).get("model_version", "unknown")
                        if meta.exists() else cfg.get(
                            "model_version", f"{cfg.get('base_model', 'model')}-int8-x{len(self.sessions)}"))
        self.base_model = cfg.get("base_model", "unknown")

    def info(self) -> dict:
        return {"version": self.version, "base_model": self.base_model, "ensemble_size": len(self.sessions),
                "labels": self.labels, "max_len": self.max_len, "input_mode": self.input_mode,
                "relevance_threshold": self.relevance_threshold}

    def classify(self, texts: list[str], complaint_text: str | None = None) -> list[dict]:
        """Classify remarks, optionally pairing each with the grievance for relevance scoring."""
        out: list[dict] = []
        for i in range(0, len(texts), self.batch_size):
            remarks = [text[:self.clip_remark] for text in texts[i:i + self.batch_size]]
            if self.input_mode == "pair":
                grievance = (complaint_text or "")[:self.clip_grievance]
                enc = self.tokenizer.encode_batch([(grievance, text) for text in remarks])
            else:
                enc = self.tokenizer.encode_batch(remarks)
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            outputs = [s.run(None, feed) for s in self.sessions]
            probs = np.mean([_softmax(result[self.status_output_index]) for result in outputs], axis=0)
            relevance = (np.mean([_sigmoid(result[self.relevance_output_index].reshape(-1)) for result in outputs], axis=0)
                         if self.input_mode == "pair" else [None] * len(probs))
            if complaint_text is None or not complaint_text.strip():
                relevance = [None] * len(probs)
            for p, rel in zip(probs, relevance):
                k = int(p.argmax())
                out.append({"status": self.labels[k], "probability": float(p[k]),
                            "probs": {lab: round(float(v), 4) for lab, v in zip(self.labels, p)},
                            "relevance_probability": round(float(rel), 4) if rel is not None else None})
        return out

    def benchmark(self, text: str = "The cleaning of the park has been completed.",
                  complaint_text: str | None = None, n: int = 10) -> float:
        """Average milliseconds for one single-remark call (after one warm-up call)."""
        self.classify([text], complaint_text=complaint_text)
        t0 = time.perf_counter()
        for _ in range(n):
            self.classify([text], complaint_text=complaint_text)
        return (time.perf_counter() - t0) / n * 1000
