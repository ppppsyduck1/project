# 基于时序网络微调的脉搏波血压估算系统

本科毕业设计项目。系统以脉搏波时间序列和基础特征估算收缩压与舒张压，包含分布式仓库、时序模型、Flask API 和 Vue 看板。公开仓库提供源码及复现配置。复现需使用有权处理的同结构数据，并在本地训练。

## 启动和演示

本机 Windows 入口为 <http://127.0.0.1:8787/>。完成首次导入和训练后，可在项目目录启动服务。

```powershell
.\start.ps1
```

首次部署到另一台机器时，安装对应 Python 依赖并下载固定版本前端库。可用 64 位 Python 3.12 或 3.14。Flask/Waitress 使用 CPU PyTorch 也可完成本地推理。

```powershell
python -m pip install -r requirements.txt
.\deploy\fetch_frontend.ps1
# Set BP_PSEUDONYM_KEY to a private value kept stable across imports.
$env:BP_PSEUDONYM_KEY = Read-Host -MaskInput "Local pseudonymization key"
.\start.ps1 -Train -Csv '原始文件绝对路径'
```

系统总览显示参考血压分布与模型对比。数据概览显示机构 × 场景热力及历史误差。估算监控可搜索匿名受试者，查看一条记录的 48 点波形，再点击「估算当前受试者」。页面逐时点显示收缩压、舒张压、袖带参考值和误差。浏览器联调使用了实际 86 条记录。

## 分布式采集与数据库

数据链路为 CSV → Pandas / Requests → Flume → Kafka / ZooKeeper → HDFS → Spark SQL / MLlib → Hive → MySQL 分析表。Flask 通过 SQLite 服务库查询测量和导入状态，通过 MySQL 读取机构汇总。训练只使用本批去标识化记录。

Windows 端可用路径或授权 HTTP 接口逐批导入。相同内容的 SHA-256 已存在时跳过写入，新批次按稳定 CSV 主键写入。单附件验收覆盖首次写入和同文件 HTTP 重复导入，采集层支持不同场景标签和批次。HDFS 保存按指纹命名的批次，当前仓库快照由选定批次重建。

```powershell
# Keep BP_PSEUDONYM_KEY consistent across imports.
python -X utf8 pipeline.py --csv data/raw_p09_pulse_bp_record.csv
python -X utf8 pipeline.py --url http://127.0.0.1:授权端口/measurements.csv
python -X utf8 pipeline.py --stage output/ingress.ndjson
```

WSL 环境已复用 Hadoop 3.3.6、Spark 3.5.1、Hive 3.1.3、Kafka 3.7.0 与 Flume。集群进程使用 `~/pulse-bp-runtime`，与既有 Hadoop 数据目录分开。Spark 使用 Java 11 和项目 Python 3.12，Hive 使用 Java 8。Spark 3.5.1 的兼容环境包含 `pandas<3`、`numpy<2`、`setuptools<81` 和 `requests`。独立目录默认使用 `~/pulse-bp-runtime/py312/bin/python`，可用 `BP_SPARK_PYTHON` 指定。

在 WSL 中进入本项目的 Windows 挂载目录，然后执行：

```bash
BP_EXTRA_DATANODE=1 BP_SPARK_STANDALONE=1 bash deploy/run_warehouse.sh
```

默认 HDFS 服务为 `hdfs://127.0.0.1:19000/pulse_bp`，Kafka 为 `127.0.0.1:19092`。可使用 `BP_VERIFY_HIVE_ONLY=1` 在保留已有表数据的情况下重做 Hive 校验。HDFS 分区文件使用 Parquet/Snappy，数据按月和测量场景组织。Hive 执行两个表的全表计数和指定月份取样。两个 DataNode 和两个 Spark Worker 位于同一台 WSL 主机。

## Docker 与 GPU

在 WSL 中，项目已有独立的 `deploy/.env` 和 MySQL 容器卷。如果在其他环境首次部署，在 `deploy/.env` 设置独立项目密码：

```bash
umask 077
printf 'BP_MYSQL_PASSWORD=%s\nBP_MYSQL_ROOT_PASSWORD=%s\n' \
  "$(openssl rand -hex 22)" "$(openssl rand -hex 28)" > deploy/.env
```

已有环境保留现行密码。仓库执行后启动已有 MySQL，发布真实分析结果，再启动应用：

```bash
docker compose -f deploy/compose.yml --env-file deploy/.env up -d mysql
set -a; . deploy/.env; set +a
~/pulse-bp-runtime/py312/bin/python deploy/mysql_sync.py
BP_BASE_IMAGE=python:3.12-slim docker compose -f deploy/compose.yml --env-file deploy/.env up --build -d api nginx
```

