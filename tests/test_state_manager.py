import state_manager
from frontier import URLFrontier


def test_save_then_load_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(state_manager, "STATE_DIR", tmp_path)

    frontier = URLFrontier()
    frontier.add("https://a.com/next", 1)
    frontier.add("https://a.com/later", 2)

    state_manager.save_state("demo", {"https://a.com"}, {"abc123"}, frontier, 5)
    visited, seen_hashes, loaded, page_counter = state_manager.load_state("demo")

    assert (tmp_path / "demo.json").exists()
    assert visited == {"https://a.com"}
    assert seen_hashes == {"abc123"}
    assert page_counter == 5
    assert loaded.get() == ("https://a.com/next", 1)
    assert loaded.get() == ("https://a.com/later", 2)


def test_missing_state_starts_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(state_manager, "STATE_DIR", tmp_path)

    visited, seen_hashes, frontier, page_counter = state_manager.load_state("nothing")

    assert visited == set()
    assert seen_hashes == set()
    assert frontier.is_empty()
    assert page_counter == 1
