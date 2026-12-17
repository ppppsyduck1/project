"""Participant-disjoint source pretraining, target fine-tuning and evaluation."""
import argparse
from collections import Counter
import copy
import json
import math
import os
from pathlib import Path
import sqlite3

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset, WeightedRandomSampler

from pipeline import CATEGORIES, DB, OUTPUT, PHYSIO

ARCHITECTURES = ("LSTM", "GRU", "TCN", "Transformer", "BiLSTM", "InceptionTime")
STRATEGIES = ("冻结主干", "渐进解冻", "知识蒸馏", "低秩适配器")
TARGET = "家庭自测"
REPORT = OUTPUT / "evaluation.json"
CHECKPOINT = OUTPUT / "best.pt"
WIDTH = 16


class Encoder(nn.Module):
    def __init__(self, architecture):
        super().__init__()
        self.architecture = architecture
        self.stem = nn.Linear(1, WIDTH)
        if architecture in {"LSTM", "BiLSTM", "GRU"}:
            kind = nn.GRU if architecture == "GRU" else nn.LSTM
            self.temporal = kind(WIDTH, WIDTH // 2 if architecture == "BiLSTM" else WIDTH,
                                 batch_first=True, bidirectional=architecture == "BiLSTM")
        elif architecture == "TCN":
            self.temporal = nn.ModuleList(nn.Conv1d(WIDTH, WIDTH, 3, dilation=d) for d in (1, 2, 4))
        elif architecture == "InceptionTime":
            self.temporal = nn.ModuleList(nn.Conv1d(WIDTH, WIDTH // 4, k, padding=k // 2) for k in (1, 3, 5, 9))
        else:
            self.position = nn.Parameter(torch.empty(48, WIDTH))
            nn.init.normal_(self.position, std=0.02)
            layer = nn.TransformerEncoderLayer(WIDTH, 4, 32, dropout=0.1, batch_first=True, norm_first=True)
            self.temporal = nn.TransformerEncoder(layer, 1, enable_nested_tensor=False)

    def forward(self, wave):
        x = self.stem(wave.unsqueeze(-1))
        if self.architecture in {"LSTM", "GRU", "BiLSTM"}:
            return self.temporal(x)[0].mean(dim=1)
        if self.architecture == "Transformer":
            return self.temporal(x + self.position).mean(dim=1)
        x = x.transpose(1, 2)
        if self.architecture == "InceptionTime":
            return torch.cat([layer(x).relu() for layer in self.temporal], dim=1).mean(dim=2)
        for layer in self.temporal:
            x = x + layer(nn.functional.pad(x, (2 * layer.dilation[0], 0))).relu()
        return x.mean(dim=2)


class Estimator(nn.Module):
    def __init__(self, architecture, features, adapter=False):
        super().__init__()
        self.encoder = Encoder(architecture)
        self.adapter = nn.Sequential(nn.Linear(WIDTH, 4, bias=False), nn.Linear(4, WIDTH, bias=False)) if adapter else None
        if self.adapter:
            nn.init.zeros_(self.adapter[-1].weight)
        self.head = nn.Sequential(nn.Linear(WIDTH + features, 32), nn.GELU(), nn.Linear(32, 2))

    def forward(self, wave, attributes):
        signal = self.encoder(wave)
        if self.adapter:
            signal = signal + self.adapter(signal)
        return self.head(torch.cat((signal, attributes), dim=1))


def fit_preprocess(rows):
    stats = {}
    for field in PHYSIO:
        values = np.array([r[field] for r in rows if r[field] is not None])
        stats[field] = [float(np.median(values)), max(float(values.std()), 1e-5)] if len(values) else [0.0, 1.0]
    return {
        "stats": stats,
        "categories": {field: sorted({r[field] for r in rows if r[field]}) for field in CATEGORIES},
        "wave_mean": float(np.array([r["wave"] for r in rows]).mean()),
        "wave_std": max(float(np.array([r["wave"] for r in rows]).std()), 1e-5),
    }


def tensors(rows, preprocess):
    waves = (np.array([r["wave"] for r in rows], dtype=np.float32) - preprocess["wave_mean"]) / preprocess["wave_std"]
    matrix = []
    for row in rows:
        values = []
        for field, (median, std) in preprocess["stats"].items():
            value = row[field]
            values.extend((0 if value is None else (value - median) / std, float(value is None)))
        for field, vocabulary in preprocess["categories"].items():
            values.extend(float(row[field] == category) for category in vocabulary)
            values.append(float(row[field] not in vocabulary))
        matrix.append(values)
    return torch.from_numpy(waves), torch.tensor(matrix, dtype=torch.float32)


def labels(rows):
    return torch.tensor([[r["cuff_sbp"], r["cuff_dbp"]] for r in rows], dtype=torch.float32)


def balanced_loader(inputs, targets, rows, seed):
    strata = [(r["scene"], int(r["cuff_sbp"] // 20)) for r in rows]
    counts = Counter(strata)
    weights = [1 / math.sqrt(counts[group]) for group in strata]
    sampler = WeightedRandomSampler(weights, len(rows), generator=torch.Generator().manual_seed(seed))
    return DataLoader(TensorDataset(*inputs, targets), batch_size=128, sampler=sampler)


def predict(model, inputs, device):
    model.eval()
    with torch.no_grad():
        return torch.cat([model(x.to(device), y.to(device)).cpu()
                          for x, y in zip(*(part.split(256) for part in inputs))])


def fit(model, loader, epochs, device, strategy="", teacher=None, validation=None):
    model.to(device)
    if strategy in ("冻结主干", "渐进解冻", "低秩适配器"):
        model.encoder.requires_grad_(False)
    optimizer = torch.optim.AdamW([
        {"params": model.encoder.parameters(), "lr": 0.0008 if strategy else 0.003},
        {"params": [p for key, p in model.named_parameters() if not key.startswith("encoder.")], "lr": 0.004},
    ])
    best_state, best_mae = None, math.inf
    for epoch in range(epochs):
        if strategy == "渐进解冻":
            if epoch >= max(1, epochs // 3):
                model.encoder.temporal.requires_grad_(True)
            if epoch >= max(2, 2 * epochs // 3):
                model.encoder.requires_grad_(True)
        model.train()
        for wave, attributes, expected in loader:
            wave, attributes, expected = (part.to(device) for part in (wave, attributes, expected))
            optimizer.zero_grad()
            estimate = model(wave, attributes)
            loss = nn.functional.smooth_l1_loss(estimate, expected)
            if teacher is not None:
                with torch.no_grad():
                    distilled = teacher(wave, attributes)
                loss = 0.8 * loss + 0.2 * nn.functional.smooth_l1_loss(estimate, distilled)
            loss.backward()
            optimizer.step()
        if validation is not None:
            mae = (predict(model, validation[0], device) - validation[1]).abs().mean().item()
            if mae < best_mae:
                best_state, best_mae = copy.deepcopy(model.state_dict()), mae
    if best_state is not None:
        model.load_state_dict(best_state)
    return best_mae


def metrics(errors):
    values = np.asarray(errors, dtype=float)
    percent = [float(np.mean(np.abs(values) <= threshold) * 100) for threshold in (5, 10, 15)]
    grade = next((grade for grade, thresholds in (("A", (60, 85, 95)), ("B", (50, 75, 90)),
                 ("C", (40, 65, 85))) if all(p >= t for p, t in zip(percent, thresholds))), "D")
    bias = float(values.mean())
    sd = float(values.std(ddof=1)) if len(values) > 1 else None
    return {"n": len(values), "mae": float(np.abs(values).mean()), "rmse": float(np.sqrt((values ** 2).mean())),
            "bias": bias, "sd": sd, "within": percent, "bhs": grade,
            "aami_5_8": sd is not None and abs(bias) <= 5 and sd <= 8}


def train(args):
    torch.manual_seed(args.seed)
    torch.set_num_threads(args.threads)
    device = torch.device(args.device)
    with sqlite3.connect(DB) as connection:
        rows = [json.loads(item[0]) for item in connection.execute("SELECT data FROM measurements ORDER BY id")]
        sources = [item[0] for item in connection.execute("SELECT sha256 FROM imports ORDER BY sha256")]
    eligible = [r for r in rows if r["subject"] and r["wave"] and r["cuff_sbp"] is not None and r["cuff_dbp"] is not None]
    subjects = sorted({r["subject"] for r in eligible})
    np.random.default_rng(args.seed).shuffle(subjects)
    first, second = int(len(subjects) * 0.6), int(len(subjects) * 0.8)
    groups = [set(subjects[:first]), set(subjects[first:second]), set(subjects[second:])]
    training = [r for r in eligible if r["subject"] in groups[0]]
    source = [r for r in training if r["scene"] not in (TARGET, "未知")]
    target = [r for r in training if r["scene"] == TARGET]
    val = [r for r in eligible if r["subject"] in groups[1] and r["scene"] == TARGET]
    test = [r for r in eligible if r["subject"] in groups[2] and r["scene"] == TARGET]
    cohorts = {"source_train": source, "target_train": target, "target_val": val, "target_test": test}
    if any(not cohort for cohort in cohorts.values()):
        raise ValueError("Empty source or target cohort")
    prep = fit_preprocess(training)
    center, scale = labels(source).mean(dim=0), labels(source).std(dim=0)
    val_x, val_y = tensors(val, prep), labels(val)
    test_x, test_y = tensors(test, prep), labels(test)
    validation = (val_x, (val_y - center) / scale)
    features = val_x[1].shape[1]
    results, best_key, best_model = [], None, None
    for architecture in args.architectures:
        print(f"Training {architecture}", flush=True)
        baseline = Estimator(architecture, features)
        fit(baseline, balanced_loader(tensors(source, prep), (labels(source) - center) / scale,
                                    source, args.seed), args.source_epochs, device)
        teacher = copy.deepcopy(baseline).eval()
        for strategy in ("源域预训练", *STRATEGIES):
            if strategy == "源域预训练":
                model = baseline
            else:
                model = Estimator(architecture, features, strategy == "低秩适配器")
                model.load_state_dict(baseline.state_dict(), strict=model.adapter is None)
                if strategy == "知识蒸馏":
                    # Initialize the student independently and supervise it with the frozen source teacher.
                    model = Estimator(architecture, features)
                fit(model, balanced_loader(tensors(target, prep), (labels(target) - center) / scale,
                                          target, args.seed), args.epochs, device, strategy,
                    teacher if strategy == "知识蒸馏" else None, validation)
            val_pred = predict(model, val_x, device) * scale + center
            val_mae = (val_pred - val_y).abs().mean().item()
            test_pred = predict(model, test_x, device) * scale + center
            error = (test_pred - test_y).numpy()
            result = {"architecture": architecture, "strategy": strategy, "val_mae": val_mae,
                      "sbp": metrics(error[:, 0]), "dbp": metrics(error[:, 1])}
            results.append(result)
            print(f"  {strategy}: validation MAE {val_mae:.3f}", flush=True)
            if best_key is None or val_mae < best_key["val_mae"]:
                best_key = result
                best_model = {
                    "architecture": architecture, "strategy": strategy, "features": features,
                    "adapter": model.adapter is not None, "preprocess": prep, "center": center, "scale": scale,
                    "state": {key: value.cpu().clone() for key, value in model.state_dict().items()},
                }
    report = {
        "target_scene": TARGET, "input_rows": len(rows), "eligible_rows": len(eligible),
        "seed": args.seed, "settings": {"source_epochs": args.source_epochs, "finetune_epochs": args.epochs, "device": args.device},
        "source_sha256": sources, "cohorts": {key: {"rows": len(rows), "subjects": len({r["subject"] for r in rows})}
                                            for key, rows in cohorts.items()},
        "best": best_key, "experiments": results,
    }
    checkpoint_temp = CHECKPOINT.with_suffix(".tmp")
    torch.save(best_model, checkpoint_temp)
    checkpoint_temp.replace(CHECKPOINT)
    report_temp = REPORT.with_suffix(".tmp")
    report_temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report_temp.replace(REPORT)
    print(json.dumps({"best": best_key, "report": str(REPORT)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--source-epochs", type=int, default=6)
    parser.add_argument("--threads", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--architectures", nargs="+", choices=ARCHITECTURES, default=ARCHITECTURES)
    train(parser.parse_args())
