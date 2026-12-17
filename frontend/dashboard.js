const { createApp, ref, computed, reactive, onMounted, onBeforeUnmount, watch } = Vue;
const { createRouter, createWebHashHistory } = VueRouter;
const api = axios.create({ timeout: 18000 });
const state = reactive({ summary: null, health: null, report: null, error: "" });
const palette = ["#087f72", "#d27342", "#4492ad", "#91b56b", "#a986a8", "#a9bdbd"];
const count = n => n == null ? "—" : Number(n).toLocaleString("zh-CN");
const dec = n => n == null ? "—" : Number(n).toFixed(2);
const midday = value => value?.slice(0, 16).replace("T", " ") || "未解析";
const errorText = e => e.response?.data?.error || e.message;

const Chart = {
  props: { option: Object, label: String, tall: Boolean },
  template: '<div ref="surface" class="chart" :class="{tall}" role="img" :aria-label="label"></div>',
  setup(props) {
    const surface = ref(null);
    let chart, observer;
    const render = () => chart?.setOption({ color: palette, ...props.option }, true);
    watch(() => props.option, render, { deep: true });
    onMounted(() => {
      chart = echarts.init(surface.value);
      render();
      observer = new ResizeObserver(() => chart.resize());
      observer.observe(surface.value);
    });
    onBeforeUnmount(() => { observer?.disconnect(); chart?.dispose(); });
    return { surface };
  }
};
const xy = (labels, series, unit = "", extra = {}) => ({
  tooltip: { trigger: "axis" }, legend: { bottom: 1, textStyle: { color: "#526d73" } },
  grid: { left: 52, right: 21, bottom: 58, top: 31 },
  xAxis: { type: "category", data: labels, axisLabel: { color: "#526d73", hideOverlap: true } },
  yAxis: { type: "value", name: unit, scale: true, splitLine: { lineStyle: { color: "#e7efef" } } },
  series, ...extra
});
const line = (name, data) => ({ name, type: "line", data, showSymbol: data.length < 3, smooth: false, connectNulls: false });
const bar = (name, data) => ({ name, type: "bar", data, barMaxWidth: 24, itemStyle: { borderRadius: [3, 3, 0, 0] } });
const Stats = {
  props: { items: Array },
  template: '<section class="kpis"><div class="kpi" v-for="item in items" :key="item[0]"><label>{{item[0]}}</label><strong>{{item[1]}}</strong><small>{{item[2]}}</small></div></section>'
};
const Overview = {
  components: { Chart, Stats },
  template: `
    <div class="intro"><div><h1>系统总览</h1><p>脉搏波测量数据、血压分布与模型实验</p></div>
    <span class="period" v-if="summary">{{summary.overview.first_date?.slice(0,10)}} 至 {{summary.overview.last_date?.slice(0,10)}}</span></div>
    <template v-if="summary">
      <Stats :items="kpis"/>
      <div class="grid">
        <section class="card"><h2>月度参考血压</h2><p>清洗后有参考值的测量，按月取均值</p><Chart :option="trend" label="月度收缩压和舒张压折线图"/></section>
        <section class="card"><h2>测量场景</h2><p>按归一后的场景统计记录</p><Chart :option="scene" label="场景分布环图"/></section>
      </div>
      <section class="card"><h2>参考血压分布</h2><p>袖带血压分段计数，单位 mmHg</p><Chart :option="distribution" label="参考收缩压和舒张压分布"/></section>
      <section class="card" v-if="report">
        <h2>独立测试集模型对比</h2><p>各架构取验证集 MAE 最低的配置。测试范围为家庭自测场景。</p>
        <Chart :option="comparison" label="各模型测试集收缩压和舒张压平均绝对误差"/>
        <el-table :data="ranked" class="tool-table" stripe>
          <el-table-column prop="architecture" label="模型" min-width="125"/>
          <el-table-column prop="strategy" label="微调策略" min-width="125"/>
          <el-table-column label="验证 MAE" min-width="105"><template #default="{row}">{{dec(row.val_mae)}}</template></el-table-column>
          <el-table-column label="收缩压 MAE" min-width="110"><template #default="{row}">{{dec(row.sbp.mae)}}</template></el-table-column>
          <el-table-column label="舒张压 MAE" min-width="110"><template #default="{row}">{{dec(row.dbp.mae)}}</template></el-table-column>
          <el-table-column label="BHS 收缩压 / 舒张压" min-width="155"><template #default="{row}">{{row.sbp.bhs}} / {{row.dbp.bhs}}</template></el-table-column>
        </el-table>
      </section>
    </template>`,
  setup() {
    const summary = computed(() => state.summary), report = computed(() => state.report);
    const kpis = computed(() => {
      const { records, subjects, hospitals, scene_count } = summary.value.overview;
      return [["测量记录", count(records), "原始 CSV 实际记录"], ["受试者", count(subjects), "匿名编号去重"],
              ["测量机构", count(hospitals), "有明确机构名称"], ["已识别场景", count(scene_count), "归一化后场景"]];
    });
    const trend = computed(() => {
      const m = summary.value.months;
      return xy(m.map(x => x.month), [line("收缩压", m.map(x => x.sbp)), line("舒张压", m.map(x => x.dbp))], "mmHg");
    });
    const scene = computed(() => ({
      tooltip: { trigger: "item", formatter: "{b}<br/>{c} 条（{d}%）" },
      legend: { bottom: 0, textStyle: { color: "#526d73" } },
      series: [{ type: "pie", radius: ["44%", "72%"], center: ["50%", "43%"],
        label: { show: false }, itemStyle: { borderColor: "#fff", borderWidth: 3 }, data: summary.value.scenes }]
    }));
    const distribution = computed(() => {
      const d = summary.value.distribution;
      return xy(d.map(x => x.range), [bar("收缩压", d.map(x => x.sbp)), bar("舒张压", d.map(x => x.dbp))], "记录数");
    });
    const ranked = computed(() => [...(report.value?.experiments || [])].sort((a, b) => a.val_mae - b.val_mae));
    const comparison = computed(() => {
      const best = [...new Map(ranked.value.slice().reverse().map(row => [row.architecture, row])).values()]
        .sort((a, b) => a.val_mae - b.val_mae);
      return xy(best.map(x => x.architecture), [bar("收缩压 MAE", best.map(x => dec(x.sbp.mae))), bar("舒张压 MAE", best.map(x => dec(x.dbp.mae)))], "mmHg");
    });
    return { summary, report, kpis, trend, scene, distribution, ranked, comparison, dec };
  }
};

