# Koven 0.2.17

修 `koven update` 的本地包提示：消息排在上下文之后，并明确「这个本地包被忽略了」。

## 变了什么

- 无参数 `koven update` 时，`<home>/updates` 里的旧产物会被版本比较挡掉；
  以前这条提示插在页首，用户以为升级失败。
- 现在提示跟在「模式 / 家目录 / 版本」之后，并写明是被忽略（因为不比已装版本新）。

## 安装

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"
```
