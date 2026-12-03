#!/usr/bin/env python3
"""P5-02 续跑：architect/worker 已完成的 run，只补 verifier + merge（省额度）。

用法：
    python scripts/e2e_resume.py --session sess-xxxx --run run-yyyy
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx  # noqa: E402

from e2e_real_llm import (  # noqa: E402
    E2E_REPO_ROOT,
    HOME_ROOT,
    Budget,
    Reporter,
    Sidecar,
    advance_and_verify,
    merge_to_base,
    read_secret_env,
)


def latest_ids(db: Path) -> tuple[str, str]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT session_id, run_id FROM evidence_records ORDER BY rowid DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        raise SystemExit("数据库里没有可续跑的 run")
    return str(row[0]), str(row[1])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", default="")
    ap.add_argument("--run", default="")
    ap.add_argument("--budget", type=int, default=12)
    ap.add_argument("--requeue-card", default="", help="把被打回的卡重置回 review（attempt=1）")
    args = ap.parse_args()

    db = HOME_ROOT / "db" / "swarm.db"
    session_id, run_id = (args.session, args.run) if args.session and args.run else latest_ids(db)
    print(f"[resume] session={session_id} run={run_id}", flush=True)
    if args.requeue_card:
        conn = sqlite3.connect(db)
        conn.execute(
            "UPDATE cards SET status='review', stage='review', attempt=1, rejections=0,"
            " verifier_subagent_id='', last_rejection_reason='' WHERE id=?",
            (args.requeue_card,),
        )
        conn.commit()
        conn.close()
        print(f"[resume] requeued {args.requeue_card}", flush=True)

    reporter = Reporter()
    sidecar = Sidecar(HOME_ROOT)
    sidecar.start()
    print(f"[resume] sidecar READY port={sidecar.port} pid={sidecar.proc.pid}", flush=True)
    client = httpx.Client(
        base_url=sidecar.base_url,
        headers={"Authorization": f"Bearer {sidecar.token}"},
        timeout=600.0,
        trust_env=False,
    )
    budget = Budget(db, session_id, limit=args.budget)
    try:
        verify = advance_and_verify(client, reporter, budget, session_id, run_id)
        merge = merge_to_base(client, reporter, E2E_REPO_ROOT, session_id, run_id)
    finally:
        client.close()
        sidecar.stop()
    print("RESULT_JSON " + json.dumps({"verify": verify, "merge": merge}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