const DataPage = {
  components: { Chart },
  template: `
    <div class="intro"><div><h1>数据概览</h1><p>查看机构测量量、历史误差与数据来源</p></div></div>
    <template v-if="summary">
      <section class="card"><h2>机构 × 场景测量热力</h2><p>按 CSV 的机构名称汇总。来源文件未提供地理坐标。</p>
        <Chart :option="heatmap" label="机构和测量场景热力图" tall/></section>
      <div class="grid equal">
        <section class="card"><h2>历史估算误差</h2><p>根据 CSV 的历史估算值与袖带参考值重新计算</p>
          <Chart :option="histogram" label="历史估算有符号误差分段计数"/></section>
        <section class="card"><h2>数据来源</h2><p>保留文件指纹用于追溯与增量去重。</p>
          <el-table :data="summary.imports" class="tool-table">
            <el-table-column prop="source" label="文件" min-width="165"/><el-table-column prop="rows" label="记录" width="85"/>
            <el-table-column label="SHA-256" min-width="125"><template #default="{row}"><span :title="row.sha256">{{row.sha256.slice(0,12)}}…</span></template></el-table-column>
          </el-table>
        </section>
      </div>
      <section class="card">
        <h2>历史模型配置</h2><p>源文件记录的模型和策略。不同配置覆盖的测量记录不同。</p>
        <el-table :data="summary.historical.configurations" max-height="460" class="tool-table" stripe>
          <el-table-column prop="model" label="模型" min-width="120"/>
          <el-table-column prop="strategy" label="策略" min-width="150"/>
          <el-table-column prop="n" label="配对记录" width="100"/>
          <el-table-column label="收缩压 MAE" min-width="110"><template #default="{row}">{{dec(row.sbp_mae)}}</template></el-table-column>
          <el-table-column label="舒张压 MAE" min-width="110"><template #default="{row}">{{dec(row.dbp_mae)}}</template></el-table-column>
        </el-table>
      </section>
    </template>`,
  setup() {
    const summary = computed(() => state.summary);
    const histogram = computed(() => {
      const h = summary.value.historical;
      return xy(h.sbp_histogram.map(x => x.range), [bar("收缩压", h.sbp_histogram.map(x => x.count)), bar("舒张压", h.dbp_histogram.map(x => x.count))], "记录数");
    });
    const heatmap = computed(() => {
      const rows = summary.value.heat;
      const hospitals = [...new Set(rows.map(x => x.hospital))].sort(), scenes = summary.value.scenes.map(x => x.name);
      const values = new Map(rows.map(x => [x.hospital + "|" + x.scene, x.n]));
      const data = hospitals.flatMap((hospital, y) => scenes.map((scene, x) => [x, y, values.get(hospital + "|" + scene) || 0]));
      return {
        tooltip: { position: "top", formatter: ({ data: [x, y, n] }) => hospitals[y] + " · " + scenes[x] + "<br/>" + count(n) + " 条" },
        grid: { left: 145, right: 15, top: 8, bottom: 78 },
        xAxis: { type: "category", data: scenes, axisLabel: { interval: 0, rotate: 20, fontSize: 10 }, splitArea: { show: true } },
        yAxis: { type: "category", data: hospitals, axisLabel: { fontSize: 10 }, splitArea: { show: true } },
        visualMap: { min: 0, max: Math.max(1, ...rows.map(x => x.n)), orient: "horizontal", bottom: 0, left: "center", inRange: { color: ["#eff8f6", "#98d7cb", "#13796c"] } },
        series: [{ type: "heatmap", data, label: { show: true, color: "#123d38" }, itemStyle: { borderColor: "#fff", borderWidth: 1 } }]
      };
    });
    return { summary, heatmap, histogram, dec };
  }
};

