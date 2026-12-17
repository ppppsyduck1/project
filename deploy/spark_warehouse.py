"""Read Flume/Kafka records from HDFS and build the Hive external-table partitions."""
import argparse
import json
from pathlib import Path

from pyspark.ml import Pipeline
from pyspark.ml.feature import Imputer, OneHotEncoder, StandardScaler, StringIndexer, VectorAssembler
from pyspark.sql import SparkSession, functions as F, types as T

from pipeline import BOUNDS, CATEGORIES, PHYSIO, clean

COLS = {
    "id": T.LongType(), "subject": T.StringType(), "measured_at": T.StringType(),
    "hospital": T.StringType(), "source": T.StringType(), "historical_model": T.StringType(),
    "historical_strategy": T.StringType(), "bhs_source_flag": T.StringType(), "aami_source_flag": T.StringType(),
    **{key: T.StringType() for key in CATEGORIES if key != "scene"},
    **{key: T.DoubleType() for key in BOUNDS},
    "historical_sbp_error": T.DoubleType(), "historical_dbp_error": T.DoubleType(),
    "wave": T.ArrayType(T.DoubleType()), "month": T.StringType(), "scene": T.StringType(),
}


def clean_partition(lines):
    for line in lines:
        yield clean(json.loads(line), subject_is_pseudonym=True)


def main(args):
    spark = SparkSession.builder.appName("PulseBP Warehouse").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    spark.sparkContext.addPyFile(args.pipeline_module)
    schema = T.StructType([T.StructField(name, kind) for name, kind in COLS.items()])
    lines = spark.sparkContext.textFile(args.input, minPartitions=4)
    lines = lines.filter(lambda line: line.lstrip().startswith("{"))
    measurements = spark.createDataFrame(lines.mapPartitions(clean_partition), schema).cache()
    n = measurements.count()
    if n != args.expected or measurements.select("id").distinct().count() != n:
        raise ValueError(f"Batch count or key uniqueness failed, expected {args.expected}, got {n}")
    ordered = measurements.repartition(args.partitions, "month", "scene").sortWithinPartitions("hospital", "subject", "measured_at")
    ordered.write.mode("overwrite").option("compression", "snappy").partitionBy("month", "scene").parquet(args.base + "/measurements")

    observed = measurements.agg(*[F.count(field).alias(field) for field in PHYSIO]).first()
    numeric = [field for field in PHYSIO if observed[field]]
    filled = [f"{field}_imputed" for field in numeric]
    indices = [f"{field}_index" for field in CATEGORIES]
    one_hot = [f"{field}_ohe" for field in CATEGORIES]
    wide = measurements.fillna("未知", subset=list(CATEGORIES))
    stages = [
        Imputer(inputCols=numeric, outputCols=filled, strategy="median"),
        VectorAssembler(inputCols=filled, outputCol="numeric_features"),
        StandardScaler(inputCol="numeric_features", outputCol="scaled_features", withMean=True, withStd=True),
        *[StringIndexer(inputCol=field, outputCol=index, handleInvalid="keep")
          for field, index in zip(CATEGORIES, indices)],
        OneHotEncoder(inputCols=indices, outputCols=one_hot, handleInvalid="keep"),
    ]
    from pyspark.ml.functions import vector_to_array

    features = Pipeline(stages=stages).fit(wide).transform(wide)
    features = features.select("id", "wave", "month", "scene",
                               vector_to_array("scaled_features").alias("physio"),
                               *[vector_to_array(key).alias(key) for key in one_hot])
    features.repartition(args.partitions, "month", "scene").write.mode("overwrite").partitionBy(
        "month", "scene").parquet(args.base + "/features")
    groups = measurements.groupBy("hospital", "scene").count().orderBy("hospital", "scene").collect()
    Path(args.summary).write_text(json.dumps([row.asDict() for row in groups], ensure_ascii=False), encoding="utf-8")
    print(f"SPARK_WAREHOUSE_OK rows={n} groups={len(groups)} phy_summaries={len(numeric)}", flush=True)
    spark.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--expected", type=int, required=True)
    parser.add_argument("--summary", required=True)
    parser.add_argument("--pipeline-module", required=True)
    parser.add_argument("--partitions", type=int, default=4)
    main(parser.parse_args())
