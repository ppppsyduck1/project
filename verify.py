"""Exercise imports and HTTP endpoints using only IDs from the provided dataset."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import statistics
import threading
import time

import requests

from pipeline import SOURCE, ingest


def verify(base, source, verify_source, samples):
    if verify_source:
        from flask import Flask, send_file
        from werkzeug.serving import make_server

        csv_app = Flask("authorized_csv")
        csv_app.add_url_rule("/measurements.csv", view_func=lambda: send_file(source, mimetype="text/csv"))
        listener = make_server("127.0.0.1", 0, csv_app)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            ingest(source, f"http://127.0.0.1:{listener.server_port}/measurements.csv")
        finally:
            listener.shutdown()
            thread.join()
            listener.server_close()
    session = requests.Session()

    def send(method, route, payload=None, status=200):
        response = session.request(method, base + route, json=payload, timeout=20)
        assert response.status_code == status, (route, response.status_code, response.text[:280])
        return response.json()

    assert session.get(base, timeout=20).status_code == 200
    for asset in ("vue.js", "router.js", "element.js", "element.css", "echarts.js", "axios.js"):
        assert session.get(f"{base}/assets/vendor/{asset}", timeout=20).status_code == 200
    health = send("GET", "/api/health")
    summary = send("GET", "/api/summary")
    evaluation = send("GET", "/api/evaluation")
    assert health["model_ready"]
    assert health["records"] == summary["overview"]["records"] == evaluation["input_rows"]
    if verify_source:
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        assert evaluation["source_sha256"] == [digest]
        assert len(summary["imports"]) == 1
    assert sum(cell["n"] for cell in summary["heat"]) == health["records"]
    assert sum(cell["value"] for cell in summary["scenes"]) == health["records"]
    candidates = send("GET", "/api/subjects")["rows"]
    subject = candidates[0]["id"]
    matched = send("GET", f"/api/subjects?q={subject[:8]}")["rows"]
    assert subject in {row["id"] for row in matched}
    records = send("GET", f"/api/subjects/{subject}/records")["rows"]
    ids = [row["id"] for row in records]
    details = send("GET", f"/api/records/{ids[0]}")
    assert not ({"name", "subject_name", "device_sn", "operator", "remark"} & details.keys())
    estimate = send("POST", "/api/estimate", {"ids": ids})
    assert len(estimate["rows"]) + len(estimate["skipped"]) == len(ids)
    assert estimate["architecture"] == evaluation["best"]["architecture"]
    assert estimate["strategy"] == evaluation["best"]["strategy"]
    for row in estimate["rows"]:
        assert row["id"] in ids
        for label in ("sbp", "dbp"):
            if row["cuff_" + label] is not None:
                assert abs((row[label] - row["cuff_" + label]) - row[label + "_error"]) <= 0.011
    send("POST", "/api/estimate", {"ids": []}, status=400)

    real_ids = [row["id"] for row in estimate["rows"]]

    def timed(i):
        start = time.perf_counter()
        response = requests.post(base + "/api/estimate", json={"id": real_ids[i % len(real_ids)]}, timeout=20)
        response.raise_for_status()
        return 1000 * (time.perf_counter() - start)

    with ThreadPoolExecutor(max_workers=4) as pool:
        latency = sorted(pool.map(timed, range(samples)))
    print(json.dumps({"verified_rows": health["records"], "experiments": len(evaluation["experiments"]),
                      "subject_batch": len(estimate["rows"]), "requests": samples,
                      "p50_ms": round(statistics.median(latency), 2),
                      "p95_ms": round(latency[int(0.95 * (len(latency) - 1))], 2)}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8787")
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--verify-source", action="store_true")
    parser.add_argument("--samples", type=int, default=40)
    args = parser.parse_args()
    verify(args.base, args.source, args.verify_source, args.samples)
