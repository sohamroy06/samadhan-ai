# Historical training pipeline (offline)

The files in this directory describe the previous **single-remark status classifier**. In particular,
`status_classifier_colab.ipynb` exports one status-logit output and does not train the pair model currently under
`models/status_onnx/`.

The deployed model config declares paired complaint/remark input, four status logits, and a relevance logit. Its
training data, labels, and evaluation pipeline have not yet been added here. Do not use the historical notebook to
retrain or replace the deployed pair model until that pipeline is updated and validated.

The previous data preparation and baseline scripts are retained as historical references. Their input CSVs and outputs
contain NIC data; keep them out of git (see `.gitignore`).

