# 新会话启动提示词

> 用法：把下面 `---` 之间的整段复制给新会话。提示词只做「强制读文档 + 启动顺序 + 防编造纪律」，
> 具体事实全在文档里（入口见 `docs/README.md`），避免两份内容打架。

---

**第一步（硬性要求，不许跳过）**：按顺序完整读这四份文档，再用三句话复述给我：
①这个项目是什么、②CLI / 引擎 / 桌面三层怎么分工、③当前最该先动手的三条。

1. `E:\vscode\dev-swarm-desktop\docs\README.md` —— 文档索引，标明哪份是当前事实来源、哪份是历史存档
2. `E:\vscode\dev-swarm-desktop\docs\archive\HANDOFF.md` —— 架构、命令清单、文件地图、待修（含根因；历史存档，事实仍有效）
3. `E:\vscode\dev-swarm-desktop\docs\BACKLOG.md` §F.4 —— 已关闭项与**仍未验证**项
4. `E:\vscode\dev-swarm-desktop\docs\INSTALL-LAYOUT.md` —— 安装后 uv / Python / Node / 浏览器 / 桌面壳各落在哪

复述完再动代码。**没读就开始改代码 = 不合格。**

我是 Koven 的开发者，你接手继续推进。仓库 `E:\vscode\dev-swarm-desktop`，分支 `main`，
GitHub `https://github.com/zhic49280-oss/koven`（private）。上面几份文档互相不重复；
与代码冲突时，以文档 + 代码为准，并当场把文档改对。

按这个顺序执行：
1. 读上面四份文档，复述。
2. 跑基线：`npm --prefix apps/desktop run typecheck` 与
   `npm --prefix apps/desktop run test`（当前约 52 files / 440 tests），
   以及 `python scripts/check_import_layers.py`，确认是绿的。
3. 读 `docs/BACKLOG.md` 的「仍未验证」清单，按「影响体验 > 影响正确性 > 打磨」排序，
   告诉我你先做哪三条，等我确认后再动手。

**防编造纪律（最常被质疑的几条）**
- 任何「这个功能没有 / 文件不存在 / 基线就是坏的」都必须先 `rg` 或 `read_file` 拿证据再说；
  不许凭印象下结论。
- 报告里贴真实命令与输出；没跑的测试写「未运行」，不许自报绿。
- 子代理的结论只是自报：合并前必须自己重跑相关测试 + 四道门禁；它说全绿不等于主仓绿。
- 说「和 Hermes 一样」时，先去 `%LOCALAPPDATA%\hermes`（或它的仓库）读实现，别用单个文件名猜。

硬性约束：
- 测试只跑 typecheck + vitest + 相关 pytest；**Playwright/E2E 只在发版前跑一次**，UI 由我实测反馈。
- 不要求每次跑全量；但「一批卡合并完」要跑一次后端全量（当前基线 1169 passed，只增不减）。
- 打包不要每改一组就打；全部改完统一打一次，再升级我机器上的安装。
- 可以用子代理并行；`cherry-pick` 与冲突自己解决，别把冲突丢给我。
- 每合并 3–5 张卡就提交；里程碑打 tag。没有提交点 = 没有回退点。
- 不要改 `.env` / 密钥，不要 `push --force`，不要动我已有的数据。

---

## 维护备注（不用发给新会话）

- 「先复述再动手」是为了验证它真读了文件，而不是扫一眼就开工。
- 待修优先级交给它自己排、再找用户确认：直接给死命令会让它跳过对现状的判断。
- 交接文档更新后这里不用改——提示词只指向路径。
