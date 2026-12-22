from app.classifier import StatusClassifier
from fake_model import build


def test_pair_model_loads_both_outputs_and_returns_relevance(tmp_path):
    build(tmp_path, pair=True)
    clf = StatusClassifier(tmp_path)

    prediction = clf.classify(["The road was repaired."], complaint_text="The road has potholes.")[0]
    without_context = clf.classify(["The road was repaired."])[0]

    assert clf.info()["input_mode"] == "pair"
    assert clf.relevance_threshold == 0.29
    assert prediction["relevance_probability"] is not None
    assert 0.0 <= prediction["relevance_probability"] <= 1.0
    assert without_context["relevance_probability"] is None


def test_legacy_single_text_model_remains_supported(tmp_path):
    build(tmp_path)
    clf = StatusClassifier(tmp_path)
    prediction = clf.classify(["The work is complete."])[0]

    assert prediction["status"] in clf.labels
    assert prediction["relevance_probability"] is None
