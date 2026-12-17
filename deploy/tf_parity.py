"""Replay actual held-out TCN records in a TensorFlow equivalent of the PyTorch model."""
import argparse
import json
from pathlib import Path

import numpy as np
import tensorflow as tf


def replay(path):
    with np.load(path, allow_pickle=False) as bundle:
        x = tf.convert_to_tensor(bundle["waves"][:, :, None])
        x = tf.linalg.matmul(x, bundle["encoder.stem.weight"].T) + bundle["encoder.stem.bias"]
        for i, dilation in enumerate((1, 2, 4)):
            prefix = f"encoder.temporal.{i}"
            kernel = bundle[f"{prefix}.weight"].transpose(2, 1, 0)
            hidden = tf.nn.conv1d(tf.pad(x, [[0, 0], [2 * dilation, 0], [0, 0]]), kernel,
                                  stride=1, padding="VALID", dilations=dilation)
            x += tf.nn.relu(hidden + bundle[f"{prefix}.bias"])
        x = tf.concat((tf.reduce_mean(x, axis=1), bundle["features"]), axis=1)
        x = tf.nn.gelu(tf.linalg.matmul(x, bundle["head.0.weight"].T) + bundle["head.0.bias"])
        estimates = (tf.linalg.matmul(x, bundle["head.2.weight"].T) + bundle["head.2.bias"]) * bundle["scale"] + bundle["center"]
        deviation = float(tf.reduce_max(tf.abs(estimates - bundle["expected"])))
        if deviation > 0.0001:
            raise RuntimeError(f"Cross-framework deviation {deviation} exceeds 0.0001 mmHg")
        print(json.dumps({"held_out_records": len(bundle["waves"]), "max_abs_delta_mmhg": deviation,
                          "tensorflow": tf.__version__}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    replay(parser.parse_args().bundle)
