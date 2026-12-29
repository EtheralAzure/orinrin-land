# eratw 资源同步

适用于 Windows、Python 3.11 及以上。无需第三方包。固定读取 F:\eratw\resources.lock 和 F:\eratw\resources，只允许 GitGud 的 dominare/eratw-resources 仓库。不会自动更新本体或追踪资源分支最新提交。

在本工具所在目录打开 PowerShell。首次运行时若文件全部匹配，执行 sync 建立 state/base.json。资源仍由 Git 管理时只允许校验和建立一致的基线，禁止写入游戏资源。

```powershell
python -B mirror.py check --refresh
python -B mirror.py sync
```

本体更新后，先关闭游戏，再运行以下命令。第一条只预览，第二条应用无冲突更新。锁定提交未变化时会使用校验过的缓存，仍逐文件计算本地哈希。

```powershell
python -B mirror.py check
python -B mirror.py sync
```

- check 默认不改资源和基线。可加 --refresh 重新获取所有分页。程序会创建本工具自己的运行锁。
- 缺失文件自动补齐。遇到本地内容不同于基线和目标时，整个更新停止。请先查看冲突，确定要替换全部冲突文件才执行 sync --repair。该选项会保留 state/backup-*，journal.json 中 changes 将路径映射到旧、新对象 ID，旧内容位于 old/旧对象ID。不要随意清除备份。
- 本地额外文件默认保留。若希望移除上次清单有、此次清单无且本地未改变的资源，更新前运行 check --prune，再运行 sync --prune。普通 sync 完成后，遗留文件成为本地额外文件。若游戏不能容忍旧资源残留，先核对保留列表。
- 新资源先放入 state/staging。下载失败可重跑原命令，已完成的文件会复用，未完成的单个文件从头下载。更新中断且存在 state/pending 时执行 python -B mirror.py recover，再重新检查。不要手工改动事务目录。若中断后文件已被其他程序修改，恢复会拒绝覆盖，请先单独备份并核查。
- 一次只运行一个实例。应用阶段逐个替换文件，并非整个目录瞬间切换。应用时不要启动游戏、更新本体或编辑资源。需要为差异文件、旧文件备份和最大单文件的临时副本预留空间。
- 退出码 0 表示锁定资源通过校验或恢复成功，1 表示有待处理差异或冲突，2 表示操作失败。额外文件只报告，不计入目标清单。
- 不支持符号链接、目录联接、仅大小写变更的路径或文件与目录互换。根层 .gitignore、.gitattributes、README.md、资源包说明.md 及 .bak、.tmp 不参与同步。保留 state/base.json 以识别本地修改。不要与其他同步工具同时使用。
- 工具不删除 Git 仓库。执行 python -B test_mirror.py -v 可在本目录临时夹具上运行离线测试。
