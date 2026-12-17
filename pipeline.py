"""Ingest the supplied measurement CSV and materialize a de-identified serving store."""
import argparse
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import unicodedata

import pandas as pd
import requests

SOURCE = Path("data") / "raw_p09_pulse_bp_record.csv"
OUTPUT = Path(os.getenv("BP_OUTPUT", Path(__file__).parent / "output"))
DB = OUTPUT / "measurements.sqlite3"
SCENES = {
    "诊室测量": "诊室|office|门诊测量", "家庭自测": "家庭|home|hbpm",
    "24小时动态血压": "动态血压|abpm|24h", "术后监护": "监护|icu|术后",
    "体检中心": "physical exam|体检",
}
HISTORY = {
    "无高血压史": "无|normal|健康", "1级高血压": "一级高血压|一级|轻度|grade1",
    "2级高血压": "二级高血压|二级|中度|grade2",
    "3级高血压": "三级高血压|三级|重度|grade3",
    "服药控制中": "medicated|用药控制|服药中", "白大衣高血压": "",
}
CATEGORIES = ("gender", "bp_history", "scene", "posture", "period")
PHYSIO = ("age", "height_cm", "weight_kg", "bmi", "pwv", "ptt_ms", "heart_rate",
          "hrv_rmssd", "augmentation_index", "snr_db", "t1_ms", "t2_ms", "p1_amp", "dicrotic")
BOUNDS = {
    "age": (0, 120), "height_cm": (70, 250), "weight_kg": (20, 350), "bmi": (8, 90),
    "pwv": (0.1, 40), "ptt_ms": (1, 500), "heart_rate": (20, 250),
    "hrv_rmssd": (0, 500), "augmentation_index": (-100, 150), "snr_db": (-40, 100),
    "t1_ms": (0, 500), "t2_ms": (0, 500), "p1_amp": (-10, 10), "dicrotic": (-10, 10),
    "cuff_sbp": (50, 260), "cuff_dbp": (25, 160), "cuff_map": (30, 220),
    "est_sbp": (40, 280), "est_dbp": (20, 180), "sample_rate": (1, 10000),
    "seq_len": (1, 100000), "window_sec": (0.01, 3600),
    "sbp_error": (-100, 100), "dbp_error": (-100, 100), "mae_sbp": (0, 100),
    "rmse_sbp": (0, 100), "sd_error": (0, 100), "bhs_grade_a_pct": (0, 100),
}
MODELS = ("LSTM", "GRU", "TCN", "Transformer", "BiLSTM", "InceptionTime",
          "Mamba-TS", "1D-ResNet", "LSTM-Attention", "CNN-LSTM", "TimesNet")
NULLS = {"", "-", "—", "null", "none", "n/a", "未知", "暂无", "nan", "na"}


def normalize(value):
    return unicodedata.normalize("NFKC", "" if value is None else str(value)).strip()


def clean_text(value):
    value = normalize(value)
    return None if value.lower() in NULLS else value


def category(value, options):
    value = normalize(value).lower()
    for key, aliases in options.items():
        if value and value in [key.lower(), *aliases.split("|")]:
            return key
    return None


def flag(value):
    return category(value, {"是": "y|yes|true|1|有|已|对|✓", "否": "n|no|false|0|无|未|错|✗"})


def number(raw, field):
    value = normalize(raw).replace("−", "-").replace("¥", "").replace("￥", "").strip()
    match = re.fullmatch(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-zA-Z%/岁秒]*)", value)
    if not match:
        return None
    numeric, unit = float(match[1]), match[2].lower()
    if field.startswith(("cuff_", "est_")) and unit == "kpa":
        numeric *= 7.50062
    low, high = BOUNDS[field]
    return round(numeric, 6) if math.isfinite(numeric) and low <= numeric <= high else None


