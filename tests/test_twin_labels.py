"""Twins are numbered front to back; a label means the window it named when the list was shown,
even after the order changed (a Windows CI run focused one pad between the list and the lookup)."""
from freefall import winplatform as wp


def test_a_twin_label_keeps_meaning_the_window_it_named(monkeypatch):
    order = [[(1, "Pad A"), (2, "Pad B")]]
    monkeypatch.setattr(wp, "is_windows", lambda: True)
    monkeypatch.setattr(wp, "_top_windows", lambda: list(order[0]))
    monkeypatch.setattr(wp, "_app_of", lambda h: "python")
    assert wp.list_windows() == ["python", "python (2)"]
    order[0] = [(2, "Pad B"), (1, "Pad A")]                 # pad B came to the front
    assert wp.find_window("python") == 1 and wp.find_window("python (2)") == 2
    assert wp.find_window("Pad B") == 2                     # an exact title still wins


def test_a_closed_window_falls_back_to_the_current_order(monkeypatch):
    order = [[(1, "Pad A"), (2, "Pad B")]]
    monkeypatch.setattr(wp, "is_windows", lambda: True)
    monkeypatch.setattr(wp, "_top_windows", lambda: list(order[0]))
    monkeypatch.setattr(wp, "_app_of", lambda h: "python")
    wp.list_windows()
    order[0] = [(3, "Pad C"), (2, "Pad B")]                 # pad A closed, a new one opened
    assert wp.find_window("python") == 3
