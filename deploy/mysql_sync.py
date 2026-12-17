"""Transactionally publish Spark aggregates and the independently evaluated model results."""
import argparse
import json
import os
from pathlib import Path

import mysql.connector

OUTPUT = Path(__file__).resolve().parents[1] / "output"


def publish(path, host, port):
    groups = json.loads((path / "warehouse-groups.json").read_text(encoding="utf-8"))
    hive_groups = {}
    for line in (path / "hive-groups.tsv").read_text(encoding="utf-8").splitlines():
        hospital, scene, count = line.split("\t")
        hive_groups[hospital, scene] = int(count)
    if hive_groups != {(g["hospital"], g["scene"]): g["count"] for g in groups}:
        raise ValueError("Hive and Spark institution counts differ")
    report = json.loads((path / "evaluation.json").read_text(encoding="utf-8"))
    db = mysql.connector.connect(host=host, port=port, user="pulse",
                                 password=os.environ["BP_MYSQL_PASSWORD"], database="pulse_bp")
    try:
        cursor = db.cursor()
        cursor.execute("DELETE FROM institution_scene")
        cursor.executemany("INSERT INTO institution_scene (hospital,scene,n) VALUES (%s,%s,%s)",
                           [(hospital, scene, count) for (hospital, scene), count in hive_groups.items()])
        cursor.execute("DELETE FROM model_evaluation")
        cursor.executemany("INSERT INTO model_evaluation VALUES (%s,%s,%s,%s,%s,%s)",
                           [(r["architecture"], r["strategy"], r["val_mae"], r["sbp"]["mae"],
                             r["dbp"]["mae"], json.dumps(r, ensure_ascii=False)) for r in report["experiments"]])
        cursor.execute("SELECT COUNT(*), SUM(n) FROM institution_scene")
        group_count, row_count = cursor.fetchone()
        if row_count != report["input_rows"]:
            raise ValueError(f"Warehouse/model row totals differ: {row_count} versus {report['input_rows']}")
        cursor.execute("SELECT COUNT(*) FROM model_evaluation")
        model_count = cursor.fetchone()[0]
        db.commit()
        print(f"MYSQL_OK groups={group_count} rows={row_count} experiments={model_count}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13306)
    args = parser.parse_args()
    publish(args.output, args.host, args.port)
