"""Write the thesis from the software design and measured experiment results."""
import json
from pathlib import Path
import sqlite3

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output"
REPORT = json.loads((OUTPUT / "evaluation.json").read_text(encoding="utf-8"))
JMeter = json.loads((OUTPUT / "jmeter-verification.json").read_text(encoding="utf-8-sig"))
PARITY = json.loads((OUTPUT / "tf-verification.json").read_text(encoding="utf-8-sig"))
BEST = REPORT["best"]
TITLE = "基于时序网络微调的脉搏波连续血压估算方法研究"
DOC = Document()
QA = OUTPUT / "thesis-review"
QA.mkdir(exist_ok=True)
PAGES = QA / "contents-pages.json"
with sqlite3.connect(f"{(OUTPUT / 'measurements.sqlite3').as_uri()}?mode=ro", uri=True) as database:
    SCENES = database.execute("SELECT scene, COUNT(*) FROM measurements GROUP BY scene ORDER BY 2 DESC").fetchall()
    DATA_RANGE = database.execute("SELECT min(measured_at), max(measured_at) FROM measurements").fetchone()
    TOTAL_SUBJECTS = database.execute("SELECT count(DISTINCT subject) FROM measurements").fetchone()[0]
assert sum(count for _, count in SCENES) == REPORT["input_rows"]
section = DOC.sections[0]
section.page_width, section.page_height = Cm(21), Cm(29.7)
section.left_margin, section.right_margin = Cm(2.8), Cm(2.6)
section.top_margin, section.bottom_margin = Cm(2.55), Cm(2.3)


def set_font(style, latin, chinese, size, bold=False):
    style.font.name, style.font.size, style.font.bold = latin, Pt(size), bold
    style.font.color.rgb = RGBColor(0, 0, 0)
    fonts = style.element.get_or_add_rPr().rFonts
    fonts.set(qn("w:eastAsia"), chinese)
    for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme", "csTheme"):
        fonts.attrib.pop(qn("w:" + attribute), None)


styles = DOC.styles
set_font(styles["Normal"], "Times New Roman", "宋体", 11)
set_font(styles["Title"], "Times New Roman", "黑体", 25, True)
set_font(styles["Heading 1"], "Times New Roman", "黑体", 17, True)
set_font(styles["Heading 2"], "Times New Roman", "黑体", 13, True)
title_properties = styles["Title"].element.get_or_add_pPr()
for border in title_properties.findall(qn("w:pBdr")):
    title_properties.remove(border)
normal_format = styles["Normal"].paragraph_format
normal_format.line_spacing = 1.40
normal_format.space_after = Pt(6)
normal_format.first_line_indent = Pt(22)
for key in ("Title", "Heading 1", "Heading 2"):
    styles[key].paragraph_format.first_line_indent = Pt(0)
    styles[key].paragraph_format.space_before = Pt(10)
    styles[key].paragraph_format.space_after = Pt(8)
for name, size in (("Table Text", 10), ("Table Dense", 9.5), ("Reference", 10), ("Cover Detail", 13),
                   ("Caption CN", 10), ("Contents", 11), ("Equation", 11)):
    style = styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    set_font(style, "Times New Roman", "宋体", size)
    style.paragraph_format.line_spacing = 1.25
    style.paragraph_format.space_after = Pt(3)
styles["Table Dense"].paragraph_format.line_spacing = Pt(13)
styles["Table Dense"].paragraph_format.space_after = Pt(1)

footer = section.footer.paragraphs[0]
footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
footer.paragraph_format.first_line_indent = Pt(0)
number = OxmlElement("w:fldSimple")
number.set(qn("w:instr"), "PAGE")
footer._p.append(number)
section.different_first_page_header_footer = True


def p(text, style=None):
    return DOC.add_paragraph(text, style=style)


def chapter(text):
    heading = DOC.add_heading(text, 1)
    heading.paragraph_format.page_break_before = True


def sub(text):
    DOC.add_heading(text, 2)


