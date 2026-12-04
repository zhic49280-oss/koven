# Koven 0.2.22

修两个 `koven update` 的交互问题（都不影响已装好的版本，只是升级体验）。

## 修了什么

- **桌面同版本不再重复下载**：以前版本比较发生在「下载并解包 150MB 之后」，
  桌面已经是 0.2.21 也会再下一次。现在先问 Release 的 tag，同版本直接
  `✓ Desktop 0.2.21 已是最新，跳过下载与替换`（`--force` 可强制重装）。
- **PATH 上不是受管的 koven 时明确告警**：真机上 PATH 残留了 e2e 沙箱目录
  （`E:\\tmp\\koven-e2e-0217\\bin` 等）排在 `%LOCALAPPDATA%\\Koven\\bin` 之前，
  `koven update` 实际跑的是旧测试副本，装法被判 external、升级被拒，看起来像升级坏了。
  现在会打印 `PATH resolves to <那个>；this run uses the managed CLI at <受管路径>`。

## 验证

- `pytest tests/test_cli_update.py tests/test_cli_uninstall.py` → 42 passed
- 4 个门禁 PASS
