# Gallery Pipeline

一个面向 Windows 的本地图库工作流工具，用于整理画廊元数据、按标签筛选、导出种子清单、衔接下载任务，以及完成压缩包命名、解压和打包。

本项目为个人学习与本地自动化用途，不包含任何账号、Cookie、数据库、下载内容或第三方站点资源。

## 功能

- 本地 SQLite 图库索引；
- 标签、分类、时间筛选；
- 种子清单收集与下载任务衔接；
- 待办列表与手动下载状态管理；
- 压缩包名称解析、预览和重命名；
- 内置 ZIP 解压/打包，可选外部压缩工具；
- 工作区目录配置与迁移；
- PySide6 桌面界面与命令行入口。

## 环境

- Windows 10/11
- Python 3.10+
- 可选：qBittorrent WebUI、外部解压程序、`gallery-dl`

## 安装

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy config.example.yaml config.yaml
```

编辑 `config.yaml`，按本机环境配置数据目录、下载目录和工作区。不要把 `config.yaml`、Cookie、数据库或下载内容提交到仓库。

## 启动

```powershell
.venv\Scripts\python.exe -m eh_pipeline.gui
```

或双击：

```text
启动试用版.bat
```

## 测试

```powershell
.venv\Scripts\python.exe -m compileall -q eh_pipeline tests
.venv\Scripts\python.exe -m unittest discover -s tests
```

## 目录约定

```text
下载/       输入压缩包
待处理/     解压和人工整理目录
归档/       最终压缩包
种子/       种子缓存
```

程序不会替用户完成内容审核，也不会自动删除或改写用户文件；压缩和重命名前请先确认。

## 命令

```powershell
python -m eh_pipeline scan --query "language:chinese" --pages 1
python -m eh_pipeline archive scan
python -m eh_pipeline archive rename --status REVIEW
python -m eh_pipeline archive extract --status REVIEW --pack
python -m eh_pipeline workspace --root "D:\Workspace" --migrate
```

完整命令见 `python -m eh_pipeline --help`。

## 试用版说明

- 本仓库提供的是试用版源码与可执行入口；
- 真实下载、外部解压程序和站点接口需要在用户本机配置后验证；
- 发布包不包含任何用户数据；
- 使用前请自行确认数据来源、版权和本地法律法规。

## 许可

暂未指定开源许可证。除非仓库后续补充许可证，否则保留所有权利。
