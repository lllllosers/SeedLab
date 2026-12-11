# Windows portable 构建与分发

以 [GitHub v0.6.1 Release](https://github.com/lllllosers/SeedLab/releases/tag/v0.6.1) 识别当前正式交付。开发构建的版本取自 `backend/app/version.py`，另以 Git 构建身份和 Alembic head 区分实际产物。M0 整改的源码状态见[项目状态与路线图](../docs/03_开发路线图.md)。

## 开发构建

依赖由开发者明确安装，构建脚本不联网安装：

```powershell
.\.venv\Scripts\python.exe -m pip install -e './backend[test,control,packaging]'
cd frontend
npm ci
cd ..
$buildRun = [guid]::NewGuid().ToString('N').Substring(0, 8)
$portable = "portable-check-$buildRun"
$operations = "operations-check-$buildRun"
.\scripts\build_portable.ps1 -OutputName $portable
.\.venv\Scripts\python.exe scripts\build_operations.py --portable ".\dist\$portable\SeedLab" --output-name $operations
.\.venv\Scripts\python.exe scripts\check_operations.py --directory ".\dist\$operations"
# 同 schema 兼容回归按授权分别执行
.\.venv\Scripts\python.exe scripts\smoke_operations.py --artifacts ".\dist\$operations" --source-version 0.5.1
.\.venv\Scripts\python.exe scripts\smoke_operations.py --artifacts ".\dist\$operations" --source-version 0.6.0
```

每次构建使用专属输出目录。历史正式冻结目录及本地 `portable-v061-final`、`operations-v061-final` 均须保留。脚本对早期部分名称有硬编码保护，选择输出目录时仍须核对路径。归档测试时同时记录版本、Git 构建身份和实测校验值。Windows 路径及权限前提见[开发质量门](../docs/04_开发与运行说明.md#完整质量门)。

构建脚本对选定输出和工作目录核对各自的所有权标记与运行数据边界。portable 使用 `.seedlab-build-owned`，operations 使用 `.seedlab-operations-owned`。前端产物放入 `app/web`，全部Alembic资源放入 `app/migrations`；构建验证迁移head、目录/ZIP禁止项与CRC，生成artifact-report。源码构建入口 `build_production.ps1` 仅运行前端production build。

## 分发结构与运行

```text
SeedLab/
  SeedLab Control Center.exe
  SeedLabServer.exe
  _internal/
  app/web/
  app/migrations/
  config/                         首次部署前为空
  使用说明.txt
  LICENSE
  AUTHORS.md
```

`seedlab.spec` 使用两个Analysis、两个PYZ/EXE和共享COLLECT，服务器由控制中心隐藏启动。UTF-8、无缓冲stdout、版本资源和品牌资源显式打包；PyInstaller收集动态模型、SQLite、Uvicorn、Qt、Argon2、拼音与时区资源。`scripts/check_portable.py` 是只读目录/ZIP安全门，也由回归测试覆盖。

`write_build_info.py` 写入 app/build-info.json，包含应用版本、唯一 Alembic head 和 Git 构建身份（未提交 tree 会明确标 dirty）。发布验收应使用提交后的精确 tree。该文件与 upgrade manifest 共用身份，不引入逐文件 hash。

## 离线升级交付

`operations.spec` 分别 onefile 构建小型 Launcher、独立 Qt Updater 和 Bootstrap。Launcher 不含 Qt/数据库/升级 GUI；Updater 自带运行库，完全独立于 App `_internal`。Bootstrap 内嵌该次 upgrade ZIP 和两项工具，与普通 Updater 共用 `production_ops` executor，没有第二套升级核心。

~~~text
dist/<本次 operations 输出目录>/
  tools/SeedLab Launcher.exe
  tools/SeedLab Updater.exe
  SeedLab-v0.6.1-Upgrade.exe
  SeedLab-v0.6.1-upgrade.zip
  artifact-report.json
~~~

upgrade ZIP 采用 manifest.json + payload/SeedLab，manifest 支持来源为 [0.5.1, 0.6.0]，保存目标版本、revision、build identity、format/updater protocol 和简洁 migration 信息。CRC、安全解包、必需文件及基本版本一致性作为完整性门，**无逐文件 SHA manifest、无签名、无在线下载**。报告记录整个 upgrade ZIP 单一 SHA256 和产物尺寸，普通用户无需处理 SHA。

构建先生成两项独立工具，再放入目标 App 的 app/upgrade-tools，并生成与 App 同身份的 tools.json（仅两项工具 SHA），最后生成 portable ZIP、upgrade ZIP 和 Bootstrap。工具内嵌 tool-identity/build-info.json；不改变冻结 protocol-1 envelope，不生成整个 App 的逐文件 SHA manifest。

`check_operations.py` 只读检查 ZIP、PE 版本、工具 build identity 和 CArchive 内独立 runtime，确认 Bootstrap 内嵌交付完整。`smoke_operations.py` 只在 OS TEMP 创建合成实验/账号，复制冻结 v0.5.1 或 v0.6.0 作为隔离旧程序（--source-version），测试真实 EXE 依赖、旧 Server 运行时 staging、待验证的 Control Center/Server、一次备份、commit 和原数据库 same-schema 回退。Managed 路径执行冻结 v0.6.0 EXE 内实际 executor 字节码，验证旧 Root Updater 进程正常退出后两项根工具 promotion，调用控制中心共用工厂进行真实新 Updater package check；不是旧 GUI 点击测试。成功清理临时目录，失败保留诊断路径。不登记桌面/HKCU 启动入口，**不访问 Production Mirror**，合成库不能称为 production clone。镜像上的真实 GUI 升级及最终生产发布须另行授权。

正常运行无需Python、Node、Git或源码。程序目录只保存安装定位文件，正式数据库、配置、日志和备份位于独立Data Root。详见[用户说明](使用说明.txt)、[生产部署设计](../docs/10_生产部署与控制中心设计.md)。

## 正式发布校验

正式 v0.6.1 的 `SHA256SUMS.txt` 最后一项沿用构建布局 `../portable-v061-final/SeedLab-v0.6.1-portable.zip`。把正式发布的三个二进制资产和清单下载到同一目录，在该目录按清单每一行的**文件名**找到文件，计算 SHA-256，与清单对应摘要逐一比较。保留发布的清单原件。可在 PowerShell 中执行：

```powershell
foreach ($line in Get-Content -LiteralPath '.\SHA256SUMS.txt') {
    if ($line -notmatch '^([0-9a-fA-F]{64})\s+(.+)$') { throw '校验清单格式有误' }
    $expected = $Matches[1]
    $asset = ($Matches[2] -split '[/\\]')[-1]
    $actual = (Get-FileHash -LiteralPath (Join-Path '.' $asset) -Algorithm SHA256 -ErrorAction Stop).Hash
    if ($actual -ne $expected) { throw "校验失败：$asset" }
    "校验通过：$asset"
}
```

正式清单应覆盖 portable ZIP、Upgrade EXE 和 upgrade ZIP 三个资产。仓库的 `build_operations.py` 写构建报告，`build_portable.ps1` 通过静态检验门写 portable 报告。Git 跟踪文件中没有正式发布清单生成入口。未来在获授权、专属的交付暂存目录集中放置本次资产，再使用同目录文件名生成清单。以下命令中的版本号使用本次批准的交付版本：

```powershell
$releaseVersion = Read-Host '输入本次交付版本号，例如 0.6.1'
$assets = @("SeedLab-v$releaseVersion-portable.zip", "SeedLab-v$releaseVersion-Upgrade.exe", "SeedLab-v$releaseVersion-upgrade.zip")
if (Test-Path -LiteralPath '.\SHA256SUMS.txt') { throw '校验清单已存在，请选择本次交付的暂存目录' }
$checksums = foreach ($asset in $assets) {
    $hash = (Get-FileHash -LiteralPath (Join-Path '.' $asset) -Algorithm SHA256 -ErrorAction Stop).Hash
    '{0}  {1}' -f $hash.ToLowerInvariant(), $asset
}
$checksums | Set-Content -LiteralPath '.\SHA256SUMS.txt' -Encoding ascii
```

发布前在干净目录模拟同目录下载并复验。发布资产、清单和必要校验信息均关联到准确的源码提交。生产放行与跨 schema 交付门见[生产运维](../docs/10_生产部署与控制中心设计.md#跨-schema-正式交付门槛)。

## 历史交付与品牌维护

`dist/portable-v051`、`dist/legacy-importer-v1` 和 `dist/delivery-v051` 属于受保护的历史交付。`dist/delivery-v051` 含固定历史科研工作簿，保留完整目录，使用授权见[科研数据契约](../docs/14_历史数据与导出回归契约.md#自动测试)。冻结身份与历史校验信息见 [v0.5.1 说明](../docs/releases/v0.5.1.md)。

`control_center/assets/seedlab.svg` 为品牌图形源；未来需要重生成时可运行 `scripts/build_brand_icon.py`，生成七尺寸ICO与通知PNG。本轮不改品牌资产。

importer的正式源码、spec和构建入口位于独立tag与maintenance分支，未合入主程序。精确实现与原验收提交见[v0.5.1 追溯索引](../docs/releases/v0.5.1.md#importer与历史验收追溯)。旧 portable 开发验收过程由 Git 历史保留，正式交付说明统一位于[releases](../docs/README.md#发布历史)。
