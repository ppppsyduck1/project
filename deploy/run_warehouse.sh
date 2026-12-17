#!/usr/bin/env bash
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="${BP_WAREHOUSE_RUNTIME:-$HOME/pulse-bp-runtime}"
export HADOOP_HOME="${HADOOP_HOME:-$HOME/hadoop}"
export SPARK_HOME="${SPARK_HOME:-$HOME/bp_project/spark}"
export HIVE_HOME="${HIVE_HOME:-$HOME/bp_project/hive}"
FLUME_HOME="${FLUME_HOME:-$HOME/bp_project/flume}"
KAFKA_HOME="${KAFKA_HOME:-$HOME/kafka}"
export JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-11-openjdk-amd64}"
export HADOOP_CONF_DIR="$RUN/conf"
export HADOOP_LOG_DIR="$RUN/logs"
export HADOOP_PID_DIR="$RUN"
export HADOOP_HEAPSIZE_MAX=384
export PYSPARK_PYTHON="${BP_SPARK_PYTHON:-$RUN/py312/bin/python}"
export PYTHONPATH="$PROJECT${PYTHONPATH:+:$PYTHONPATH}"
export SPARK_LOCAL_IP=127.0.0.1
export KAFKA_HEAP_OPTS="-Xms128m -Xmx384m"
export PATH="$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH"
BASE=hdfs://127.0.0.1:19000/pulse_bp
BOOTSTRAP=127.0.0.1:19092
INPUT="$(realpath "${1:-$PROJECT/output/ingress.ndjson}")"
EXPECTED="$(wc -l < "$INPUT")"
REPLICAS=1
if [[ "${BP_EXTRA_DATANODE:-0}" == "1" ]]; then
 REPLICAS=2
fi
mkdir -p "$RUN"/{conf,logs,spool,hive}
cd "$RUN"
cp -n "$HADOOP_HOME/etc/hadoop/"{hadoop-env.sh,log4j.properties} "$HADOOP_CONF_DIR/" || true
cat > "$HADOOP_CONF_DIR/core-site.xml" <<EOF
<configuration>
 <property><name>fs.defaultFS</name><value>hdfs://127.0.0.1:19000</value></property>
</configuration>
EOF
cat > "$HADOOP_CONF_DIR/hdfs-site.xml" <<EOF
<configuration>
 <property><name>dfs.replication</name><value>$REPLICAS</value></property>
 <property><name>dfs.namenode.name.dir</name><value>file://$RUN/nn</value></property>
 <property><name>dfs.datanode.data.dir</name><value>file://$RUN/dn</value></property>
 <property><name>dfs.namenode.http-address</name><value>127.0.0.1:19870</value></property>
 <property><name>dfs.datanode.address</name><value>127.0.0.1:19866</value></property>
 <property><name>dfs.datanode.http.address</name><value>127.0.0.1:19864</value></property>
 <property><name>dfs.datanode.ipc.address</name><value>127.0.0.1:19867</value></property>
 <property><name>dfs.namenode.replication.max-streams</name><value>12</value></property>
 <property><name>dfs.namenode.replication.max-streams-hard-limit</name><value>20</value></property>
 <property><name>dfs.namenode.replication.work.multiplier.per.iteration</name><value>12</value></property>
</configuration>
EOF
if [[ ! -f "$RUN/nn/current/VERSION" ]]; then
 hdfs namenode -format -nonInteractive > "$RUN/logs/hdfs-format.log" 2>&1
fi
hdfs --daemon status namenode >/dev/null 2>&1 || hdfs --daemon start namenode
hdfs --daemon status datanode >/dev/null 2>&1 || hdfs --daemon start datanode
if [[ "${BP_EXTRA_DATANODE:-0}" == "1" ]]; then
 mkdir -p "$RUN/dn2-conf" "$RUN/dn2-pids" "$RUN/dn2-logs"
 cp "$HADOOP_CONF_DIR/"{core-site.xml,hadoop-env.sh,log4j.properties} "$RUN/dn2-conf/"
 sed -e 's@/dn</value>@/dn2</value>@' -e 's/:19866</:19876</' \
     -e 's/:19864</:19874</' -e 's/:19867</:19877</' "$HADOOP_CONF_DIR/hdfs-site.xml" > "$RUN/dn2-conf/hdfs-site.xml"
 (
  export HADOOP_CONF_DIR="$RUN/dn2-conf" HADOOP_PID_DIR="$RUN/dn2-pids" HADOOP_LOG_DIR="$RUN/dn2-logs"
  hdfs --daemon status datanode >/dev/null 2>&1 || hdfs --daemon start datanode
 )
fi
hdfs dfsadmin -safemode wait
hdfs dfs -mkdir -p "$BASE/ingest" "$BASE/metastore"
SOURCE_HASH="$(sha256sum "$INPUT" | cut -d' ' -f1)"
REMOTE_BATCH="$BASE/ingest/$SOURCE_HASH.ndjson"

