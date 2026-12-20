from frontier import URLFrontier


def test_urls_come_out_in_fifo_order():
    frontier = URLFrontier()
    frontier.add("https://a.com", 0)
    frontier.add("https://b.com", 1)
    frontier.add("https://c.com", 1)

    assert frontier.get() == ("https://a.com", 0)
    assert frontier.get() == ("https://b.com", 1)
    assert frontier.get() == ("https://c.com", 1)
    assert frontier.is_empty()


def test_queued_url_is_not_added_twice():
    frontier = URLFrontier()
    frontier.add("https://a.com", 0)
    frontier.add("https://a.com", 2)

    assert len(frontier.queue) == 1
    assert frontier.get() == ("https://a.com", 0)
    assert frontier.is_empty()