const Monitor = {
  components: { Chart },
  template: `
    <div class="intro"><div><h1>估算监控</h1><p>查询匿名受试者，使用已采集的脉搏波记录进行批量血压估算</p></div></div>
    <section class="card"><h2>选择测量记录</h2>
      <div class="toolbar">
        <el-select v-model="subject" filterable placeholder="搜索或选择匿名受试者" aria-label="匿名受试者">
          <el-option v-for="row in subjects" :key="row.id" :label="row.id + ' · ' + row.records + ' 条'" :value="row.id"/>
        </el-select>
        <el-button type="primary" @click="estimate" :loading="busy" :disabled="!records.length || !state.health?.model_ready">估算当前受试者</el-button>
      </div>
      <el-alert v-if="error" :title="error" type="warning" :closable="false"/>
      <el-table :data="records" max-height="320" stripe highlight-current-row @row-click="selectRecord" empty-text="请选择受试者">
        <el-table-column prop="id" label="测量编号" width="105"/>
        <el-table-column label="测量时间" min-width="150"><template #default="{row}">{{midday(row.measured_at)}}</template></el-table-column>
        <el-table-column prop="scene" label="场景" min-width="125"/>
        <el-table-column label="袖带血压（mmHg）" min-width="135"><template #default="{row}">{{dec(row.cuff_sbp)}} / {{dec(row.cuff_dbp)}}</template></el-table-column>
        <el-table-column label="脉搏波" width="100"><template #default="{row}"><el-button link type="primary" @click.stop="selectRecord(row)">查看</el-button></template></el-table-column>
      </el-table>
    </section>
    <section class="card" v-if="result">
      <h2>估算血压时序</h2><p>{{result.architecture}} · {{result.strategy}} · {{result.rows.length}} 条测量<span v-if="result.skipped.length"> · 跳过 {{result.skipped.length}} 条波形无效记录</span></p>
      <Chart :option="estimation" label="收缩压、舒张压估算与袖带参考值"/>
      <el-table :data="result.rows" max-height="300" stripe>
        <el-table-column prop="id" label="测量编号" width="105"/>
        <el-table-column label="估算收缩压 / 舒张压" min-width="160"><template #default="{row}">{{dec(row.sbp)}} / {{dec(row.dbp)}}</template></el-table-column>
        <el-table-column label="收缩压 / 舒张压误差" min-width="160"><template #default="{row}">{{dec(row.sbp_error)}} / {{dec(row.dbp_error)}}</template></el-table-column>
      </el-table>
    </section>
    <section class="card" v-if="record">
      <h2>脉搏波特征 · {{record.id}}</h2><p>{{midday(record.measured_at)}} · {{record.scene}} · {{record.hospital}}</p>
      <Chart v-if="record.wave" :option="wave" label="原始记录的 48 点脉搏波特征"/>
      <p v-else class="empty">这条测量缺少可用波形。</p>
    </section>`,
  setup() {
    const subjects = ref([]), subject = ref(""), records = ref([]), record = ref(null), result = ref(null), error = ref(""), busy = ref(false);
    let generation = 0, recordGeneration = 0;
    onMounted(async () => {
      try { subjects.value = (await api.get("/api/subjects")).data.rows; }
      catch (e) { error.value = errorText(e); }
    });
    watch(subject, async id => {
      const turn = ++generation;
      recordGeneration++;
      records.value = []; record.value = null; result.value = null; error.value = ""; busy.value = false;
      if (!id) return;
      try {
        const response = await api.get("/api/subjects/" + id + "/records");
        if (turn === generation) records.value = response.data.rows;
      } catch (e) { if (turn === generation) error.value = errorText(e); }
    });
    async function selectRecord(row) {
      const turn = ++recordGeneration;
      try {
        const response = await api.get("/api/records/" + row.id);
        if (turn === recordGeneration) record.value = response.data;
      } catch (e) { if (turn === recordGeneration) error.value = errorText(e); }
    }
    async function estimate() {
      const turn = generation;
      busy.value = true; error.value = "";
      try {
        const response = await api.post("/api/estimate", { ids: records.value.map(r => r.id) });
        if (turn === generation) result.value = response.data;
      } catch (e) { if (turn === generation) error.value = errorText(e); }
      finally { if (turn === generation) busy.value = false; }
    }
    const wave = computed(() => xy(record.value.wave.map((_, i) => i + 1), [line("脉搏波特征", record.value.wave)], "幅值"));
    const estimation = computed(() => {
      const rows = result.value.rows;
      return xy(rows.map(x => midday(x.measured_at)), [
        line("估算收缩压", rows.map(x => x.sbp)), line("估算舒张压", rows.map(x => x.dbp)),
        { ...line("参考收缩压", rows.map(x => x.cuff_sbp)), lineStyle: { type: "dashed" } },
        { ...line("参考舒张压", rows.map(x => x.cuff_dbp)), lineStyle: { type: "dashed" } }
      ], "mmHg");
    });
    return { state, subjects, subject, records, record, result, error, busy, selectRecord, estimate, wave, estimation, dec, midday };
  }
};

