"""Flask JSON API and the bundled Vue dashboard."""
import argparse
from contextlib import contextmanager
from functools import lru_cache
import json
import os
from pathlib import Path
import sqlite3

from flask import Flask, abort, jsonify, request, send_from_directory
import torch
from waitress import serve

from modeling import CHECKPOINT, REPORT, Estimator, metrics, predict, tensors
from pipeline import DB

FRONTEND = Path(__file__).parent / "frontend"
app = Flask(__name__, static_folder=str(FRONTEND), static_url_path="/assets")
app.json.ensure_ascii = False
app.json.sort_keys = False
torch.set_num_threads(int(os.getenv("BP_THREADS", "2")))


@contextmanager
def database():
    if not DB.is_file():
        abort(503, "测量数据库尚未导入")
    connection = sqlite3.connect(f"{DB.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def as_list(cursor):
    return [dict(record) for record in cursor]


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(503)
def api_error(error):
    return jsonify(error=error.description), error.code


@app.get("/")
def dashboard():
    return send_from_directory(FRONTEND, "index.html")


@app.get("/api/health")
def health():
    with database() as conn:
        count = conn.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
    return jsonify(status="ok", records=count, model_ready=CHECKPOINT.exists() and REPORT.exists())


def mysql_groups():
    import mysql.connector

    conn = mysql.connector.connect(
        host=os.environ["BP_MYSQL_HOST"], user=os.getenv("BP_MYSQL_USER", "pulse"),
        password=os.environ["BP_MYSQL_PASSWORD"], database=os.getenv("BP_MYSQL_DATABASE", "pulse_bp"),
        connection_timeout=5,
    )
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT hospital, scene, n FROM institution_scene ORDER BY hospital, scene")
        return cursor.fetchall()
    finally:
        conn.close()


@app.get("/api/summary")
def summary():
    with database() as conn:
        overview = dict(conn.execute("""SELECT COUNT(*) AS records, COUNT(DISTINCT subject) AS subjects,
            COUNT(DISTINCT CASE WHEN hospital <> '未知' THEN hospital END) AS hospitals,
            COUNT(DISTINCT CASE WHEN scene <> '未知' THEN scene END) AS scene_count,
            MIN(measured_at) AS first_date, MAX(measured_at) AS last_date,
            COUNT(measured_at) AS dated FROM measurements""").fetchone())
        scenes = as_list(conn.execute("SELECT scene AS name, COUNT(*) AS value FROM measurements GROUP BY scene ORDER BY value DESC"))
        months = as_list(conn.execute("""SELECT month, COUNT(*) AS n, ROUND(AVG(cuff_sbp),2) AS sbp,
            ROUND(AVG(cuff_dbp),2) AS dbp FROM measurements WHERE month<>'unknown' GROUP BY month ORDER BY month"""))
        heat = as_list(conn.execute("SELECT hospital, scene, COUNT(*) AS n FROM measurements GROUP BY hospital, scene"))
        imported = as_list(conn.execute("SELECT source, rows, sha256, imported_at FROM imports ORDER BY imported_at DESC"))
        values = as_list(conn.execute("""SELECT cuff_sbp, cuff_dbp, sbp_error, dbp_error, historical_model,
            historical_strategy FROM measurements"""))
    if os.getenv("BP_MYSQL_HOST"):
        heat = mysql_groups()
    cuts = list(range(30, 271, 10))
    distribution = [{"range": f"{left}–{right-1}", "sbp": sum(left <= row["cuff_sbp"] < right for row in values if row["cuff_sbp"] is not None),
                     "dbp": sum(left <= row["cuff_dbp"] < right for row in values if row["cuff_dbp"] is not None)}
                    for left, right in zip(cuts, cuts[1:])]
    distribution[0]["range"] = "＜40"
    distribution[0]["dbp"] += sum(row["cuff_dbp"] is not None and row["cuff_dbp"] < 30 for row in values)
    historical, configurations = {}, {}
    for key in ("sbp", "dbp"):
        errors = [row[f"{key}_error"] for row in values if row[f"{key}_error"] is not None]
        historical[key] = metrics(errors) if errors else None
        intervals = [(-float("inf"), -20, "＜−20"), (-20, -10, "−20～−10"), (-10, -5, "−10～−5"),
                     (-5, 0, "−5～0"), (0, 5, "0～5"), (5, 10, "5～10"),
                     (10, 20, "10～20"), (20, float("inf"), "≥20")]
        historical[f"{key}_histogram"] = [{"range": label, "count": sum(lo <= e < hi for e in errors)}
                                          for lo, hi, label in intervals]
    for row in values:
        if row["historical_model"] and row["historical_strategy"] and row["sbp_error"] is not None and row["dbp_error"] is not None:
            key = (row["historical_model"], row["historical_strategy"])
            configurations.setdefault(key, []).append((row["sbp_error"], row["dbp_error"]))
    historical["configurations"] = [{"model": key[0], "strategy": key[1], "n": len(errors),
                                     "sbp_mae": metrics([e[0] for e in errors])["mae"],
                                     "dbp_mae": metrics([e[1] for e in errors])["mae"]}
                                    for key, errors in sorted(configurations.items())]
    return jsonify(overview=overview, scenes=scenes, months=months, heat=heat, imports=imported,
                   distribution=distribution, historical=historical)


@app.get("/api/subjects")
def subjects():
    prefix = request.args.get("q", "").strip().lower()
    if any(char not in "0123456789abcdef" for char in prefix) or len(prefix) > 20:
        abort(400, "请输入受试者匿名编号的十六进制前缀")
    with database() as conn:
        rows = as_list(conn.execute("""SELECT subject AS id, COUNT(*) AS records, MAX(measured_at) AS last_seen
            FROM measurements WHERE subject LIKE ? GROUP BY subject ORDER BY records DESC, subject""", (f"{prefix}%",)))
    return jsonify(rows=rows)


@app.get("/api/subjects/<subject>/records")
def records(subject):
    limit = request.args.get("limit", default=120, type=int)
    if not 1 <= limit <= 500:
        abort(400, "limit 应在 1 到 500 之间")
    with database() as conn:
        rows = as_list(conn.execute("""SELECT id, measured_at, scene, hospital, cuff_sbp, cuff_dbp,
            est_sbp, est_dbp FROM measurements WHERE subject=? ORDER BY measured_at DESC, id DESC LIMIT ?""",
            (subject, limit)))
    if not rows:
        abort(404, "未找到该受试者")
    return jsonify(rows=rows)


@app.get("/api/records/<int:record_id>")
def measurement(record_id):
    with database() as conn:
        row = conn.execute("SELECT data FROM measurements WHERE id=?", (record_id,)).fetchone()
    if not row:
        abort(404, "未找到测量记录")
    return jsonify(json.loads(row["data"]))


@app.get("/api/evaluation")
def evaluation():
    if not REPORT.is_file():
        abort(503, "训练结果尚未生成")
    return jsonify(json.loads(REPORT.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def load_model(stamp, device):
    checkpoint = torch.load(CHECKPOINT, weights_only=True, map_location="cpu")
    model = Estimator(checkpoint["architecture"], checkpoint["features"], checkpoint["adapter"])
    model.load_state_dict(checkpoint["state"])
    model.to(device).eval()
    return checkpoint, model


@app.post("/api/estimate")
def estimate():
    if not CHECKPOINT.is_file():
        abort(503, "模型权重尚未生成")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, "需要 JSON 对象")
    ids = payload.get("ids")
    if ids is None:
        ids = [payload.get("id")]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 120 or any(type(i) is not int or not 1 <= i <= 2**63-1 for i in ids):
        abort(400, "请提供 1 至 120 个已有测量编号")
    ids = list(dict.fromkeys(ids))
    with database() as conn:
        placeholders = ", ".join("?" for _ in ids)
        raw = conn.execute(f"SELECT data FROM measurements WHERE id IN ({placeholders}) ORDER BY measured_at,id", ids)
        rows = [json.loads(row[0]) for row in raw]
    if len(rows) != len(ids):
        abort(404, "至少一条测量记录不存在")
    valid = [row for row in rows if row["wave"]]
    if not valid:
        abort(400, "所选记录缺少有效的 48 点脉搏波特征")
    device = torch.device(os.getenv("BP_DEVICE", "cpu"))
    checkpoint, model = load_model(CHECKPOINT.stat().st_mtime_ns, device)
    predictions = predict(model, tensors(valid, checkpoint["preprocess"]), device) * checkpoint["scale"] + checkpoint["center"]
    result = []
    for row, y in zip(valid, predictions.tolist()):
        result.append({
            "id": row["id"], "measured_at": row["measured_at"], "scene": row["scene"],
            "sbp": round(y[0], 2), "dbp": round(y[1], 2),
            "cuff_sbp": row["cuff_sbp"], "cuff_dbp": row["cuff_dbp"],
            "sbp_error": round(y[0] - row["cuff_sbp"], 2) if row["cuff_sbp"] is not None else None,
            "dbp_error": round(y[1] - row["cuff_dbp"], 2) if row["cuff_dbp"] is not None else None,
        })
    return jsonify(architecture=checkpoint["architecture"], strategy=checkpoint["strategy"], rows=result,
                   skipped=[r["id"] for r in rows if not r["wave"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    serve(app, host=args.host, port=args.port, threads=4)
