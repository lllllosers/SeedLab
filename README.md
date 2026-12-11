# SeedLab · 种子试验管理系统

SeedLab 是供课题组长期使用的种子试验管理 Web 系统，已支持材料台账、一体导入、GER 种子萌发试验、分日置床、发芽巡检、前 N 株幼苗选样、根苗长测定、科研工作簿、账号及审计。幼苗测定采用 DAG（发芽后测定时间），保留实测 0、无法测量和尚无数据的区别。

当前正式生产版本为 **v0.6.1**。从[正式发布](https://github.com/lllllosers/SeedLab/releases/tag/v0.6.1)获取交付物，[项目状态与路线图](docs/03_开发路线图.md)记录尚未发布的整改及后续工作。

## 使用与开发

日常运行无需 Python、Node 或 Git。已有 v0.5.1 可通过升级助手首次接入，已纳管的 v0.6.0 可在控制中心选择本地升级 ZIP。升级、回退和生产演练以[生产运维](docs/10_生产部署与控制中心设计.md)为准，下载校验见[构建与分发](packaging/README.md#正式发布校验)。

- 实验室部署与操作：[使用说明](packaging/使用说明.txt)。
- Windows 开发依赖、首次账号、启动与测试：[开发与运行说明](docs/04_开发与运行说明.md)。
- 生产运行、实例归属和正式数据库备份：[生产运维](docs/10_生产部署与控制中心设计.md)。
- portable 构建与只读安全门：[构建与分发](packaging/README.md)。
- 人工测试、开发重置和缓存工具：[开发维护方法](docs/09_人工测试与开发数据重置.md)。

后端测试入口为 run_tests.bat；前端在 frontend 目录运行 npm test、npm run build。隔离测试及固定历史源的授权和使用方法见开发说明和[科研数据回归契约](docs/14_历史数据与导出回归契约.md)。

## 项目结构与技术栈

~~~text
backend/         FastAPI / SQLAlchemy / Alembic / pytest；SQLite WAL
frontend/        Vue 3 / TypeScript / Vite / Element Plus / Pinia
control_center/  Windows PySide6 运行控制中心
production_ops/  独立 Launcher / Updater 与共享离线部署核心
scripts/         启动、测试、构建、维护与临时历史回归夹具
packaging/       portable 入口、spec 和使用说明
docs/            当前权威文档与 releases
~~~

版本唯一来源为 backend/app/version.py。main 是发布主线；正式标签固定其发布提交，后续文档提交不改变发布身份。稳定编号、业务规则、数据模型及架构边界统一从[docs/README.md](docs/README.md)导航，历史追溯见[CHANGELOG](CHANGELOG.md)与 Git tag。

项目工程约定见 [AGENTS.md](AGENTS.md)，正式备份及历史交付保护见[生产运维](docs/10_生产部署与控制中心设计.md)和[项目卫生](docs/09_人工测试与开发数据重置.md)。

## 开发者与许可

Steven_Chen、SS_Zhong。MIT License，见[LICENSE](LICENSE)与[AUTHORS.md](AUTHORS.md)。
