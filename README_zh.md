<div align="center">

<img width="128" src="https://github.com/ZekerTop/CliJanitor/blob/main/assets/clijanitor.ico">

# CliJanitor (v1.1.0)

[![Version](https://img.shields.io/badge/version-1.1.0-blue.svg)](#)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Source%20Run-0078D4)](#)
[![UI](https://img.shields.io/badge/UI-Flet-0A7EA4)](https://flet.dev/)

[English](./README.md) | 简体中文

一个面向 `Claude Code`、`Codex`、`Gemini` 的本地会话清理工具，提供 CLI + 桌面 GUI。

</div>

## 目录

- [简介](#简介)
- [核心特性](#核心特性)
- [快速开始](#快速开始)
- [GUI 使用](#gui-使用)
- [CLI 使用](#cli-使用)
- [配置与数据](#配置与数据)
- [打包 EXE](#打包-exe)
- [常见问题](#常见问题)
- [项目结构](#项目结构)

## 简介

AI CLI 工具会长期积累大量本地会话文件。`CliJanitor` 用于：

- 统一扫描 `Claude Code` / `Codex` / `Gemini` 会话。
- 按 provider、关键词、日期、大小快速过滤。
- 在 GUI 中预览会话并编辑简介。
- 识别 Codex 已归档会话，在界面中单独区分，并支持一键从删除选择中排除。
- 批量安全删除（默认回收站）。

## 核心特性

- 会话摘要更贴近真实使用：
  - `Codex`：优先首条有效用户消息。
  - `Gemini`：优先首条用户消息的第一句。
- 简介可编辑并保存：
  - 优先写回源会话文件（`json/jsonl`）。
  - 写回失败自动落到本地兜底文件。
- Conversation Preview 可读性增强：
  - `USER` 与 `ASSISTANT` 使用不同颜色显示。
  - 自动过滤命令/元信息/思考流噪声（含 Claude local-command、Codex commentary）。
  - 预览末尾追加 `Recent Dialogue / 最近一次对话`，展示最近一轮完整 `user + assistant`。
- 过滤实时生效（无需 `Apply` 按钮）：
  - provider、keyword、date picker、排序、page size。
- 列表操作完善：
  - `Select All`、`Select All Filtered`、`Clear Selection`。
- 删除模型安全可控：
  - `Dry-run` 开启时不会真实删除（即便同时开启永久删除）。
- 详情面板能力：
  - 预览会话、编辑简介、打开源文件。
- Codex 归档识别：
  - 扫描 `~/.codex/archived_sessions`，在列表和详情中标记已归档状态，并提供 `Active` / `Archived` / `All` 视图切换。
  - `Exclude Archived` 可在删除前一键把已归档会话从当前选择中移除。
- 统计单位清晰：
  - `User turns`、`Input tokens`、`Output tokens`。

## 快速开始

### 方式一：直接运行 EXE（Windows）

- 可执行文件：`release/CliJanitor/CliJanitor.exe`

### 方式二：源码运行（开发模式）

```bash
# 以可编辑模式安装项目（源码变更可立即生效）
pip install -e .
# 检查运行环境与依赖是否完整
clijanitor doctor
# 启动桌面 GUI
clijanitor gui
```

## GUI 使用

### 布局说明

- 顶部：`Scan` 按钮（带查询图标）和加载遮罩。
- 左侧：过滤条件和删除模式。
- 中间：分页会话列表、`Active` / `Archived` / `All` 视图切换，以及批量选择。
- 右侧：详情、简介编辑、预览、打开源文件。

### Conversation Preview 规则

- 仅保留对话内容（`user`/`assistant`），跳过工具运行和运行时噪声。
- 在末尾增加分割段：
  - `Recent Dialogue / 最近一次对话`
- 如果最新轮次尚未生成 assistant 最终回复，则最近段可能只显示用户消息。

### 界面预览

![GUI Overview](docs/screenshots/gui-overview.png)

## CLI 使用

### 常用命令

```bash
# 检查运行环境与依赖
clijanitor doctor
# 扫描已配置 provider 根目录并刷新索引
clijanitor scan
# 按当前/默认条件列出会话
clijanitor list
# 按会话 ID 前缀查看详情
clijanitor show <session_id_prefix>
```

### 过滤示例

```bash
# 列出 2026-01-01 之前、包含 bug 关键字的 Codex 会话
clijanitor list --provider codex --keyword bug --before 2026-01-01
# 按文件大小范围（字节）筛选 Claude Code 会话
clijanitor list --provider claude_code --min-size 1024 --max-size 1048576
```

### 删除示例

```bash
# 仅预览，不执行真实删除
clijanitor delete --provider codex --before 2026-01-01 --dry-run

# 按会话 ID 前缀删除
clijanitor delete 2f7a9d1 9b18ef0

# 删除所有匹配项（必须显式带上 --all）
clijanitor delete --provider gemini --keyword draft --all
```

## 配置与数据

- 配置文件：`%USERPROFILE%\.clijanitor\config.toml`
- 删除日志：`%USERPROFILE%\.clijanitor\logs\actions.log`
- 运行日志：`%USERPROFILE%\.clijanitor\logs\runtime.log`
- 简介兜底：`%USERPROFILE%\.clijanitor\session_descriptions.json`

说明：

- Gemini 会话常见于：`~/.gemini/tmp/*/chats/session-*.json`
- 旧配置会自动补齐缺失的 Gemini 默认根目录。

## 打包 EXE

```bash
# 安装打包依赖
python -m pip install cx_Freeze
# 构建 Windows EXE 到 release/CliJanitor 目录
python cxfreeze_setup.py build_exe --build-exe release\CliJanitor
```

如果 `release/CliJanitor` 被运行中的程序占用，先停止进程并清理目录：

```powershell
# 结束 GUI 相关进程
Get-Process CliJanitor,flet -ErrorAction SilentlyContinue | Stop-Process -Force
# 删除旧构建目录
cmd /c if exist release\CliJanitor rmdir /s /q release\CliJanitor
# 重新打包
python cxfreeze_setup.py build_exe --build-exe release\CliJanitor
```

版本校验：

```powershell
# 打印已安装模块版本
python -c "import clijanitor; print(clijanitor.__version__)"
# 查看构建产物文件名、体积和修改时间
Get-Item release\CliJanitor\CliJanitor.exe | Select-Object Name,Length,LastWriteTime
```

## 常见问题

- 问：切换登录方式后，为什么看不到旧会话？
  - 答：先点 `Scan`，再检查 provider roots；Codex 常见目录是 `~/.codex/sessions`。
- 问：为什么修改简介后，官方 `/resume` 列表不一定立刻变化？
  - 答：部分官方客户端会缓存索引；通常需要重新打开列表，必要时重启对应 CLI 进程。
- 问：`Dry-run` 和永久删除同时开启会怎样？
  - 答：`Dry-run` 优先，仅预览，不会真实删除。
- 问：为什么“最近一次对话”有时只显示一侧？
  - 答：通常是最新轮次尚未完成，例如用户刚发完消息，assistant 还没有最终回复。
- 问：`flet.exe` 是什么？
  - 答：它是 Flet 桌面运行时，`CliJanitor.exe` 启动 GUI 时会用到。

## 项目结构

```text
.
|- src/clijanitor/         # CLI、GUI、模型、服务
|- tests/                  # 测试
|- assets/                 # 图标资源
|- docs/screenshots/       # README 截图目录
|- cxfreeze_setup.py       # EXE 打包脚本
|- README.md               # 英文文档
`- README_zh.md            # 中文文档
```