if ! hdfs dfs -test -e "$REMOTE_BATCH"; then
cat > "$RUN/conf/zookeeper.properties" <<EOF
dataDir=$RUN/zookeeper
clientPort=12181
clientPortAddress=127.0.0.1
admin.enableServer=false
EOF
cat > "$RUN/conf/kafka.properties" <<EOF
broker.id=0
listeners=PLAINTEXT://127.0.0.1:19092
advertised.listeners=PLAINTEXT://127.0.0.1:19092
num.partitions=3
log.dirs=$RUN/kafka
zookeeper.connect=127.0.0.1:12181
offsets.topic.replication.factor=1
transaction.state.log.replication.factor=1
transaction.state.log.min.isr=1
group.initial.rebalance.delay.ms=0
EOF
running() { [[ -f "$RUN/$1.pid" ]] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }
if ! running zookeeper; then
 nohup "$KAFKA_HOME/bin/zookeeper-server-start.sh" "$RUN/conf/zookeeper.properties" > "$RUN/logs/zookeeper.log" 2>&1 </dev/null &
 echo "$!" > "$RUN/zookeeper.pid"
fi
if ! running kafka; then
 nohup "$KAFKA_HOME/bin/kafka-server-start.sh" "$RUN/conf/kafka.properties" > "$RUN/logs/kafka.log" 2>&1 </dev/null &
 echo "$!" > "$RUN/kafka.pid"
fi
for attempt in {1..15}; do
 if timeout 8 "$KAFKA_HOME/bin/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --list > /dev/null 2>&1; then break; fi
 sleep 2
done
TOPIC="pulse-bp-${SOURCE_HASH:0:16}-$(date +%s)"
"$KAFKA_HOME/bin/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --create --topic "$TOPIC" --partitions 3 --replication-factor 1
SPOOL="$RUN/spool/$TOPIC"
mkdir -p "$SPOOL"
cat > "$RUN/conf/flume.conf" <<EOF
p.sources = csv
p.channels = buffer
p.sinks = kafka
p.sources.csv.type = spooldir
p.sources.csv.spoolDir = $SPOOL
p.sources.csv.deserializer.maxLineLength = 65536
p.sources.csv.channels = buffer
p.channels.buffer.type = memory
p.channels.buffer.capacity = 5000
p.channels.buffer.transactionCapacity = 500
p.sinks.kafka.type = org.apache.flume.sink.kafka.KafkaSink
p.sinks.kafka.channel = buffer
p.sinks.kafka.kafka.topic = $TOPIC
p.sinks.kafka.kafka.bootstrap.servers = $BOOTSTRAP
p.sinks.kafka.kafka.producer.acks = all
p.sinks.kafka.flumeBatchSize = 250
EOF
cp "$INPUT" "$SPOOL/.incoming"
mv "$SPOOL/.incoming" "$SPOOL/measurements.ndjson"
env JAVA_OPTS="-Xms96m -Xmx256m" "$FLUME_HOME/bin/flume-ng" agent --name p --conf "$FLUME_HOME/conf" \
 --conf-file "$RUN/conf/flume.conf" -Dflume.root.logger=INFO,console > "$RUN/logs/flume.log" 2>&1 &
FLUME_PID=$!
trap 'kill "$FLUME_PID" 2>/dev/null || true' EXIT
"$KAFKA_HOME/bin/kafka-console-consumer.sh" --bootstrap-server "$BOOTSTRAP" --topic "$TOPIC" \
 --from-beginning --max-messages "$EXPECTED" --timeout-ms 120000 > "$RUN/kafka-batch.ndjson" 2> "$RUN/logs/consume.log"
test "$(wc -l < "$RUN/kafka-batch.ndjson")" -eq "$EXPECTED"
hdfs dfs -put "$RUN/kafka-batch.ndjson" "$REMOTE_BATCH"
printf 'FLUME_KAFKA_HDFS_OK rows=%s topic=%s\n' "$EXPECTED" "$TOPIC"
kill "$FLUME_PID" 2>/dev/null || true
trap - EXIT
elif [[ "${BP_REPLAY:-0}" == "1" ]]; then
 printf 'FLUME_KAFKA_HDFS_REUSE sha256=%s\n' "$SOURCE_HASH"
fi

