# Koven 0.2.25

两处真机问题：普通模式自称架构师、登录用内置浏览器窗口。

## 普通模式不再是架构师

- 根因：控制器循环对 `chat` / `collab` 共用同一段系统提示（"你是 Koven 的架构师…要 DoD/ev-*"），
  普通模式被当成开发模式。
- 现在按会话 `agent_mode` 分流：`chat` → 普通助手（直接对话，不建 Run、不拆卡、不派成员）；
  `collab` → 架构师（原提示不变）。

## 登录跳系统浏览器

- 根因：登录链接 `<a target="_blank">` 在 Electron 里默认开一个新的 **应用内** BrowserWindow，
  里面没有用户浏览器已保存的账号与密码管理器。
- 现在 `setWindowOpenHandler` + `will-navigate`：所有 http(s) 外链交给系统默认浏览器打开。

## 验证

- `pytest tests/test_controller_prompt.py` → 3 passed（chat 提示不含架构师/DoD/wave/ev-*）
- `tsc --noEmit` 无错；4 个门禁 PASS
