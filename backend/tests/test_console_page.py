"""The console's index page must never be served from a stale cache.

Vercel gives every deployed file the same modification time, so validators built from time and size repeat across
deployments. A browser holding the old page would get 304 and keep asking for assets that no longer exist.
"""

import dataclasses
import os

from fastapi.testclient import TestClient

from app.config import load_settings
from app.main import create_app


def _site(tmp_path, html: str):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(html, encoding="utf-8")
    (dist / "mark.svg").write_text("<svg/>", encoding="utf-8")
    os.utime(dist / "index.html", (499162000, 499162000))
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "c.sqlite", receipt_secret=b"s",
                                   demo_token=None, mcp_token=None, frontend_dist=dist)
    return TestClient(create_app(settings))


def test_the_index_page_is_never_cached_and_has_no_validators(tmp_path):
    with _site(tmp_path, '<script src="/assets/index-AAAA.js"></script>') as client:
        for path in ("/", "/index.html", "/some/console/route"):
            page = client.get(path)
            assert page.status_code == 200
            assert "index-AAAA.js" in page.text
            assert page.headers["cache-control"] == "no-store"
            assert "etag" not in page.headers and "last-modified" not in page.headers


def test_a_new_deployment_with_the_same_size_and_time_is_served_in_full(tmp_path):
    with _site(tmp_path, '<script src="/assets/index-AAAA.js"></script>') as old:
        stale_etag = old.get("/").headers.get("etag", '"same-size-same-time"')
    with _site(tmp_path / "next", '<script src="/assets/index-BBBB.js"></script>') as new:
        page = new.get("/", headers={"if-none-match": stale_etag, "if-modified-since": "Sat, 20 Oct 2018 01:46:40 GMT"})
        assert page.status_code == 200
        assert "index-BBBB.js" in page.text


def test_other_files_and_the_api_are_unchanged(tmp_path):
    with _site(tmp_path, "<html></html>") as client:
        assert client.get("/mark.svg").text == "<svg/>"
        assert client.get("/api/nothing-here").status_code == 404
