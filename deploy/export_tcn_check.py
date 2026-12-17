"""Export a validation cohort and parameters for TensorFlow inference parity."""
import json
import sqlite3

import numpy as np
import torch

from modeling import CHECKPOINT, REPORT, Estimator, predict, tensors
from pipeline import DB, OUTPUT


checkpoint = torch.load(CHECKPOINT, weights_only=True, map_location="cpu")
if checkpoint["architecture"] != "TCN" or checkpoint["adapter"]:
    raise SystemExit("This cross-framework check expects a TCN checkpoint without a residual adapter.")
report = json.loads(REPORT.read_text(encoding="utf-8"))
with sqlite3.connect(DB) as db:
    rows = [json.loads(row[0]) for row in db.execute("SELECT data FROM measurements ORDER BY id")]
eligible = [r for r in rows if r["subject"] and r["wave"] and r["cuff_sbp"] is not None and r["cuff_dbp"] is not None]
subjects = sorted({r["subject"] for r in eligible})
np.random.default_rng(report["seed"]).shuffle(subjects)
holdout = set(subjects[int(len(subjects) * 0.8):])
test = [r for r in eligible if r["subject"] in holdout and r["scene"] == report["target_scene"]]
assert len(test) == report["cohorts"]["target_test"]["rows"]
model = Estimator("TCN", checkpoint["features"])
model.load_state_dict(checkpoint["state"])
torch.set_num_threads(2)
waves, features = tensors(test, checkpoint["preprocess"])
expected = predict(model, (waves, features), "cpu") * checkpoint["scale"] + checkpoint["center"]
np.savez_compressed(OUTPUT / "tcn-parity.npz", waves=waves.numpy(), features=features.numpy(),
                    expected=expected.numpy(), center=checkpoint["center"].numpy(),
                    scale=checkpoint["scale"].numpy(),
                    **{name: weights.numpy() for name, weights in checkpoint["state"].items()})