容器入口为 <http://127.0.0.1:8788/>。GPU 推理通过已验证支持 CUDA 的 WSL PyTorch 环境运行：

```bash
BP_DEVICE=cuda PYTHONPATH="$HOME/pulse-bp-runtime/gpu-deps" \
  "$HOME/bp_project/venv/bin/python" app.py --port 8789
```

验证 Docker、Nginx、MySQL 和模型服务可运行 `python verify.py --base http://127.0.0.1:8788`。JMeter 复测命令从原 CSV 已存在的记录获取输入：

```bash
jmeter -n -t deploy/load.jmx -Jport=8788 -JrecordId=1 -l output/jmeter-run.jtl
```

## API

| 路径 | 功能 |
| --- | --- |
| `GET /api/health` | 数据量和权重状态 |
| `GET /api/summary` | 血压分布、记录数、误差直方图、机构热力和来源指纹 |
| `GET /api/subjects?q=<匿名编号前缀>` | 受试者查询 |
| `GET /api/subjects/<匿名编号>/records` | 受试者测量记录 |
| `GET /api/records/<测量编号>` | 单次测量的脱敏详情和波形 |
| `GET /api/evaluation` | 独立测试和验证配置结果 |
| `POST /api/estimate` | 传入已有记录编号，例如 `{"id":1}` 或 `{"ids":[1,2]}` |

## 指导书逐项验收

| 指导书任务 | 实现与验证 | 证据 |
| --- | --- | --- |
| 1 需求、架构、环境和集群 | 五层架构、API 约定、本机 Hadoop 环境 | 本说明，`output/cluster-run.log` |
| 2 采集与清洗 | Requests、Pandas、Flume、Kafka。类别、单位、各式日期、越界和直接标识符处理 | `pipeline.py`、`output/http-verification.json` |
| 3 分布式存储与索引 | HDFS、Hive 两张按月与场景分区的外部表、MySQL 联合主键和索引、SQLite 查询索引 | `deploy/warehouse.hql`、`output/hive-validation.txt`、`output/mysql-verification.txt` |
| 4 时序特征 | Spark 清洗和解析波形及衍生 JSON，MLlib 处理缺失、标准化及分类编码。实验只用训练人群拟合预处理参数 | `deploy/spark_warehouse.py`、`modeling.py` |
| 5 时序网络与微调 | 6 个架构，冻结主干、渐进解冻、知识蒸馏、低秩适配器。按受试者分组和分层重采样 | `output/evaluation.json` |
| 6 估算与评价 | SBP / DBP、偏差与误差、BHS 数值分级、AAMI 5 / 8 离线门槛、TensorFlow 数值复核 | `output/evaluation.json`、`output/tf-verification.json` |
| 7 后端服务与接口 | Flask、MySQL、模型加载、缓存、查询与批量预测 | `app.py`、`output/docker-verification.txt` |
| 8 前端三页 | Vue、Vue Router、响应式状态管理、Element Plus、ECharts、Axios。地域缺少坐标，以机构名称汇总热力 | `frontend/` 和浏览器已验证页面 |
| 9 联调 | 首次导入、重复导入、索引查询、原始波形、预测与非法请求校验 | `verify.py`、`output/http-verification.json` |
| 10 性能与部署 | Spark 重分区与列式压缩，批量推理，Docker、Nginx、Linux、CUDA、JMeter | `output/cluster-run.log`、`output/gpu-verification.json`、`output/jmeter-verification.json` |
| 11 毕业论文 | 论文生成脚本读取本地实验与验证结果 | `deploy/write_thesis.py` |

## 实验口径和当前结果

30 组配置由 6 个源域基线和 24 个微调配置组成。以 704 条家庭自测验证记录选择模型，在另 48 位受试者、747 条家庭自测记录上测试。最优配置为 TCN 加渐进解冻。收缩压 MAE 4.69 mmHg，BHS A；舒张压 MAE 5.98 mmHg，BHS C。两项均满足平均误差绝对值 ≤5 mmHg、样本标准差 ≤8 mmHg 的离线门槛。

数据只支持在原始测量时点估算。BHS / AAMI 数值比较用于离线研究，完整设备验证还要求校准、参考方法、受试者与采集协议。机构和受试者的地理坐标、额外机构接口和实时传感器流均未随附件提供。标准参考见 [BHS 分级与 AAMI 误差表](https://pmc.ncbi.nlm.nih.gov/articles/PMC6431352/) 和 [美国心脏协会无袖带血压验证综述](https://pmc.ncbi.nlm.nih.gov/articles/PMC13335599/)。