def caption(text):
    row = p(text, "Caption CN")
    row.alignment = WD_ALIGN_PARAGRAPH.CENTER
    row.paragraph_format.keep_with_next = True
    row.paragraph_format.space_before = Pt(8)
    return row


def equation(text):
    row = p(text, "Equation")
    row.alignment = WD_ALIGN_PARAGRAPH.CENTER


def figure(path, label):
    par = DOC.add_paragraph()
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    par.paragraph_format.first_line_indent = Pt(0)
    par.paragraph_format.keep_with_next = True
    par.add_run().add_picture(str(path), width=Cm(14.3))
    caption(label).paragraph_format.keep_with_next = False


def bar_chart(rows, path, unit, labels, colors, axis_max, ticks):
    canvas = Image.new("RGB", (1300, 150 + 66 * len(rows)), "white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("C:/Windows/Fonts/simhei.ttf", 27)
    small = ImageFont.truetype("C:/Windows/Fonts/simhei.ttf", 22)
    start, span, top = 300, 820, 42
    bottom = top + 66 * len(rows)
    for tick in ticks:
        x = start + round(span * tick / axis_max)
        draw.line((x, top, x, bottom), fill="#d5dce0", width=2)
        draw.text((x, bottom + 13), f"{tick:g}", font=small, fill="#374149", anchor="mt")
    for index, (name, values) in enumerate(rows):
        y = top + index * 66
        draw.text((start - 20, y + 33), name, font=font, fill="#171d23", anchor="rm")
        for series, value in enumerate(values):
            y1 = y + 9 + series * 26 if len(values) > 1 else y + 20
            x = start + max(3, round(span * value / axis_max))
            draw.rectangle((start, y1, x, y1 + 18), fill=colors[series])
            label = f"{value:.2f}" if len(values) > 1 else f"{value:,}"
            draw.text((x + 9, y1 + 9), label, font=small, fill="#171d23", anchor="lm")
    if labels:
        for i, label in enumerate(labels):
            x = start + i * 240
            draw.rectangle((x, bottom + 47, x + 29, bottom + 65), fill=colors[i])
            draw.text((x + 40, bottom + 43), label, font=small, fill="#171d23")
    draw.text((1220, bottom + 43), unit, font=small, fill="#374149", anchor="rt")
    canvas.save(path)


def table(headers, rows, widths=None, text_style="Table Text"):
    result = DOC.add_table(rows=1, cols=len(headers))
    result.style = "Table Grid"
    if widths:
        result.autofit = False
        for col, width in zip(result.columns, widths):
            col.width = Cm(width)
    for index, values in enumerate([headers, *rows]):
        row = result.rows[0] if index == 0 else result.add_row()
        if index == 0:
            row._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for col_index, (cell, value) in enumerate(zip(row.cells, values)):
            if widths:
                cell.width = Cm(widths[col_index])
            par = cell.paragraphs[0]
            par.style = text_style
            if col_index and (isinstance(value, (float, int)) or str(value).replace(".", "", 1).isdigit()):
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            par.add_run(str(value)).bold = index == 0
            if index == 0:
                shade = OxmlElement("w:shd")
                shade.set(qn("w:fill"), "E4ECEB")
                cell._tc.get_or_add_tcPr().append(shade)
    p("", "Table Text")


cover = p("本科毕业设计论文", "Cover Detail")
cover.paragraph_format.space_before = Pt(112)
cover.alignment = WD_ALIGN_PARAGRAPH.CENTER
title = p("基于时序网络微调的\n脉搏波连续血压估算方法研究", "Title")
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
title.paragraph_format.space_before = Pt(27)
title.paragraph_format.space_after = Pt(55)
for label in ("学校及学院", "专业及班级", "学生姓名", "学生学号", "指导教师"):
    entry = p(f"{label}    ____________________", "Cover Detail")
    entry.alignment = WD_ALIGN_PARAGRAPH.CENTER
    entry.paragraph_format.space_after = Pt(19)

chapter("摘要")
p("脉搏波可在非侵入条件下获取，但不同测量场景存在样本分布差异。本文实现一套从测量数据采集、分布式仓库、时序特征工程到估算服务的毕业设计系统，研究源域预训练和目标域微调对袖带收缩压与舒张压估算的影响。系统仅使用给定 CSV 的 14,872 条测量记录。")
p("采集阶段对直接标识符和自由文本进行剥离，采用 Flume、Kafka、HDFS、Spark 与 Hive 实现数据入库。针对 48 点脉搏波序列、血流动力学特征和场景变量，训练六种时序架构，并比较冻结主干、渐进解冻、知识蒸馏与低秩适配器。训练、验证和测试按受试者分开，家庭自测作为目标域。")
p(f"验证集优选 TCN 与渐进解冻的组合。独立测试包含 {BEST['sbp']['n']} 条配对测量，该组合的收缩压和舒张压 MAE 分别为 {BEST['sbp']['mae']:.2f} mmHg 和 {BEST['dbp']['mae']:.2f} mmHg，BHS 数值分级分别为 {BEST['sbp']['bhs']} 和 {BEST['dbp']['bhs']}。Flask 和 Vue 平台实现数据查询、逐条估算及统计展示。实验支持在原始测量时点进行离线估算研究，连续采样与前瞻性验证仍需相应的数据。")
p("关键词　脉搏波　血压估算　时序网络　迁移学习　分布式数据仓库")
chapter("Abstract")
p("This project develops a pipeline for pulse-wave blood pressure estimation using 14,872 supplied measurements. De-identified records flow through Flume, Kafka, HDFS, Spark and Hive. Six temporal architectures are compared under four fine-tuning strategies with subject-disjoint splits and home measurements as the target domain.")
p("The validation-selected TCN with gradual unfreezing reached systolic and diastolic mean absolute errors of 4.69 and 5.98 mmHg on 747 held-out home measurements. The Flask and Vue application supports review and batch inference at the recorded measurement times.")
p("Keywords  pulse wave, blood pressure estimation, temporal networks, transfer learning, distributed data warehouse")

headings = ("摘要", "Abstract", "第一章 绪论", "第二章 数据治理与分布式仓库",
            "第三章 特征构造与时序网络微调", "第四章 实验结果与讨论", "第五章 系统实现与验证",
            "第六章 结论与后续工作", "参考文献", "附录 A 完整实验结果", "附录 B 系统复现说明", "致谢")
toc = DOC.add_heading("目录", 1)
toc.paragraph_format.page_break_before = True
toc.alignment = WD_ALIGN_PARAGRAPH.CENTER
page_lookup = json.loads(PAGES.read_text(encoding="utf-8")) if PAGES.exists() else {}
for heading in headings:
    row = p(f"{heading}\t{page_lookup.get(heading, '')}", "Contents")
    row.paragraph_format.space_after = Pt(13)
    row.paragraph_format.tab_stops.add_tab_stop(Cm(15.4), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)

chapter("第一章 绪论")
sub("1.1 研究背景")
p("血压评估对于高血压管理具有意义。袖带测量通常给出单次读数，基于脉搏波的估算研究希望利用可重复采集的信号特征获得更多测量时点的信息。脉搏传输时间和脉搏波传导速度与血流动力学有关，其关系也受个体差异、测量条件与模型校准影响［1］。给定档案覆盖不同测量场景，适合检验从多个场景向家庭场景迁移的离线性能。")
sub("1.2 研究问题")
p("研究问题包括三项。第一，将时间、单位和类别不统一的测量记录整理成可追溯仓库。第二，在受试者互斥的条件下比较时序网络及其微调策略。第三，将清洗后的测量、模型结果与可视化页面联通，并基于原始记录验证部署。")
sub("1.3 相关研究")
p("Ding 与 Zhang 综述了利用 PTT 估算血压的生理学依据与校准方法［1］。Mukkamala 等讨论了血管路径、个体校准与长期变化对 PTT 估算的影响［4］。本研究把 CSV 中已经计算的 PWV 和 PTT 视为已提供输入，并结合波形片段及测量场景评价跨场景迁移。")
p("LSTM 以门控状态保留跨时间步信息［5］。TCN 以因果膨胀卷积编码局部与较长时距的模式［6］，InceptionTime 以多尺度卷积并行处理时间序列［7］。本研究在相同数据划分和回归目标下比较相应的轻量编码器。")
sub("1.4 研究范围")
p("血压采用袖带收缩压、舒张压作为监督目标。每条记录提供 48 点特征序列，而设备采样率、历史窗口长度和历史估算值属于记录元数据。系统以现有波形为输入，对原有测量时点分别推理。数据的离散性限制了对测量间隔内血压变化的研究。")

chapter("第二章 数据治理与分布式仓库")
sub("2.1 数据与采集")
p("输入文件包含 51 个字段。表头后的字段解释行通过自增主键校验识别并排除，其余 14,872 条记录使用 CSV 主键管理。受试者编号通过确定性映射脱敏，移除姓名、操作人、设备序列号和自由文本。按内容 SHA-256 记录批次，重复导入同一文件时保持 SQLite 行数与导入批次不变。")
p("Requests 读取授权 CSV 接口，Pandas 解析字段与引用串。脱敏后的逐行 JSON 进入 Flume 的 spooldir 源，进而由 Kafka Sink 写入主题。消费者核对消息数量后写入 HDFS，批次目录沿用内容指纹。文件内的测量场景仍来自同一个附件。")
start, end = (value[:10] for value in DATA_RANGE)
p(f"清洗后识别出 {TOTAL_SUBJECTS} 位受试者，可解析测量日期从 {start} 至 {end}。记录以诊室和家庭自测为主，场景未识别的记录保留在仓库供质量追溯。图 2-1 根据 SQLite 中的全量清洗记录绘制。")
scene_chart = QA / "scene-counts.png"
bar_chart([(name, [count]) for name, count in SCENES], scene_chart, "测量条数", (), ("#3d6482",),
          7000, (0, 1000, 2000, 3000, 4000, 5000, 6000, 7000))
figure(scene_chart, "图 2-1　按清洗后测量场景统计的记录分布")
sub("2.2 清洗规则")
p("类别字段使用显式别名表进行归一，例如 office 归入诊室测量，ABPM 归入 24 小时动态血压，Y 与 true 归入肯定标志。时间解析覆盖 ISO、日期分隔符变体、中文时间和 Unix 秒或毫秒时间戳，统一转换至东八区。血压单位统一为 mmHg，对 kPa 使用换算系数，另处理采样率大小写及 PTT 数字前的货币符号。")
p("超出预设数据质量边界的数值置空。历史误差由清洗后的估算值减袖带参考值重新计算，并保留有意义的负号。仅保留由 48 个有限值组成的波形供时序模型使用。缺少测量时间的记录进入 unknown 分区，仍可参与不依赖时点的质量统计。")
sub("2.3 存储设计")
caption("表 2-1　数据存储与查询组织")
table(("存储", "数据内容", "查询组织"), [
    ("HDFS / Hive", "测量事实与特征向量", "按测量月与场景分区的 Parquet"),
    ("MySQL", "机构和场景汇总、模型评估", "联合主键与验证误差索引"),
    ("SQLite", "已脱敏测量和导入批次", "受试者时间、机构场景和模型索引"),
])
p("Spark 对洗净记录做重新分区及分区内排序，再将 Spark SQL 与 MLlib 计算所得的向量写入 HDFS。Hive 注册两张外部表，按分区查询波形、参考值或特征。仓库描述性特征与实验拟合参数分别管理。")
sub("2.4 隐私字段与网络地址核查")
p("重新逐项检查原 CSV 的表头、说明行、14,872 条记录及其全部 51 列。检查覆盖纯文本、自由备注和衍生 JSON 中的字段名及文本值。通过 IPv4 和 IPv6 候选检测与地址格式校验，未发现有效的 IPv4、IPv6 文本地址，也未发现 IP 地址字段。系统部署使用的本地回环地址属于运行配置。")
p("原文件中的姓名、受试者编号、操作人、设备序列号及备注仍须按标识信息管理。采集侧剥离姓名、操作人、序列号及自由文本，受试者编号用一致的伪名替换以支持分组与追溯。论文展示统计量及评估指标，附录保留文件指纹以标定数据版本。")

chapter("第三章 特征构造与时序网络微调")
sub("3.1 特征处理")
p("每条样本由 48 点脉搏波特征序列和静态属性组成。静态属性包括身高、体重、BMI、PWV、PTT、心率、HRV、增强指数及可解析的衍生特征。仅对白名单特征访问衍生 JSON。袖带标签、历史估算、误差统计与受试者编号排除在预测输入之外。")
p("实验只用训练受试者记录拟合特征词典、物理量中位数、标准差与波形标准化参数。训练与推理共享同一组参数。数值缺失以训练中位数对应的标准化值填补，并追加缺失指示。场景、体位、时段与受试者分类特征使用固定词典编码。")
equation("x′ = (x − mₜᵣₐᵢₙ) / max(sₜᵣₐᵢₙ, ε)　　（3-1）")
p("式（3-1）中，m 为训练记录的中位数，s 为训练记录的标准差，ε 用于限制分母下限。波形按训练波形整体均值及标准差缩放。回归目标用源域参考血压的均值和标准差缩放，输出再逆变换回 mmHg。")
sub("3.2 样本划分及训练设置")
p(f"从 {REPORT['eligible_rows']:,} 条具备匿名主体、有效波形和双参考标签的记录中，按受试者划分约 60%、20% 和 20% 三组。源域和目标域训练共享训练受试者名单，而目标域验证和测试使用其余独立受试者。训练以场景和袖带收缩压 20 mmHg 区间划分权重组，按组样本数平方根的倒数加权重采样现有记录。")
caption("表 3-1　训练、验证及测试样本")
table(("数据用途", "测量条数", "受试者数"), [
    (label, REPORT["cohorts"][key]["rows"], REPORT["cohorts"][key]["subjects"])
    for label, key in (("已知非家庭源域训练", "source_train"), ("家庭自测微调", "target_train"),
                      ("家庭自测验证", "target_val"), ("家庭自测测试", "target_test"))
])
sub("3.3 网络与优化")
p("分别训练 LSTM、GRU、TCN、Transformer、BiLSTM 和 InceptionTime 六种编码器。TCN 由核宽为 3、膨胀率为 1、2、4 的因果卷积残差层构成。编码器对时间维聚合后与静态属性拼接，由回归头共同输出标准化的收缩压和舒张压。训练采用 AdamW 与 Smooth L1。")
p("冻结主干只更新回归头。渐进解冻先训练回归头，再释放时序层及其余编码器参数。蒸馏组合真实标签和源域教师输出，权重分别为 0.8 与 0.2。低秩适配利用秩为 4 的残差映射更新输出表征。InceptionTime 配置借鉴多尺度卷积思想，采用单个并行卷积模块。")
p(f"每种架构含 1 个源域基线和 4 个微调配置，源域训练 6 个轮次，微调 5 个轮次。训练批量为 128，随机种子为 {REPORT['seed']}。源域编码器学习率为 0.003，微调编码器为 0.0008，回归头在两个阶段均为 0.004。微调阶段以标准化尺度 MAE 保存最佳轮次，最终配置依据转换回 mmHg 后的验证集双任务平均 MAE 选定。")

chapter("第四章 实验结果与讨论")
sub("4.1 评价指标")
p("有符号误差为估算值减袖带参考值。计算 MAE、RMSE、平均误差和样本标准差，并按绝对误差不超过 5、10 和 15 mmHg 统计累计比例。采用 BHS 数值分级［1］，同时以平均误差绝对值不超过 5 mmHg、标准差不超过 8 mmHg 作离线门槛检验［2］。专用设备验证还要求相应的采集、参考方法与受试者条件［3］。")
equation("MAE = Σ|eᵢ| / n　　　RMSE = √(Σeᵢ² / n)　　（4-1）")
equation("Bias = Σeᵢ / n　　　SD = √[Σ(eᵢ − Bias)² / (n − 1)]　　（4-2）")
p("eᵢ 表示第 i 条配对测量的有符号误差，n 表示有效配对数。训练期间用收缩压和舒张压 MAE 的等权平均选择配置。BHS 的 A、B、C 分级分别要求三个累计比例达到 60/85/95%、50/75/90%、40/65/85%，其余为 D。")
sub("4.2 独立测试")
caption("表 4-1　验证集优选配置在家庭自测测试集的误差")
table(("目标", "MAE", "RMSE", "均值误差", "误差 SD", "≤5 / 10 / 15 比例", "BHS"), [
    (label, f"{data['mae']:.2f}", f"{data['rmse']:.2f}", f"{data['bias']:.2f}", f"{data['sd']:.2f}",
     " / ".join(f"{n:.1f}%" for n in data["within"]), data["bhs"])
    for label, data in (("收缩压", BEST["sbp"]), ("舒张压", BEST["dbp"]))
], (1.8, 1.5, 1.5, 2.2, 1.9, 5.0, 1.4))
p("表中误差以 mmHg 计。TCN 渐进解冻以 5.55 mmHg 的验证集双任务平均 MAE 取得最优。配对测试的收缩压 BHS 分级为 A，舒张压为 C。两项均处于本文采用的 5/8 mmHg 离线门槛内。ISO 81060-3 对连续自动测量类型规定了临床研究方法［8］，本研究的结果仅解释为现有配对资料上的离线误差表现。")
sub("4.3 架构对比")
best_by_arch = {}
for result in sorted(REPORT["experiments"], key=lambda result: result["val_mae"]):
    best_by_arch.setdefault(result["architecture"], result)
caption("表 4-2　各架构验证优选配置的比较")
table(("架构", "验证优选配置", "验证 MAE", "测试 SBP MAE", "测试 DBP MAE"), [
    (key, r["strategy"], f"{r['val_mae']:.2f}", f"{r['sbp']['mae']:.2f}", f"{r['dbp']['mae']:.2f}")
    for key, r in best_by_arch.items()
])
p("对各架构按验证表现独立选配置后统一报告测试结果。误差差距较小，且只做了一次固定受试者划分。各方案的误差统计可由评估文件复算，跨站点外部数据和重复划分将有助于检验结果稳定性。")
model_chart = QA / "model-mae.png"
bar_chart([(name, [r["sbp"]["mae"], r["dbp"]["mae"]]) for name, r in best_by_arch.items()], model_chart,
          "mmHg", ("收缩压 MAE", "舒张压 MAE"), ("#365b75", "#849caa"), 8, tuple(range(9)))
figure(model_chart, "图 4-1　各架构的验证优选配置在留出集上的 MAE")
sub("4.4 微调作用与误差解释")
base = next(r for r in REPORT["experiments"] if r["architecture"] == "TCN" and r["strategy"] == "源域预训练")
frozen = next(r for r in REPORT["experiments"] if r["architecture"] == "TCN" and r["strategy"] == "冻结主干")
distilled = next(r for r in REPORT["experiments"] if r["architecture"] == "TCN" and r["strategy"] == "知识蒸馏")
p(f"TCN 源域基线的验证 MAE 为 {base['val_mae']:.3f} mmHg，渐进解冻后为 {BEST['val_mae']:.3f} mmHg，降低 {(1-BEST['val_mae']/base['val_mae'])*100:.1f}%。留出集收缩压 MAE 由 {base['sbp']['mae']:.2f} 降至 {BEST['sbp']['mae']:.2f} mmHg。冻结主干的留出集舒张压 MAE 为 {frozen['dbp']['mae']:.2f} mmHg，略低于渐进解冻的 {BEST['dbp']['mae']:.2f} mmHg。两种配置选优结果的差异来自评价目标不同。")
p(f"TCN 蒸馏配置的验证 MAE 为 {distilled['val_mae']:.3f} mmHg，高于源域基线。当前蒸馏实验等权考察两种血压目标，且学生模型使用独立初始化。该结果支持继续比较教师权重、初始化与微调轮次。48 位测试受试者存在重复记录，当前分析以测量为统计单位，适合表述本批次误差；受试者层面的不确定性仍需聚类分析。")

chapter("第五章 系统实现与验证")
sub("5.1 服务与界面")
p("Flask 以匿名受试者编号查询既有记录，加载本地训练的最优权重，并按测量时间返回批量估算与误差。一次请求最多接受 120 条记录 ID。请求中的记录 ID 必须存在，服务器从数据库读取波形及已清洗属性，避免引入外部填充样本。Vue Router 管理三页导航，Vue 响应式状态与 Axios 管理数据请求，Element Plus 提供表格及选择控件，ECharts 展示曲线、血压分布、误差分布与机构热力。")
sub("5.2 部署与性能")
p(f"通过 Docker 在 WSL Linux 中部署 Flask、MySQL 和 Nginx，HTTP 入口绑定本地回环地址。后端读取 SQLite 测量数据并从 MySQL 获取与 Hive 核对一致的 Spark 机构聚合。独立 GPU 服务在本机 RTX 4060 上加载同一模型权重，TensorFlow 对相同 {PARITY['held_out_records']} 条留出记录逐条复算 TCN，最大输出差异约为 {PARITY['max_abs_delta_mmhg']:.7f} mmHg。")
caption("表 5-1　数据链路、浏览器与接口验收")
table(("检查项", "实测结果"), [
    ("摄取链路", "Flume、Kafka、HDFS 传递 14,872 条脱敏记录"),
    ("仓库核对", "Hive 测量表和特征表均查得 14,872 条"),
    ("集群核对", "同一主机的两个 Spark Worker 和两个 HDFS DataNode 验证通过"),
    ("分析库", "MySQL 共 40 个机构场景组合、30 组模型评估"),
    ("浏览器操作", "一个匿名受试者的 86 条记录完成批量推理"),
    ("JMeter 压测", f"{JMeter['samples']} 次请求、{JMeter['errors']} 次失败，P50 {JMeter['p50_ms']} ms，P95 {JMeter['p95_ms']} ms"),
])
p("性能数据来自本机热启动时的短时测试，测试线程数为 4。查询使用索引与分区过滤，批量推理减少模型调用次数。浏览器提供原始参考值、估算值和有符号误差，支持直接检查配对测量结果。")
sub("5.3 服务输入输出和异常处理")
caption("表 5-2　主要接口及职责")
table(("接口", "用途"), [
    ("GET /api/summary", "返回测量分布、误差和机构场景聚合"),
    ("GET /api/subjects", "按匿名编号查找受试者"),
    ("GET /api/records/<id>", "查询单条记录及脉搏波特征"),
    ("POST /api/estimate", "使用既有记录 ID 批量生成双血压估算"),
    ("GET /api/evaluation", "返回实验配置、验证与独立测试结果"),
], (6.0, 9.3))
p("接口联调还覆盖了重复导入与空请求。重复导入保留相同批次指纹和计数。对空的估算记录编号列表，接口返回 HTTP 400。前端使用同一组匿名编号关联测量、波形和估算结果。")

chapter("第六章 结论与后续工作")
p("本文实现了原始 CSV 到脱敏采集、分布式存储、时序建模、模型服务和网页交互的全流程。在家庭自测留出组上，按验证结果选出的 TCN 渐进解冻配置得到 4.69 mmHg 的收缩压 MAE 和 5.98 mmHg 的舒张压 MAE。研究报告同时给出误差方向、离散程度和分级，便于复核。")
p("对于给定数据，模型能够对已有的有效波形逐次估算。来源文件缺少连续采样流、不同设备的前瞻性对照协议，以及匿名机构对应的可验证地理位置。因此，地域展示以测量机构和场景聚合为依据。对临床使用条件、长间隔或跨设备变化的外推仍需额外证据。")
p("后续研究可采集带同步参考值的连续波形，采用受试者分组重复验证与留机构外部评估，分别检验时间稳定性及跨机构泛化。系统部署可用更长的压测时段和混合查询负载估计服务容量，并按数据权限管理身份映射及测量记录。")
chapter("参考文献")
p("［1］ Ding X, Zhang Y-T. Pulse transit time technique for cuffless unobtrusive blood pressure measurement: from theory to algorithm. Biomedical Engineering Letters, 2019, 9(1): 37–52. https://doi.org/10.1007/s13534-019-00096-x", "Reference")
p("［2］ Validations of blood pressure measuring devices using recognized protocols. Journal of Personalized Medicine, 2023, 13(1): 9. https://doi.org/10.3390/jpm13010009", "Reference")
p("［3］ Cohen J B, et al. Cuffless devices for the measurement of blood pressure. Hypertension, 2026, 83: 876–886. https://doi.org/10.1161/HYP.0000000000000254", "Reference")
p("［4］ Mukkamala R, Hahn J O, Inan O T, et al. Toward ubiquitous blood pressure monitoring via pulse transit time. IEEE Transactions on Biomedical Engineering, 2015, 62(8): 1879–1901. https://doi.org/10.1109/TBME.2015.2441951", "Reference")
p("［5］ Hochreiter S, Schmidhuber J. Long short-term memory. Neural Computation, 1997, 9(8): 1735–1780. https://doi.org/10.1162/neco.1997.9.8.1735", "Reference")
p("［6］ Bai S, Kolter J Z, Koltun V. An empirical evaluation of generic convolutional and recurrent networks for sequence modeling. 2018. https://arxiv.org/abs/1803.01271", "Reference")
p("［7］ Ismail Fawaz H, Lucas B, Forestier G, et al. InceptionTime: Finding AlexNet for time series classification. 2019. https://arxiv.org/abs/1909.04939", "Reference")
p("［8］ International Organization for Standardization. ISO 81060-3:2022. Non-invasive sphygmomanometers. Part 3: Clinical investigation of continuous automated measurement type. https://www.iso.org/standard/71161.html", "Reference")

chapter("附录 A 完整实验结果")
p("表 A-1 列出 30 个配置。验证 MAE 为双血压任务的平均绝对误差。后两列为家庭自测留出集误差，单位均为 mmHg。实验排序以验证集为依据。")
caption("表 A-1　各架构及微调策略的模型评估")
table(("网络", "配置", "验证 MAE", "测试 SBP MAE", "测试 DBP MAE"), [
    (r["architecture"], r["strategy"], f"{r['val_mae']:.3f}", f"{r['sbp']['mae']:.3f}", f"{r['dbp']['mae']:.3f}")
    for r in REPORT["experiments"]
], (3.0, 3.6, 2.5, 3.0, 3.2), "Table Dense")

chapter("附录 B 系统复现说明")
p("数据文件名为 raw_p09_pulse_bp_record.csv。下列十六进制字符串为训练批次对应的 SHA-256 摘要，可用于核对复现输入。")
digest = p(REPORT["source_sha256"][0], "Reference")
digest.paragraph_format.first_line_indent = Pt(0)
caption("表 B-1　复现实验与服务的主要入口")
table(("环节", "入口及产出"), [
    ("来源导入与脱敏", "pipeline.py。写入 SQLite，支持仅导出脱敏摄取文件"),
    ("分布式处理", "deploy/run_warehouse.sh。执行 Kafka、HDFS、Spark 和 Hive 流程"),
    ("模型训练与测试", "modeling.py。写入最优配置权重及 30 组评估 JSON"),
    ("展示与推理", "start.ps1 或 Docker Compose。启动本机服务和浏览器看板"),
    ("功能与性能验证", "verify.py 和 deploy/load.jmx。使用原始记录编号调用估算接口"),
], (4.0, 11.3))
p("复现步骤从导入原 CSV 开始，完成清洗与入库后运行建模，再启动服务。浏览器先检查仪表盘的测量总数和模型状态，再选择已有受试者记录进行估算。报告可使用原 CSV 指纹、评估配置数及留出记录数核对。")

chapter("致谢")
p("谨向在毕业设计期间给予指导与支持的老师和同学致以谢意。感谢学校提供完成课题所需的学习和实践条件。")

DOC.core_properties.title = TITLE
DOC.core_properties.subject = "本科毕业设计论文"
DOC.save(ROOT / "毕业设计论文定稿.docx")
