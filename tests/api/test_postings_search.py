"""공고 찾기·공고 프로필 API — 온톨로지·저장소가 없을 때 (실제 검색은 tests/postings/test_postings_pg). 가상 데이터만."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from tests.api.conftest import AppFactory


async def test_search_and_profile_without_ontology(make_client: AppFactory) -> None:
    client = await make_client()  # 그래프만 주입 — 온톨로지·공고 저장소 없음
    r = await client.get("/postings", params={"q": "네이버"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "service_unavailable"
    assert (await client.get(f"/postings/{quote('naver_2026#001', safe='')}")).status_code == 404
    assert (await client.get("/postings/prov-000000000000")).status_code == 503
    assert (await client.get("/postings", params={"limit": 0})).status_code == 422
    assert (await client.get("/postings", params={"offset": -1})).status_code == 422


@pytest.mark.parametrize("provisional_count", [0, 1, 3, 7])
async def test_empty_search_pages_across_provisional_and_ontology_without_skipping(
    provisional_count,
):
    from types import SimpleNamespace

    from task_spec.api.routers.postings import search_postings

    provisional = [
        {
            "id": f"prov-{i}",
            "company": "가상 회사",
            "title": f"임시 공고 {i}",
            "sub": "sw.backend",
            "industry_id": None,
        }
        for i in range(provisional_count)
    ]
    positions = [
        {
            "id": f"onto-{i}",
            "company": "가상 회사",
            "job": f"기존 공고 {i}",
            "position_name": "백엔드",
            "sub": "sw.backend",
            "industry_id": None,
            "in_pilot": False,
        }
        for i in range(5)
    ]

    async def search_provisional(terms, limit):
        assert terms == []
        return provisional[:limit]

    async def fetch(query, params):
        assert params[0] is False
        return positions[: params[-1]]

    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                postings=SimpleNamespace(
                    lists=SimpleNamespace(subs={}),
                    store=SimpleNamespace(search_provisional=search_provisional),
                )
            )
        )
    )
    actual = []
    for offset in range(0, provisional_count + len(positions) + 2, 2):
        page = await search_postings(
            request, SimpleNamespace(fetch=fetch), q="", pilot_only=False, limit=2, offset=offset
        )
        actual.extend(hit.posting_id for hit in page)
    assert actual == [r["id"] for r in provisional + positions]
