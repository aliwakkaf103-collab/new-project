import pytest

from rex.ocr_semantic import (
    DisabledError,
    chunk_text,
    delete_owner_chunks,
    embed_texts,
    fuse_ranks,
    normalize_arabic,
    ocr_image,
    owner_scoped_search,
)


def test_disabled():
    with pytest.raises(DisabledError):
        ocr_image(b"x")
    with pytest.raises(DisabledError):
        embed_texts(["x"])


def test_norm():
    assert normalize_arabic("الإجتماعُ غداً") == "الاجتماع غدا"


def test_owner_isolation():
    rows = [
        {"owner_id": "a", "id": 1, "vector": [1, 0]},
        {"owner_id": "b", "id": 2, "vector": [1, 0]},
    ]
    assert owner_scoped_search("a", [1, 0], rows) == [1]
    assert delete_owner_chunks("a", rows)[0]["id"] == 2


def test_fuse():
    assert fuse_ranks([1, 2], [2, 3])[0] == 2


def test_chunk():
    assert len(chunk_text("x" * 2500)) == 3