if [[ "${BP_VERIFY_HIVE_ONLY:-0}" != "1" ]]; then
 SPARK_MASTER='local[4]'
 SPARK_CONF=()
 if [[ "${BP_SPARK_STANDALONE:-0}" == "1" ]]; then
  export SPARK_DAEMON_MEMORY=384m
  SPARK_MASTER='spark://127.0.0.1:17077'
  SPARK_CONF=(--executor-memory 768m --conf spark.executor.cores=1 --conf spark.cores.max=2)
  if ! running spark-master; then
   nohup "$SPARK_HOME/bin/spark-class" org.apache.spark.deploy.master.Master --host 127.0.0.1 \
    --port 17077 --webui-port 17080 > "$RUN/logs/spark-master.log" 2>&1 </dev/null &
   echo "$!" > "$RUN/spark-master.pid"
  fi
  for worker in 1 2; do
   if ! running "spark-worker-$worker"; then
    mkdir -p "$RUN/worker-$worker"
    nohup "$SPARK_HOME/bin/spark-class" org.apache.spark.deploy.worker.Worker --host 127.0.0.1 \
     --port "$((17090+worker))" --webui-port "$((17080+worker))" --cores 1 --memory 1024m \
     --work-dir "$RUN/worker-$worker" "$SPARK_MASTER" > "$RUN/logs/spark-worker-$worker.log" 2>&1 </dev/null &
    echo "$!" > "$RUN/spark-worker-$worker.pid"
   fi
  done
  for attempt in {1..20}; do
   if curl -fsS http://127.0.0.1:17080/json/ | "$PYSPARK_PYTHON" -c \
    'import json,sys; assert json.load(sys.stdin)["aliveworkers"] == 2' 2>/dev/null; then break; fi
   if [[ "$attempt" == 20 ]]; then
    printf 'Spark master did not report both live workers\n' >&2
    exit 1
   fi
   sleep 2
  done
 fi
 "$SPARK_HOME/bin/spark-submit" --master "$SPARK_MASTER" --driver-memory 1g "${SPARK_CONF[@]}" \
  --conf spark.sql.shuffle.partitions=8 --conf spark.ui.enabled=false \
  "$PROJECT/deploy/spark_warehouse.py" --input "$REMOTE_BATCH" --base "$BASE" \
  --expected "$EXPECTED" --pipeline-module "$PROJECT/pipeline.py" --summary "$PROJECT/output/warehouse-groups.json"
else
 hdfs dfs -test -e "$BASE/measurements/_SUCCESS"
 hdfs dfs -test -e "$BASE/features/_SUCCESS"
fi
if [[ "${BP_EXTRA_DATANODE:-0}" == "1" ]]; then
 hdfs dfsadmin -report | tee "$PROJECT/output/hdfs-report.txt"
 grep -q 'Live datanodes (2)' "$PROJECT/output/hdfs-report.txt"
 hdfs dfs -setrep 2 "$REMOTE_BATCH" "$BASE/measurements" "$BASE/features" > "$RUN/logs/hdfs-replication.log"
fi

cat > "$RUN/hive/hive-site.xml" <<EOF
<configuration>
 <property><name>javax.jdo.option.ConnectionURL</name><value>jdbc:derby:;databaseName=$RUN/hive/metastore_db;create=true</value></property>
 <property><name>hive.metastore.warehouse.dir</name><value>$BASE/metastore</value></property>
 <property><name>hive.exec.scratchdir</name><value>$BASE/scratch</value></property>
 <property><name>hive.exec.local.scratchdir</name><value>$RUN/hive/scratch</value></property>
 <property><name>hive.execution.engine</name><value>mr</value></property>
 <property><name>hive.exec.mode.local.auto</name><value>true</value></property>
 <property><name>hive.fetch.task.conversion</name><value>more</value></property>
 <property><name>mapreduce.task.io.sort.mb</name><value>32</value></property>
 <property><name>mapreduce.local.map.tasks.maximum</name><value>1</value></property>
</configuration>
EOF
export HIVE_CONF_DIR="$RUN/hive"
export JAVA_HOME="${BP_HIVE_JAVA:-/usr/lib/jvm/java-8-openjdk-amd64}"
export HADOOP_HEAPSIZE_MAX="${BP_HIVE_HEAP_MB:-1536}"
if [[ ! -d "$RUN/hive/metastore_db" ]]; then
 "$HIVE_HOME/bin/schematool" -dbType derby -initSchema > "$RUN/logs/hive-schema.log" 2>&1
fi
cd "$RUN/hive"
"$HIVE_HOME/bin/hive" --hivevar "base=$BASE" -f "$PROJECT/deploy/warehouse.hql" | tee "$PROJECT/output/hive-validation.txt"
test "$(grep -xc "$EXPECTED" "$PROJECT/output/hive-validation.txt")" -eq 2
"$HIVE_HOME/bin/hive" -S -e "SELECT hospital, scene, COUNT(*) FROM pulse_bp.measurements GROUP BY hospital, scene" \
 > "$PROJECT/output/hive-groups.tsv"
test "$(awk -F '\t' 'NF==3 {total+=$3} END {print total}' "$PROJECT/output/hive-groups.tsv")" -eq "$EXPECTED"
printf 'HIVE_OK rows=%s\n' "$EXPECTED"
if [[ "${BP_EXTRA_DATANODE:-0}" == "1" ]]; then
 for attempt in {1..12}; do
  hdfs fsck /pulse_bp -includeSnapshots > "$PROJECT/output/hdfs-fsck.txt"
  if grep -Eq 'Under-replicated blocks:[[:space:]]+0' "$PROJECT/output/hdfs-fsck.txt"; then
   printf 'HDFS_REPLICAS_OK live_datanodes=2\n'
   break
  fi
  if [[ "$attempt" != 12 ]]; then sleep 6; fi
 done
 grep -Eq 'Under-replicated blocks:[[:space:]]+0' "$PROJECT/output/hdfs-fsck.txt"
fi
