# Infinite Token v1.0.1

Windows x64本地模型用量账本，支持按天查看Token、模型、项目及按公开标准API费率估算的美元金额。[下载本版Windows便携包](https://github.com/ydqbz/infinite-token/releases/download/v1.0.1/Infinite-Token-v1.0.1-Windows-x64.zip) · [查看版本说明](https://github.com/ydqbz/infinite-token/releases/tag/v1.0.1)

## 使用

完整解压，在可写目录中双击`Infinite Token.exe`。程序会在本机扫描Codex、Claude Code等支持的来源。“数据来源”显示读取进度与用量缺口。兼容的Antigravity、Cursor存储可提供计量，其他工具可通过UTF-8编码的CSV补充用量。账本保存在程序旁的`数据/`。

历史用量按最近核实的标准API费率折算。收据列出普通输入、缓存、输出等分项；缺少依据的记录显示待计价。

本版修复了Codex父子会话错归、部分漏记和CSV更正后的计价问题。首次启动可从相邻的`V1.0.0/数据/`迁移账本。

## 源码与构建

在仓库根目录用PowerShell执行，使用Python 3.13 x64。构建脚本先运行回归测试，再将可执行文件写入仓库根目录。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install zstandard pyinstaller
.\源码\build.ps1 -Python (Resolve-Path .\.venv\Scripts\python.exe).Path
```

直接从源码运行可执行`.\.venv\Scripts\python.exe .\源码\app.py`。自有源码采用MIT许可证。发行包中的依赖按各自许可证分发。[MIT许可证](LICENSE) · [第三方许可](第三方许可.txt)
