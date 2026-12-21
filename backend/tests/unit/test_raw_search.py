from fastapi.testclient import TestClient

from app.main import create_app

client = TestClient(create_app())


def test_raw_search_returns_grep_hits_with_unverified_note():
    r = client.get("/api/raw/search", params={"q": "桂枝汤", "limit": 3})
    assert r.status_code == 200
    body = r.json()
    assert body["note"] == "原文线索，未经蒸馏校验"
    assert body["files_scanned"] == 18              # text/ 下 18 个 txt
    assert 0 < len(body["matches"]) <= 3
    assert body["total"] >= len(body["matches"])
    first = body["matches"][0]
    assert first["doc"].endswith(".txt") and first["line_no"] >= 1
    assert "桂枝汤" in first["snippet"]


def test_raw_search_multi_term_is_and_within_one_line():
    hit = client.get("/api/raw/search", params={"q": "桂枝汤 项强", "limit": 5}).json()
    assert all("桂枝汤" in m["snippet"] or "项强" in m["snippet"] for m in hit["matches"])
    miss = client.get("/api/raw/search", params={"q": "桂枝汤 绝不存在的词xyz"}).json()
    assert miss["total"] == 0 and miss["matches"] == []


def test_raw_search_validates_query_length():
    assert client.get("/api/raw/search", params={"q": "桂"}).status_code == 422
    assert client.get("/api/raw/search", params={"q": "x" * 51}).status_code == 422