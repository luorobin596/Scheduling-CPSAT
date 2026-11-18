import importlib.metadata
import platform
import sqlite3

from fastapi import FastAPI
import asyncio

import httpx
from ortools.sat.python import cp_model
from pydantic import BaseModel, Field


def test_python_and_runtime_packages():
    assert platform.python_version() == "3.12.14"
    for name in ("ortools", "fastapi", "pydantic", "jinja2", "pytest", "playwright"):
        assert importlib.metadata.version(name)


def test_sqlite_foreign_keys_and_json():
    with sqlite3.connect(":memory:") as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("SELECT json_valid(?)", ('{"ok":true}',)).fetchone()[0] == 1
        db.execute("CREATE TABLE parent(id INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE child(parent_id INTEGER REFERENCES parent(id))")
        try:
            db.execute("INSERT INTO child VALUES (99)")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("Foreign keys are not enforced")


def test_native_cp_sat_solver():
    model = cp_model.CpModel()
    first, second = model.new_bool_var("first"), model.new_bool_var("second")
    model.add(first + second == 1)
    model.maximize(second)
    assert model.validate() == ""
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    assert solver.solve(model) == cp_model.OPTIMAL
    assert (solver.value(first), solver.value(second)) == (0, 1)


def test_fastapi_pydantic_roundtrip():
    class Request(BaseModel):
        paid_minutes: int = Field(gt=0)

    app = FastAPI()

    @app.post("/probe")
    def probe(request: Request):
        return {"paid_minutes": request.paid_minutes}

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            accepted = await client.post("/probe", json={"paid_minutes": 180})
            rejected = await client.post("/probe", json={"paid_minutes": -1})
            assert accepted.json() == {"paid_minutes": 180}
            assert rejected.status_code == 422

    asyncio.run(verify())
