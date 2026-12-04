# Koven 0.2.18

新增 `koven uninstall`：一条命令卸干净，默认保留数据。

## 新增

```bash
koven uninstall            # 卸 CLI / 桌面壳 / PATH 条目 / 快捷方式，保留 <home>
koven uninstall --purge    # 连数据根一起删（配置、密钥、会话、日志）
koven uninstall --dry-run  # 只打印将要做的事
```

## 其他

- uv 未安装时不再刷屏，只留一行提示
- 安装日志去掉 uv 下载 URL 回显
- 面向用户的安装/更新说明写进 `README.md` 与 Release notes，不再塞进终端输出

## 已知问题（0.2.19 修掉）

- Windows 上受管环境（uv tool / pipx）就地 `uv tool uninstall` 会因 venv 被占用
  报 `os error 5 拒绝访问`，卸载实际没生效
- 没有快捷方式记录时，`Path("")` 等于当前目录，卸载会报 `[WinError 5] 拒绝访问。: '.'`

还用这个版本请直接升 0.2.19。
