"""Shared setup for the public-visitor tests (#1096).

A fake generator (``--out <dir>`` + the prompt as argv[-1], like cortex) writes a
fresh package dir per call and prints the bundle plus that ``package_dir``. The
engine's default test user plays the public front-end's service account; the
tests flip its ``public_service`` flag in the database.
"""

from __future__ import annotations

import json
import sys
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dap_engine.app import EngineConfig, create_app
from dap_engine.persistence.models import UserORM
from fastapi.testclient import TestClient
from sqlalchemy import update

from tests.smoke._auth import DEFAULT_TEST_EMAIL, authed_test_client
from tests.smoke.test_pipeline_generate import BUNDLE

_SCRIPT = textwrap.dedent(
    """
    import json, sys, uuid
    from pathlib import Path
    bundle = json.loads(sys.argv[1])
    out = Path(sys.argv[sys.argv.index("--out") + 1])
    pkg = out / ("pkg-" + uuid.uuid4().hex)
    pkg.mkdir(parents=True)
    (pkg / "pipeline.json").write_text(json.dumps(bundle))
    print(json.dumps({"name": bundle["pipeline"]["name"], "nodes": 1,
                      "bundle": bundle, "package_dir": str(pkg)}))
    """
)


@dataclass
class VisitorEnv:
    client: TestClient
    out_dir: Path

    def set_public_service(self, value: bool) -> None:
        factory = self.client.app.state.session_factory  # type: ignore[attr-defined]
        with factory() as session:
            session.execute(
                update(UserORM)
                .where(UserORM.email == DEFAULT_TEST_EMAIL)  # type: ignore[arg-type]
                .values(public_service=value)
            )
            session.commit()


def visitor(session: str, kind: str = "anon") -> dict[str, str]:
    return {"X-DAP-Visitor": session, "X-DAP-Visitor-Kind": kind}


def generate_and_import(
    client: TestClient, headers: dict[str, str], prompt: str = "triage my issues"
) -> dict[str, Any]:
    """Generate from ``prompt`` and import the bundle, as the front-end does."""
    gen = client.post("/pipelines/generate", json={"prompt": prompt}, headers=headers)
    assert gen.status_code == 200, gen.text
    body = gen.json()
    assert body["package_dir"], body
    imp = client.post(
        "/pipelines/import",
        json=body["bundle"],
        headers={**headers, "X-DAP-Package-Dir": body["package_dir"]},
    )
    assert imp.status_code == 201, imp.text
    pipeline: dict[str, Any] = imp.json()
    pipeline["package_dir"] = body["package_dir"]
    return pipeline


def visitor_env(tmp_path: Path) -> Iterator[VisitorEnv]:
    script = tmp_path / "fake_generator.py"
    script.write_text(_SCRIPT)
    out_dir = tmp_path / "dap-generated"
    out_dir.mkdir()
    config = EngineConfig(
        db_path=str(tmp_path / "state.db"),
        auth_jwt_secret="smoke-test-secret-32-chars-padding",
        pipeline_generator_command=[
            sys.executable,
            str(script),
            json.dumps(BUNDLE),
            "--out",
            str(out_dir),
        ],
    )
    with authed_test_client(create_app(config)) as client:
        env = VisitorEnv(client=client, out_dir=out_dir)
        env.set_public_service(True)
        yield env
