# 舱隙 podrift

镜像轨 / 舱体 / 启停单 / 探针灯 / 配额条 / 重启策 / 对读屏 / 舱规 的小型管理面。

## 运行

```bash
docker compose up --build        # api:12100  web:7100
```

本地后端：`cd backend && pip install -r requirements.txt && uvicorn app.main:app --port 12100`

## 探针缺口家数

真源、不变量、接口与核验步骤见 [`docs/probe_gap.md`](docs/probe_gap.md)。
默认臂：**以探针失败连击重放为准，对读桶是缓存**；另一臂可切换用于分开验。

## 测试

```bash
cd backend
python -m pytest tests/ -q
```

夹具覆盖：手改桶后按连击重放、补连击后纠偏、并发改桶（乐观锁 + 真并发）、
半截失败整笔回滚、两臂分开读、阈值变更互证。