def timestamp(raw):
    value = normalize(raw)
    if not value:
        return None
    try:
        if value.isdigit() and len(value) in (10, 13):
            parsed = dt.datetime.fromtimestamp(int(value) / (1000 if len(value) == 13 else 1), dt.timezone.utc)
        else:
            parsed = dt.datetime.fromisoformat(value)
    except (ValueError, OSError, OverflowError):
        for fmt in ("%Y.%m.%d", "%y-%m-%d %H:%M:%S", "%Y年%m月%d日 %H时%M分",
                    "%Y/%m/%d %H:%M", "%d/%m/%Y", "%d-%m-%Y %H:%M", "%Y-%m-%d"):
            try:
                parsed = dt.datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if not 2000 <= parsed.year <= 2100:
        return None
    local = dt.timezone(dt.timedelta(hours=8))
    return (parsed.astimezone(local) if parsed.tzinfo else parsed.replace(tzinfo=local)).isoformat(timespec="seconds")


def wave_points(raw):
    try:
        points = [float(item) for item in normalize(raw).split(",")]
        if len(points) == 48 and all(math.isfinite(point) and abs(point) <= 30 for point in points):
            return points
    except ValueError:
        pass
    return None


def pseudonym(subject):
    # Stable within this repository across imports, without publishing source identifiers.
    secret = os.environ.get("BP_PSEUDONYM_KEY")
    if not secret:
        raise RuntimeError("Set BP_PSEUDONYM_KEY before importing records")
    key = hashlib.sha256(secret.encode("utf-8")).digest()
    return hashlib.blake2s(subject.encode("utf-8"), key=key, digest_size=10).hexdigest()


def clean(row, subject_is_pseudonym=False):
    try:
        derived = json.loads(row["feature_json"])
        derived = derived if isinstance(derived, dict) else {}
    except ValueError:
        derived = {}
    subject = clean_text(row["subject_id"])
    time = timestamp(row["measure_time"])
    result = {
        "id": int(row["id"]), "subject": subject if subject_is_pseudonym else (pseudonym(subject) if subject else None),
        "measured_at": time, "month": time[:7] if time else "unknown",
        "scene": category(row["measure_scene"], SCENES) or "未知",
        "hospital": clean_text(row["hospital"]) or "未知",
        "source": clean_text(row["source"]),
        "gender": category(row["gender"], {"男": "m|male|1|男性|先生", "女": "f|female|0|2|女性|女士"}),
        "posture": clean_text(row["posture"]),
        "bp_history": category(row["bp_history"], HISTORY),
        "period": re.split(r"[（(]", normalize(row["time_of_day"]))[0] or None,
        "bhs_source_flag": flag(row["bhs_grade_a_pass"]),
        "aami_source_flag": flag(row["aami_qualify"]),
        "historical_model": next((m for m in MODELS if m.lower() == normalize(row["model_name"]).lower().removesuffix("网络").strip()), None),
        "historical_strategy": clean_text(row["finetune_strategy"]),
        "wave": wave_points(row["pulse_wave_feature"]),
    }
    json_alias = {"heart_rate": "hr", "hrv_rmssd": "rmssd", "augmentation_index": "ai"}
    for field in BOUNDS:
        value = number(row.get(field), field)
        if value is None and field in PHYSIO:
            value = number(derived.get(json_alias.get(field, field)), field)
        result[field] = value
    if result["cuff_sbp"] is not None and result["cuff_dbp"] is not None and result["cuff_sbp"] <= result["cuff_dbp"]:
        result["cuff_sbp"] = result["cuff_dbp"] = None
    for label in ("sbp", "dbp"):
        est, cuff = result[f"est_{label}"], result[f"cuff_{label}"]
        result[f"historical_{label}_error"] = round(est - cuff, 6) if est is not None and cuff is not None else None
    return result


def read_csv(payload):
    frame = pd.read_csv(io.BytesIO(payload), dtype=str, keep_default_na=False)
    required = {"id", "subject_id", "measure_scene", "feature_json", "pulse_wave_feature", "cuff_sbp", "cuff_dbp"}
    missing = required - set(frame)
    if missing:
        raise ValueError(f"CSV missing required fields: {sorted(missing)}")
    descriptions = ~frame["id"].str.fullmatch(r"\d+")
    if descriptions.iloc[1:].any():
        raise ValueError("Invalid measurement primary keys")
    frame = frame.loc[~descriptions]
    if frame.empty or frame["id"].duplicated().any():
        raise ValueError("CSV has no measurements or duplicate primary keys")
    return frame.to_dict(orient="records")


SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements(
    id INTEGER PRIMARY KEY, subject TEXT, measured_at TEXT, month TEXT NOT NULL,
    scene TEXT NOT NULL, hospital TEXT NOT NULL, cuff_sbp REAL, cuff_dbp REAL,
    est_sbp REAL, est_dbp REAL, historical_model TEXT, historical_strategy TEXT,
    sbp_error REAL, dbp_error REAL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_subject_time ON measurements(subject, measured_at, id);
CREATE INDEX IF NOT EXISTS idx_scene_month ON measurements(scene, month);
CREATE INDEX IF NOT EXISTS idx_hospital_scene ON measurements(hospital, scene);
CREATE INDEX IF NOT EXISTS idx_history ON measurements(historical_model, historical_strategy);
CREATE TABLE IF NOT EXISTS imports(
    sha256 TEXT PRIMARY KEY, source TEXT NOT NULL, rows INTEGER NOT NULL, imported_at TEXT NOT NULL);
"""


def store_rows(records, sha, source_name):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    fields = ("id", "subject", "measured_at", "month", "scene", "hospital", "cuff_sbp",
              "cuff_dbp", "est_sbp", "est_dbp", "historical_model", "historical_strategy",
              "historical_sbp_error", "historical_dbp_error")
    with sqlite3.connect(DB) as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM imports WHERE sha256=?", (sha,)).fetchone():
            return False
        conn.executemany(
            "INSERT OR REPLACE INTO measurements VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [tuple(r[k] for k in fields) + (json.dumps(r, ensure_ascii=False),) for r in records],
        )
        conn.execute("INSERT INTO imports VALUES(?,?,?,?)", (
            sha, source_name, len(records), dt.datetime.now(dt.timezone.utc).isoformat()))
    return True


def source_bytes(path, url=None):
    if url:
        response = requests.get(url, timeout=(5, 60))
        response.raise_for_status()
        return response.content
    return path.read_bytes()


def stage_source(payload, destination):
    omitted = {"subject_name", "operator", "remark", "device_sn", "record_id"}
    rows = read_csv(payload)
    with destination.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            safe = {key: value for key, value in row.items() if key not in omitted}
            subject = clean_text(safe["subject_id"])
            safe["subject_id"] = pseudonym(subject) if subject else ""
            stream.write(json.dumps(safe, ensure_ascii=False) + "\n")
    print(len(rows))


def ingest(path, url=None, kafka=None):
    payload = source_bytes(path, url)
    sha = hashlib.sha256(payload).hexdigest()
    records = [clean(row) for row in read_csv(payload)]
    if kafka:
        from confluent_kafka import Producer

        failures = []
        producer = Producer({"bootstrap.servers": kafka, "enable.idempotence": True, "delivery.timeout.ms": 20000})
        for row in records:
            producer.produce("pulse-bp-measurements", key=str(row["id"]),
                             value=json.dumps(row, ensure_ascii=False).encode("utf-8"),
                             on_delivery=lambda error, _: failures.append(str(error)) if error else None)
            producer.poll(0)
        if producer.flush(25) or failures:
            raise RuntimeError(f"Kafka delivery incomplete: {failures[:3]}")
    changed = store_rows(records, sha, "csv-api" if url else path.name)
    print(json.dumps({"records": len(records), "sha256": sha, "new_import": changed}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=Path, default=SOURCE)
    parser.add_argument("--url")
    parser.add_argument("--kafka")
    parser.add_argument("--stage", type=Path, help="Write de-identified NDJSON for the Flume spool")
    args = parser.parse_args()
    if args.stage:
        stage_source(source_bytes(args.csv, args.url), args.stage)
    else:
        ingest(args.csv, args.url, args.kafka)
