"""Test-only ASGI entrypoint with offline FakeGoogleOAuthClient for Playwright E2E tests."""

from __future__ import annotations

import os
from pathlib import Path

from scheduling.api import create_app
from scheduling.auth import FakeGoogleOAuthClient, GoogleUserInfo

fake_oauth = FakeGoogleOAuthClient(
    {
        "code-default": GoogleUserInfo(
            sub="google-sub-browser-default",
            email="admin@clinic.test",
            name="測試診所管理者",
        ),
        "code-other": GoogleUserInfo(
            sub="google-sub-browser-other",
            email="other@clinic.test",
            name="他院管理者",
        ),
    },
    default_code="code-default",
)

data_dir = Path(os.environ["SCHEDULING_DATA_DIR"]) if "SCHEDULING_DATA_DIR" in os.environ else None
db_path = (data_dir / "scheduling.sqlite3") if data_dir is not None else None
app = create_app(db_path, oauth_client=fake_oauth)
