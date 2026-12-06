# 水文水资源监测系统

水文工程师、测站值守员和数据分析师共同管理水文测站的流量水位监测，记录水质采样数据和洪水预警，核验报汛数据后编制水资源公报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/RecheckCenterView.vue  设备复验办理中心（批量发起/申领/三问核查）
│   ├── src/data/modules.ts              19个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/cross_module.py  跨模块链路聚合
│   ├── app/routers/recheck.py   设备复验编排与水质正式结果核查
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/device_recheck.py  复验单：批量发起/按设备分派/办理号/状态同步
│   ├── app/services/recheck_common.py  合格期时间窗、设备样品识别、字段别名
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          SQLite 持久化与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 测站登记 | `station_register` | 测站档案 | 测站编号、测站名称、所在流域 |
| 水位监测 | `water_level` | 水位数据 | 关联测站、水位值、警戒水位 |
| 流量监测 | `flow_rate` | 流量数据 | 关联测站、流量值、流速 |
| 雨量监测 | `rainfall_monitor` | 雨量数据 | 关联测站、时段雨量、日雨量 |
| 水质监测 | `water_quality` | 水质数据 | 采样断面、采样深度、水温 |
| 泥沙测验 | `sediment_test` | 泥沙数据 | 关联测站、含沙量、输沙率 |
| 洪水预警 | `flood_warning` | 预警信息 | 预警编号、影响流域、预警等级 |
| 报汛电报 | `report_telegram` | 报汛档案 | 发报测站、发报时间、水情要素 |
| 仪器校准 | `instrument_calib` | 校准记录 | 仪器名称、仪器编号、检定单号、检定有效期至 |
| 设备复验单 | `device_recheck`（别名 `recheck_order`/`recheck` 等） | 复验单 | 批次号、复验单号、设备代号、分派对象、办理号、处置方式 |
| 地下水监测 | `groundwater_level` | 地下水位 | 监测井号、井位坐标、地下水埋深 |
| 水资源公报 | `water_resource` | 公报档案 | 公报年份、公报范围、水资源量 |
| 水库运行 | `reservoir_oper` | 调度档案 | 水库名称、库水位、库容 |
| 流域调查 | `basin_survey` | 调查报告 | 调查流域、调查内容、地貌特征 |
| 应急演练 | `emergency_drill` | 演练记录 | 演练方案、参与单位、演练科目 |
| 资料整编 | `hydrology_archive` | 整编档案 | 整编年度、整编项目、原始数据 |
| 污染事件 | `pollution_event` | 事件档案 | 事件编号、发生河段、污染物 |
| 经费预算 | `expend_budget` | 预算台账 | 预算项目、预算年度、预算金额 |
| 公众服务 | `public_service` | 服务记录 | 服务内容、服务对象、服务方式 |

## 设备复验与水质录入联动

针对“多台设备统一发起、逐台复检、状态同步”的缺口，新增第 19 个模块
`device_recheck`（复验单），并把仪器检定的**合格期时间窗**与水质检测录入打通：

- **批量发起、按设备分派**：`POST /api/recheck/batch-initiate`
  （body：`{"devices": ["A", "B"], "assignee": "水质复验组"}`）
  共享一个批次号，为每台设备生成独立复验单号并立即分派；A、B 各自成单，
  A 被判不合格不会取消 B 的有效记录与独立上报。
- **当前复验办理号唯一**：`POST /api/device_recheck/{id}/claim`
  （通用动作 `申领办理号`，可带 `values.样品编号`）。同一“已领样但结果未录入”
  的样品只允许一个当前办理号；重复/跨单申领幂等返回原号。
- **办理流转**：`POST /api/device_recheck/{id}/submit`（提交复验办理）、
  `.../complete`（办结）、`.../sync`（同步仪器最新检定状态）、
  `.../handle`（申领+提交一次完成）。仪器校准动作 `判定不合格/判定合格`
  会把改判前的合格证据快照进 `状态沿革`，并在事务提交后同步该设备的复验单。
- **水质录入按合格期证据判定去向**：
  `POST /api/water_quality/{id}/actions`，action 用 `检测录入` 或
  `补报原始结果`，`values` 携带 `检测时间/原始检测单号/pH值/...`；
  也可用专用端点 `POST /api/water_quality/{id}/submit-sheet` 或
  `POST /api/water_quality/entry`。
  - 检测时刻落在设备原检定合格有效期内（如 A 检定至 10:00，第二瓶 09:55 检测）：
    即使 A 在 10:10 被新判不合格，原始单仍走水质监测原入口继续录入，
    正式结果采用当时那份合格期证据，样品留痕“当时采样设备 + 检测时检定状态”，
    无需换设备复测、无需追加复验；
  - 检测时刻无有效合格期证据（如 10:30 的样品）：拦截原入口正式录入，
    自动选用当前合格设备（优先 B）创建复测水质记录，并在原样品上记录实际复测接续。
- **水质页面三问核查**：`GET /api/water_quality/{id}/formal-evidence`
  （别名 `formal-result`/`entry-decision`）或 `GET /api/recheck/review?sample_id=`，
  返回 `answers.合格期证据`（采用哪份证据、有效期与后续改判）、
  `answers.可继续入口`（页面/动作/接口）、`answers.是否需要追加复验`，
  以及 `device_independence` 中 A/B 各自的校准记录、复验单与上报情况。
- **叙事场景一键就绪**：`POST /api/recheck/scenario/bootstrap` 幂等创建
  A（`JD-WQA-20261206`，合格有效期至 2026-12-06 10:00，10:10 新判不合格）、
  B（`JD-WQB-20261206`，长期合格）、第一瓶 09:40 已录入、第二瓶 09:55
  有原始检测单 `YS-20261206-02` 但值未录入。仓库种子数据已内置同一世界，
  前端入口为左侧导航“复验办理中心”（`/recheck-center`）。

通用动作接口的 `ActionPayload` 支持 `values` 业务参数，`ActionResult` 可携带
结构化 `decision`；新模块同时注册了 `recheck_order`、`recheck`、
`device_reinspection` 等别名 key，均可走统一资源路由。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由；
  设备复验另有 `RecheckCenterView.vue` 编排中心。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`（富动作可带 `entry` 与 `decision`）。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
