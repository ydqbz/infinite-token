# Infinite Token

Infinite Token是一个Windows本地用量账本。它从开发工具留下的计量记录中提取模型、日期和Token数，让你查到某天用了哪些模型、哪个项目用得最多，以及这些调用按当日公开API费率约合多少美元。

[下载最新版Windows便携包](https://github.com/ydqbz/infinite-token/releases/latest) · [所有版本](https://github.com/ydqbz/infinite-token/releases)

<a href="https://github.com/ydqbz/infinite-token/releases/download/v1.4.2/Infinite-Token-Promo-1080p.mp4">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/preview.png">
    <img src="docs/promo.webp" alt="Infinite Token从模型用量排行切换到Boost实时曲线和剩余额度估算。点击下载有声宣传片。">
  </picture>
</a>

[下载有声宣传片（25.8秒，1080p，60帧/秒）](https://github.com/ydqbz/infinite-token/releases/download/v1.4.2/Infinite-Token-Promo-1080p.mp4) · [查看首页截图](docs/preview.png)

*宣传片和截图均使用演示数据。*

## 第一次打开

1. 将Windows x64便携包完整解压到可写目录，双击`Infinite Token.exe`。
2. 打开“数据来源”，查看扫描进度和每个工具的计量状态。日常扫描默认每3分钟检查一次变更，可在“设置”中调整为1分钟，也可以手动重扫。
3. 回到“用量总览”，点选日期查看当日Token与API折算费用。点“查看当日收据”可以复核金额。侧栏底部始终显示北京时间今天的累计值。

桌面窗口使用Microsoft Edge WebView2。缺少可用运行时时，程序会用默认浏览器打开本机界面。

## 可以查什么

|问题|入口|
|---|---|
|过去一周或一个月，哪天用得最多？|在“用量总览”切换7天或30天，并选择Token或费用。|
|刚才有哪些模型在同时用？|在首页开启Boost，查看近60秒的平滑速率。悬停或点选曲线可查看该秒实际入账的Token和各模型贡献。Boost每秒检查Codex与Claude Code的活跃日志，批量上报的用量在读到时计入。|
|订阅还剩多少，什么时候重置？|首页显示近期额度快照。“订阅额度”中可查看来源、记录时间与重置时间，也可手动补充。开启Boost后，快照足以估算消耗速度时会显示预计还能用多久。|
|我常在什么时段用哪些模型？|“使用习惯”支持按工具或模型筛选近7天或30天，查看活跃时段、与上周期比较，或设置每周Token目标。该统计默认开启，可在“设置”中关闭。|
|同一个模型分别在哪些工具里使用？|在“模型明细”选公司、模型或工具，可切换单日与全部历史。|
|哪个项目的Token占比和费用占比差得最多？|在“用量流向”对照两组百分比，点项目、再点模型，细看输入、缓存和输出。|
|某天某笔费用是怎么算出来的？|打开费用收据，看计价分项、单价和适用日期。价格表可按厂商、系列筛选模型，核对所选日期的价格依据、已记录的调价，并试算一次请求。|
|记录来自哪里？|在“数据来源”点开工具，查看已发现文件、可读记录和用量缺口，或指定补充来源。|
|那天聊了什么？|在“使用足迹”选择日期，或在项目账本里查看会话。摘要旁可以展开查看原始会话编号。|

拖动侧栏右缘可调节宽度。在“设置”里可分别调整页面底色、卡片底色和强调色，预览日常与Boost两种效果，也可单独还原一项配色或开启“减少动态效果”。

## 能读哪些来源

|来源|可用计量|
|---|---|
|Codex、Claude Code|读取活跃或归档的Codex会话、Claude Code的项目及子代理日志，按响应或事件去重。|
|DeepSeek Harness、Gemini CLI|从兼容的原生会话记录提取模型和用量。DeepSeek Harness也支持压缩记录。|
|Antigravity、Cursor、TRAE|在兼容数据库或日志含Token分项时入账。受保护的TRAE存储可以补充可读导出。|
|桌面客户端和其他工具|可显示已发现的安装或会话痕迹。缺少可核对的Token时，界面会说明计量状态。支持通过标准CSV补充有依据的用量。|

将UTF-8编码的CSV放到`数据/导入/`后重新扫描。最少提供`id,timestamp,tool,model,total`五列，时间戳须带时区。同一工具内用稳定ID识别记录。仅补充自动采集未覆盖的调用。只知道总量时可留空分项，此时保留Token并显示待计价。

## 历史价格与数据保存

v1.1.0按调用发生日匹配同日核价快照或带生效日期的官方公告，并在有依据时区分长上下文、缓存写入时长及峰谷时段。若日期、模型或计价分项缺少依据，保留Token并标为待计价。存在部分覆盖时，金额表示已计价用量的小计；订阅、渠道折扣和实际账单可能采用不同口径。v1.0.x使用最近核实的费率折算历史用量。

账本保存在程序旁的`数据/`目录。数据库保留用量、模型、会话标识、项目路径和简短的会话摘要。摘要在本机从可读会话记录中提炼，支持回填历史记录。正文不足时采用已有标题。Codex子会话如果只有明确的父子关联，会标出“主会话主题”。上述信息都缺失时显示“暂无摘要”。摘要处理无需云端模型或API密钥。

界面监听本机回环地址，更新费率时访问厂商公开文档。备份时，待本地服务退出后复制整个`数据/`目录。与他人分享软件时使用Releases提供的干净压缩包。

## 软件更新与反馈

v1.2.0起，启动时会在后台检查本仓库的GitHub正式发行版。发现新版本后可先看更新说明，再选择「立即更新」「稍后提醒」或「跳过此版本」。侧栏的版本入口可以手动检查。Windows便携版会校验下载包的SHA-256，更新后重新打开原账本。v1.4.2首次打开时会弹出本次更新说明，之后可在“设置”中点“查看本次更新”回看。源码运行模式请通过Git获取新版。

v1.1.0及更早版本需要先手动下载一次。退出旧程序，将新包解压到原程序目录即可沿用`数据/`。若分目录存放，新版首次启动时会从相邻的`V1.1.0`、`V1.0.1`、`V1.0.0`依次寻找旧账本，也会迁移已有界面偏好和自定义来源配置。

「反馈与联系」内可以访问作者主页、复制公开联系方式，或前往GitHub提交问题。提交内容由你填写，程序不会随反馈发送账本。[作者ydqbz](https://github.com/ydqbz) · [GitHub Issues](https://github.com/ydqbz/infinite-token/issues)

## 从源码运行

以下命令在Windows PowerShell的仓库根目录运行，使用Python 3.13 x64。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install zstandard
.\.venv\Scripts\python.exe .\源码\app.py
```

构建便携EXE需要PyInstaller、64位.NET Framework C#编译器以及可访问NuGet的网络。构建脚本会运行回归测试，校验固定版本的WebView2 SDK，然后将`Infinite Token.exe`输出到仓库根目录。

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\源码\build.ps1 -Python (Resolve-Path .\.venv\Scripts\python.exe).Path
```

## 发布后续更新

维护者发布时，先同步程序版本与Windows版本资源，在本仓库创建形如`v1.2.1`的正式Release。把改动写进Release正文，软件会用它展示更新详情。先将以下两个附件上传到草稿，检查后再公开：

- `Infinite-Token-v1.2.1-Windows-x64.zip`。压缩包根目录包含`Infinite Token.exe`、`LICENSE`、`第三方许可.txt`和`版本说明.md`。
- `SHA256SUMS.txt`。用UTF-8写入一行：压缩包的64位十六进制SHA-256值、两个空格、完整ZIP文件名。

把例中的版本号换成实际版本号。用户下次打开软件时会检查正式Release；只推送源码或创建草稿不会发出更新提醒。

## 许可

项目自有源码采用MIT许可证。发行包内组件按各自许可证分发。数据来源页随程序提供已收录工具的品牌图标，可离线显示。外部导入使用文件图标，尚未收录图标的工具显示缩写。各品牌图标及其来源见第三方许可。[MIT许可证](LICENSE) · [第三方许可](第三方许可.txt)
