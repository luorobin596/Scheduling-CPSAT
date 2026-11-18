import sqlite3
from uuid import uuid4

import pytest

from scheduling.contracts import Configuration
from scheduling.repository import Conflict, Repository


def test_save_restart_replay_conflict_and_versions(tmp_path, artificial):
    path = tmp_path / "test.db"
    repo = Repository(path)
    scope = repo.workspace()
    config = Configuration.model_validate(artificial)
    saved = repo.save(scope, config, None, "request-1")
    assert saved["configuration"]["staff"][0]["employeeNumber"] == 1
    repo = Repository(path)
    assert repo.workspace() == scope
    assert repo.read(scope, "2026-11") == saved
    assert repo.save(scope, config, None, "request-1") == saved
    config.staff[0].name = "人工乙"
    with pytest.raises(Conflict):
        repo.save(scope, config, None, "request-1")
    with pytest.raises(Conflict):
        repo.save(scope, config, None, "request-2")
    second = repo.save(scope, config, saved["configurationId"], "request-2")
    assert second["configurationId"] != saved["configurationId"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM configuration_versions").fetchone()[0] == 2


def test_scope_and_rollback(tmp_path, artificial):
    path = tmp_path / "test.db"
    repo = Repository(path)
    a, b = repo.workspace(), str(uuid4())
    config = Configuration.model_validate(artificial)
    saved = repo.save(a, config, None, "same")
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces(id,kind,created_at) VALUES (?,'LOCAL','test')", (b,))
    assert repo.read(b, "2026-11") is None
    with pytest.raises(Conflict):
        repo.save(b, config, None, "same")
    config.staff[0].staff_id = uuid4()
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER simulate_failure BEFORE INSERT ON configuration_heads BEGIN SELECT RAISE(ABORT,'injected'); END")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        repo.save(b, config, None, "same")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM staff_registry WHERE workspace_id=?", (b,)).fetchone()[0] == 0
        db.execute("DROP TRIGGER simulate_failure")
        db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO configuration_heads VALUES (?,?,?)", (b, "2026-11", saved["configurationId"]))
    result = repo.save(b, config, None, "same")
    assert result["configuration"]["staff"][0]["employeeNumber"] == 1
    assert repo.read(a, "2026-11") == saved


def test_configuration_http_roundtrip(tmp_path, artificial):
    import asyncio
    import httpx
    from scheduling.api import create_app

    async def verify():
        transport = httpx.ASGITransport(app=create_app(tmp_path / "http.sqlite3"))
        async with httpx.AsyncClient(transport=transport, base_url="http://local") as client:
            read = await client.get("/api/configuration", params={"month": "2026-11"})
            assert read.json()["data"]["configurationId"] is None
            body = {"baseConfigurationId": None, "configuration": artificial}
            headers = {"Idempotency-Key": "one"}
            saved = await client.put("/api/configuration", json=body, headers=headers)
            assert saved.status_code == 200
            repeat = await client.put("/api/configuration", json=body, headers=headers)
            assert repeat.json() == saved.json()
            read = await client.get("/api/configuration", params={"month": "2026-11"})
            assert read.json() == saved.json()
            bad = await client.put("/api/configuration", json={**body, "workspaceId": "other"}, headers=headers)
            assert bad.status_code == 422
            assert bad.json()["error"]["details"][0]["path"].endswith("workspaceId")
    asyncio.run(verify())


def test_http_conflict_locates_person_date_and_shift(tmp_path, artificial):
    import asyncio
    import httpx
    from scheduling.api import create_app
    from tests.conftest import uid

    artificial["shifts"].append({**artificial["shifts"][0],"shiftId":uid(6)})
    artificial["calendar"]["weeklyOpen"]=[{"weekday":1,"shiftIds":[uid(1),uid(6)]}]
    artificial["requests"]=[{"staffId":uid(4),"submissionState":"SUBMITTED","days":[
        {"date":"2026-11-02","kind":"PARTIAL_OFF","offShiftIds":[uid(1)]}]}]

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(tmp_path/"test.db")),
                                     base_url="http://local") as client:
            response=await client.put("/api/configuration",headers={"Idempotency-Key":"conflict"},
                                      json={"configuration":artificial,"baseConfigurationId":None})
            assert response.status_code==422
            detail=response.json()["error"]["details"][0]
            assert (detail["staffId"],detail["date"],detail["shiftId"])==(uid(4),"2026-11-02",uid(6))
    asyncio.run(verify())
