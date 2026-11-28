# 舱隙 podrift

镜像轨 / 舱体 / 启停单 / 探针灯 / 配额条 / 重启策 / 对读屏 / 舱规 的小型管理面。

## 运行

```bash
docker compose up --build        # api:12100  web:7100
```

本地后端：`cd backend && pip install -r requirements.txt && uvicorn app.main:app --port 12100`

## 探针缺口家数

真源、不变量、接口与核验步骤见 [`docs/probe_gap.md`](docs/probe_gap.md)。
选定臂（全站单臂、不得混用）：**臂一 —— 以探针灯失败连击 ∪ 对读探针桶 ∪ 事件旁读
同命运可核为准，对读桶是缓存**；另一臂（物化桶为准）仅保留可切换，用于分开验。
`健康齐` 是服务端按「三链互证 + 灯色自洽 + 无连红 + 审计可核」算出的唯一健康宣称。

## 测试

```bash
cd backend
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests/ -q
```

夹具覆盖：手改桶后按连击重放、补连击后纠偏、并发改桶（乐观锁 + 真并发）、
半截失败整笔回滚（探针/事件/桶/流水）、两臂分开读、阈值变更互证、
桶绿页连红与页绿桶记缺口的健康齐冻结、旁读被摘与旁路改桶的审计活捉。
