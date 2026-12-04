# 考古发掘资料管理系统

考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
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
| 遗址登记 | `site_register` | 遗址档案 | 遗址编号、遗址名称、所属年代 |
| 探方布设 | `trench_layout` | 探方档案 | 探方编号、所属遗址、边长尺寸 |
| 地层记录 | `stratum_record` | 地层档案 | 所属探方、层位编号、土层描述 |
| 遗物登记 | `artifact_register` | 遗物档案 | 遗物编号、出土地点、出土层位 |
| 遗迹记录 | `feature_record` | 遗迹档案 | 遗迹编号、所属探方、遗迹类型 |
| 摄影记录 | `photography_log` | 照片档案 | 拍摄对象、拍摄类型、拍摄角度 |
| 绘图档案 | `drawing_archive` | 绘图记录 | 绘图编号、绘图对象、绘图类型 |
| 土样采集 | `soil_sample_tag` | 土样档案 | 样品编号、取样探方、取样层位 |
| 测年鉴定 | `dating_test` | 测年记录 | 送检样品、测年方法、测年结果 |
| 文物修复 | `restoration_record` | 修复档案 | 修复对象、病害类型、修复方法 |
| 保存环境 | `conservation_env` | 环境记录 | 保存空间、温度读数、湿度读数 |
| 陶器类型学 | `ceramic_typology` | 类型记录 | 器物编号、器型类型、纹饰描述 |
| 发掘日志 | `daily_journal` | 日志档案 | 发掘日期、所属探方、工作内容 |
| 测绘记录 | `survey_mapping` | 测绘数据 | 测绘对象、测绘方法、控制点数量 |
| 放样控制点 | `survey_control_point` | 控制点 | 控制点编号、点名、所属遗址、测绘记录、放样区段、残差厘米 |
| 放样范围凭单 | `survey_stakeout_permit` | 放样范围凭单 | 凭单编号、探方编号、覆盖区段、已用区段、签发人 |
| 放样桩登记 | `survey_stake` | 放样桩 | 桩号、探方编号、所属凭单、覆盖区段、登记来源 |
| 田野报告 | `field_report` | 报告档案 | 报告编号、所属遗址、报告章节 |
| 学术论文 | `academic_paper` | 论文档案 | 论文标题、研究遗址、作者团队 |
| 合作团队 | `cooperation_team` | 团队档案 | 团队名称、所属机构、参与人员 |
| 公众传播 | `public_outreach` | 传播资料 | 资料名称、传播主题、目标受众 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 放样范围判定

控制点残差与项目容差（`app/config.py` 的 `project_tolerance_cm`，默认 5 厘米，
可用环境变量 `PROJECT_TOLERANCE_CM` 覆盖）决定可放样区域：

- 只有「同一遗址 + 同一测绘记录 + 已复核 + 残差不超过容差」的控制点才能支撑放样；
- 同名但归属其他遗址的控制点不能补到本次测线，接入补测点会被拒绝；
- 一个区段至少要有一个合格测点，才算可独立核证；无合格测点的地块不能拿到开挖许可；
- 测绘组补报/更正残差后，控制点退回待复核并送回测绘队复测；仍在容差内的点撤回
  `keep_verified` 才会维持已核；
- 探方的「开始发掘」必须接续一张由技师领用的凭单，探方与凭单在同一个写事务里更新，
  和残差更正并发时不会读到半更新状态；
- 部分区段测点待复测时，凭单只允许在仍有独立合格测点的区段继续，其余暂停待复查；
- 已落桩按原凭单查回，后续测量只能登记「测量复核」，不会改写成刚刚新放的桩。

主要接口：

```text
GET  /api/survey-scope?survey=..&site=..&trench=..   区段合格/待复测判定
GET  /api/stakeout-permits?trench=..                  凭单及当前可怎么用
GET  /api/stakeout-usage?permit=..                    凭单剩余可用/暂停区段
GET  /api/trench-stakeout-status/{id}                 探方可否只在可核证区段继续
GET  /api/survey-stakes?permit=..                     按原凭单查回已落桩
POST /api/survey-control-points/{id}/residual         补报/更正残差
POST /api/survey-control-points                       接入补测点（跨遗址同名点拒绝）
POST /api/survey-stakes                               登记落桩/测量复核
POST /api/trench_layout/{id}/actions                  动作，开始发掘可带 permit/extents
```
