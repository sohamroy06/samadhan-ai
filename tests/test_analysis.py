from app import attachment_analysis as A
from stub import StubClassifier

clf = StubClassifier()


def test_windows_pick_action_sentences_and_cap():
    filler = " ".join(f"Paragraph {i} is a header line with no useful content at all here." for i in range(120))
    text = filler + " The sewer line was desilted and the work is completed."
    w = A.split_windows(text)
    assert all(len(x) <= A.WINDOW_CHARS * 1.5 for x in w) and len(w) > A.MAX_WINDOWS
    picked = A.pick_windows(w)
    assert len(picked) == A.MAX_WINDOWS and any("desilted" in x for x in picked)


def test_confident_window_decides_and_snippet_returned():
    r = A.analyze(clf, "Header text goes here for the office.\nThe line was desilted and the work is completed.", 0.8)
    assert r["status"] == "Completed" and r["confident"] and not r["mixed"] and "completed" in r["snippet"]


def test_conflicting_confident_windows_are_mixed():
    text = ("The sewer line was desilted and the work is completed at the first site. " * 6 + "\n" +
            "The second site repair needs sanction and is in progress at present. " * 6)
    r = A.analyze(clf, text, 0.8)
    assert r["confident"] and r["mixed"]


def test_nothing_confident_is_unclear():
    r = A.analyze(clf, "This is a long letter about nothing in particular with no outcome stated anywhere in it.", 0.8)
    assert r["status"] == "Unclear" and not r["confident"] and r["snippet"] is None


def test_too_short_text_gives_none():
    assert A.analyze(clf, "ok", 0.8) is None