const router = createRouter({
  history: createWebHashHistory(),
  routes: [{ path: "/", component: Overview }, { path: "/data", component: DataPage }, { path: "/monitor", component: Monitor }],
  scrollBehavior: () => ({ top: 0 })
});
createApp({
  template: `
    <div class="shell">
      <header class="mast"><div class="mast-inner">
        <div class="brand"><span class="glyph" aria-hidden="true"><svg viewBox="0 0 28 28"><path d="M2 14h5l2-5 4 12 4-16 3 9h6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/></svg></span>脉搏波血压估算</div>
        <nav aria-label="主导航"><router-link to="/">系统总览</router-link><router-link to="/data">数据概览</router-link><router-link to="/monitor">估算监控</router-link></nav>
        <div class="live"><i class="light" :class="{off:!state.health?.model_ready}"></i>{{state.health?.model_ready ? '模型已就绪' : '等待模型状态'}}</div>
      </div></header>
      <main>
        <el-alert v-if="state.error" :title="state.error" type="error" :closable="false"/>
        <router-view/>
        <footer>毕业设计研究平台 · 血压单位 mmHg</footer>
      </main>
    </div>`,
  setup() {
    onMounted(async () => {
      try {
        const [health, summary] = await Promise.all([api.get("/api/health"), api.get("/api/summary")]);
        state.health = health.data; state.summary = summary.data;
        if (state.health.model_ready) state.report = (await api.get("/api/evaluation")).data;
      } catch (e) { state.error = errorText(e); }
    });
    return { state };
  }
}).use(router).use(ElementPlus).mount("#app");
