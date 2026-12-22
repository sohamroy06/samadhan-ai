"""Builds a tiny stand-in ONNX model + tokenizer so the tests can run without the real model.
The stand-in's predictions are meaningless. It exercises loading, tokenising, batching, the ensemble,
the rule layer and the API only. Never use it for a demo."""
import json
import os

import numpy as np
import onnx
from onnx import TensorProto as T, helper, numpy_helper
from tokenizers import ByteLevelBPETokenizer, processors


def build(root, pair=False) -> None:
    os.makedirs(root, exist_ok=True)
    tk = ByteLevelBPETokenizer()
    tk.train_from_iterator(["the work has been completed", "letter issued for compliance",
                            "forwarded to the corporation", "complaint resolved report attached"] * 50,
                           vocab_size=300, special_tokens=["<s>", "<pad>", "</s>", "<unk>", "<mask>"])
    tk._tokenizer.post_processor = processors.RobertaProcessing(("</s>", tk.token_to_id("</s>")), ("<s>", tk.token_to_id("<s>")))

    def model(seed):
        W = np.random.default_rng(seed).normal(size=(2, 4)).astype(np.float32) * 0.002
        ins = [helper.make_tensor_value_info(n, T.INT64, ["b", "s"]) for n in ("input_ids", "attention_mask")]
        out = helper.make_tensor_value_info("logits", T.FLOAT, ["b", 4])
        nodes = [helper.make_node("Cast", ["input_ids"], ["a"], to=T.FLOAT), helper.make_node("Cast", ["attention_mask"], ["m"], to=T.FLOAT),
                 helper.make_node("ReduceSum", ["a", "ax"], ["s1"], keepdims=1), helper.make_node("ReduceSum", ["m", "ax"], ["s2"], keepdims=1),
                 helper.make_node("Concat", ["s1", "s2"], ["c"], axis=1), helper.make_node("MatMul", ["c", "W"], ["logits"])]
        outputs = [out]
        if pair:
            nodes.append(helper.make_node("Identity", ["logits"], ["status_logits"]))
            outputs = [helper.make_tensor_value_info("status_logits", T.FLOAT, ["b", 4])]
            relevance = helper.make_tensor_value_info("relevance_logit", T.FLOAT, ["b", 1])
            nodes.append(helper.make_node("Identity", ["s2"], ["relevance_logit"]))
            outputs.append(relevance)
        g = helper.make_graph(nodes, "fake", ins, outputs,
                              [numpy_helper.from_array(np.array([1], dtype=np.int64), "ax"),
                               numpy_helper.from_array(W, "W")])
        m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)]); m.ir_version = 8
        onnx.checker.check_model(m); return m

    for s in range(3):
        d = os.path.join(root, f"seed{s}"); os.makedirs(d, exist_ok=True)
        onnx.save(model(s), os.path.join(d, "model_int8.onnx")); tk._tokenizer.save(os.path.join(d, "tokenizer.json"))
    cfg = {"labels": ["Completed", "In Progress", "Referred", "Unclear"], "base_model": "fake-standin", "max_len": 256}
    if pair:
        cfg.update({"input_mode": "pair", "outputs": ["status_logits", "relevance_logit"],
                    "relevance_threshold": 0.29, "clip": {"grievance": 700, "remark": 1200},
                    "model_version": "fake-pair"})
    json.dump(cfg, open(os.path.join(root, "config.json"), "w"))
