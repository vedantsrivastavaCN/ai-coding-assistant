from hasher import content_hash


def test_same_content_same_hash():
    assert content_hash("hello") == content_hash("hello")


def test_different_content_different_hash():
    assert content_hash("hello") != content_hash("hello!")


def test_hash_is_sha256_hex():
    digest = content_hash("hello")
    assert len(digest) == 64
    assert digest == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
