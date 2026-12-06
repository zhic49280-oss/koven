# 后端能力面（API surface）

> 这份文件由 `scripts/export_api_surface.py` 从 FastAPI OpenAPI、`cli.py`、`shared/ipc.ts` 生成；
> 换 UI 时先看这里。它不替代各模块的语义说明，但保证“有哪些入口”不会漏。

## 三层通道

| 通道 | 适用 UI | 入口 |
|---|---|---|
| HTTP `/api/v1/*` | 桌面 / 浏览器 / 任何客户端 | 本文件 §HTTP |
| WebSocket `/ws/events` | 桌面 / 浏览器 | 先用 `POST /auth/ws-ticket` 换 ticket，再带 ticket 连接 |
| CLI `koven ...` | 终端 | 本文件 §CLI |
| Electron IPC | 仅桌面壳 | 本文件 §桌面 IPC（浏览器 UI 必须用 HTTP 或浏览器原生能力替代） |

浏览器 UI 注意：后端已有 CORS（`null` / localhost 源）、所有 `/api/v1/*` 需要 `Authorization` 头（token）；
文件选择/保存、打开资源管理器、原生主题这些 IPC 能力在浏览器里没有等价物，需要单独做 Web 版。

## HTTP（143 个操作，28 组）

### approvals

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/approvals` | List Approvals |
| GET | `/api/v1/approvals/{approval_id}` | Get Approval |
| POST | `/api/v1/approvals/{approval_id}/decide` | Decide Approval |

### attachments

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/attachments/{attachment_id}` | Download Attachment |
| DELETE | `/api/v1/attachments/{attachment_id}` | Delete Attachment |
| POST | `/api/v1/projects/{project_id}/attachments` | Upload Attachment |

### auth

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/auth/ws-ticket` | Create Ws Ticket |

### capabilities

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/capabilities` | Get Capabilities |

### cards

| 方法 | 路径 | 说明 |
|---|---|---|
| PATCH | `/api/v1/cards/{card_id}` | Patch Card |

### diagnostics

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/diagnostics/export` | Export Diagnostics |

### evolution

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/evolution/proposals` | List Evolution Proposals |
| GET | `/api/v1/evolution/proposals/{proposal_id}` | Get Evolution Proposal |
| POST | `/api/v1/evolution/proposals/{proposal_id}/apply` | Apply Evolution Proposal |
| POST | `/api/v1/evolution/proposals/{proposal_id}/dismiss` | Dismiss Evolution Proposal |
| POST | `/api/v1/evolution/proposals/{proposal_id}/rollback` | Rollback Evolution Proposal |

### image

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/image/config` | Get Image Config |
| PUT | `/api/v1/image/config` | Put Image Config |
| POST | `/api/v1/image/generate` | Generate Image |
| GET | `/api/v1/image/models` | List Image Models |

### imports

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/import/apply` | Apply Import Source |
| GET | `/api/v1/import/sources` | List Import Sources |

### mcp

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/mcp/catalog` | List Catalog |
| GET | `/api/v1/mcp/servers` | List Servers |
| POST | `/api/v1/mcp/servers` | Create Server |
| PUT | `/api/v1/mcp/servers/{server_id}` | Update Server |
| DELETE | `/api/v1/mcp/servers/{server_id}` | Remove Server |
| POST | `/api/v1/mcp/servers/{server_id}/disable` | Disable Server |
| POST | `/api/v1/mcp/servers/{server_id}/enable` | Enable Server |
| POST | `/api/v1/mcp/servers/{server_id}/install` | Install Server |
| POST | `/api/v1/mcp/servers/{server_id}/test` | Test Server |

### memory

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/memory` | Get Memory |
| DELETE | `/api/v1/memory/{target}` | Clear Memory |

### merges

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/merges/{merge_id}/notify-architect` | Notify Architect |
| POST | `/api/v1/merges/{merge_id}/retry` | Retry Merge |
| GET | `/api/v1/projects/{project_id}/merges` | List Merges |
| POST | `/api/v1/sessions/{session_id}/merges` | Create Merge |

### models

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/models/meta` | Get Model Meta |
| POST | `/api/v1/models/refresh` | Refresh Models |

### notifications

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/notifications` | List Notifications |
| POST | `/api/v1/notifications/read-all` | Mark All Read |
| POST | `/api/v1/notifications/{notification_id}/read` | Mark Notification Read |

### oauth

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/nous/login/start` | Nous Login Start |
| GET | `/api/v1/nous/login/status` | Nous Login Status |
| POST | `/api/v1/nous/logout` | Nous Logout |
| GET | `/api/v1/oauth/providers` | List Oauth Providers |
| POST | `/api/v1/oauth/{provider}/callback` | Oauth Callback |
| POST | `/api/v1/oauth/{provider}/logout` | Oauth Logout |
| POST | `/api/v1/oauth/{provider}/start` | Start Oauth |
| GET | `/api/v1/oauth/{provider}/status` | Oauth Status |
| GET | `/api/v1/providers/catalog` | List Provider Catalog |

### other

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/health` | Health |

### plugins

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/plugins` | List Plugins |
| POST | `/api/v1/plugins/install` | Install Plugin |
| DELETE | `/api/v1/plugins/{plugin_id}` | Uninstall Plugin |
| POST | `/api/v1/plugins/{plugin_id}/disable` | Disable Plugin |
| POST | `/api/v1/plugins/{plugin_id}/enable` | Enable Plugin |

### projects

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/projects` | List Projects |
| POST | `/api/v1/projects` | Create Project |
| GET | `/api/v1/projects/{project_id}` | Get Project |
| DELETE | `/api/v1/projects/{project_id}` | Delete Project |
| GET | `/api/v1/projects/{project_id}/files` | List Project Files |
| GET | `/api/v1/projects/{project_id}/git-status` | Get Git Status |
| POST | `/api/v1/projects/{project_id}/init-git` | Init Project Git |

### providers

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/providers` | List Providers |
| POST | `/api/v1/providers` | Create Provider |
| GET | `/api/v1/providers/cli` | List Cli Backends |
| POST | `/api/v1/providers/cli-worker/run` | Run Card With Cli Worker |
| POST | `/api/v1/providers/cli/ask` | Ask With Cli |
| POST | `/api/v1/providers/cli/{cli_id}` | Create Cli Provider |
| POST | `/api/v1/providers/cli/{cli_id}/worker` | Create Cli Worker Provider |
| GET | `/api/v1/providers/codex` | Codex Status |
| POST | `/api/v1/providers/codex` | Create Codex Provider |
| POST | `/api/v1/providers/from-preset` | Create Provider From Preset |
| GET | `/api/v1/providers/presets` | List Provider Presets |
| PUT | `/api/v1/providers/{provider_id}` | Update Provider |
| DELETE | `/api/v1/providers/{provider_id}` | Delete Provider |
| DELETE | `/api/v1/providers/{provider_id}/key` | Clear Provider Key |
| GET | `/api/v1/providers/{provider_id}/models` | Provider Models |
| POST | `/api/v1/providers/{provider_id}/test` | Test Provider |

### roles

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/roles` | List Roles |
| GET | `/api/v1/roles/revisions` | Role Revisions |
| GET | `/api/v1/roles/{role}` | Get Role |
| PUT | `/api/v1/roles/{role}` | Update Role |
| POST | `/api/v1/roles/{role}/reset` | Reset Role |
| GET | `/api/v1/team-presets` | Get Team Presets |
| POST | `/api/v1/team-presets/{preset_id}/apply` | Apply Team Preset |

### search

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/search` | Run Search |
| GET | `/api/v1/search/backends` | Get Search Backends |
| PUT | `/api/v1/search/backends` | Put Search Backends |
| POST | `/api/v1/search/fetch` | Fetch Page |
| GET | `/api/v1/search/managed` | Get Search Managed |
| PUT | `/api/v1/search/provider` | Select Search Provider |
| GET | `/api/v1/search/providers` | List Search Providers |
| GET | `/api/v1/search/sources` | List Sources |
| POST | `/api/v1/search/test` | Test Source |

### secrets

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/secrets` | List Secrets |
| GET | `/api/v1/secrets/catalog` | List Catalog |
| GET | `/api/v1/secrets/import/cli` | Scan Cli Sources |
| POST | `/api/v1/secrets/import/cli` | Import Cli Source |
| PUT | `/api/v1/secrets/{secret_id}` | Set Secret |
| DELETE | `/api/v1/secrets/{secret_id}` | Delete Secret |
| POST | `/api/v1/secrets/{secret_id}/test` | Test Secret |

### sessions

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/projects/{project_id}/sessions` | List Sessions |
| POST | `/api/v1/projects/{project_id}/sessions` | Create Session |
| POST | `/api/v1/sessions/batch` | Batch Sessions |
| GET | `/api/v1/sessions/{session_id}` | Get Session |
| PATCH | `/api/v1/sessions/{session_id}` | Patch Session |
| DELETE | `/api/v1/sessions/{session_id}` | Delete Session |
| GET | `/api/v1/sessions/{session_id}/board` | Session Board |
| POST | `/api/v1/sessions/{session_id}/compact` | Post Session Compact |
| GET | `/api/v1/sessions/{session_id}/diff` | Session Diff |
| POST | `/api/v1/sessions/{session_id}/export` | Export Session Endpoint |
| POST | `/api/v1/sessions/{session_id}/fork` | Fork Session |
| POST | `/api/v1/sessions/{session_id}/prune` | Post Session Prune |
| POST | `/api/v1/sessions/{session_id}/references` | Create Session Reference |
| GET | `/api/v1/sessions/{session_id}/references` | List Session References |
| GET | `/api/v1/sessions/{session_id}/references/{target_session_id}/turns` | Read External Turns |
| POST | `/api/v1/sessions/{session_id}/review` | Review Session Diff |
| GET | `/api/v1/sessions/{session_id}/snapshot` | Session Snapshot |
| GET | `/api/v1/sessions/{session_id}/usage` | Get Session Usage |

### skills

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/skills` | List Skills |
| POST | `/api/v1/skills` | Create Skill |
| GET | `/api/v1/skills/route` | Route Skills |
| DELETE | `/api/v1/skills/{skill_id}` | Delete Skill |
| POST | `/api/v1/skills/{skill_id}/disable` | Disable Skill |
| POST | `/api/v1/skills/{skill_id}/enable` | Enable Skill |
| POST | `/api/v1/skills/{skill_id}/open` | Open Skill Dir |

### system

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/system/config` | Get System Config |
| PUT | `/api/v1/system/config` | Set System Config |
| POST | `/api/v1/system/open-dir` | Open Dir |
| GET | `/api/v1/system/paths` | System Paths |
| GET | `/api/v1/system/ping` | System Ping |

### team

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/team/members` | List Team Members |
| POST | `/api/v1/team/members` | Create Team Member |
| PATCH | `/api/v1/team/members/{member_id}` | Update Team Member |
| DELETE | `/api/v1/team/members/{member_id}` | Archive Team Member |

### turns

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/sessions/{session_id}/runs/{run_id}/advance` | Advance Run |
| POST | `/api/v1/sessions/{session_id}/runs/{run_id}/interrupt` | Interrupt Run |
| POST | `/api/v1/sessions/{session_id}/steer` | Steer Session |
| POST | `/api/v1/sessions/{session_id}/turns` | Create Turn |

### updates

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/updates/check` | Check Updates |
| POST | `/api/v1/updates/download` | Download Update |
| POST | `/api/v1/updates/install` | Install Update |

## WebSocket

- `GET /api/v1/auth/ws-ticket` → `{ticket}`（一次性，短时有效）
- `WS /ws/events?ticket=...&since_seq=...`：服务端推送事件；收到 `sync.snapshot_required` 后重拉 snapshot。

## CLI

| 命令 |
|---|
| `koven config` |
| `koven desktop` |
| `koven doctor` |
| `koven export` |
| `koven get` |
| `koven list` |
| `koven models` |
| `koven path` |
| `koven refresh` |
| `koven run` |
| `koven serve` |
| `koven sessions` |
| `koven set` |
| `koven setup` |
| `koven setup-browser` |
| `koven setup-node` |
| `koven shortcut` |
| `koven skills` |
| `koven status` |
| `koven test` |
| `koven tools` |
| `koven uninstall` |
| `koven update` |

## 桌面 IPC（浏览器 UI 不可用）

| 名称 | 通道 |
|---|---|
| runtime | `ds:runtime` |
| pickDirectory | `dialog:pickDirectory` |
| openInExplorer | `shell:openInExplorer` |
| openInTerminal | `shell:openInTerminal` |
| readClipboardImage | `clipboard:readImageAsPng` |
| engineConfig | `engine:getConfig` |
| engineStatus | `engine:getStatus` |
| engineTest | `engine:testConnection` |
| engineSave | `engine:saveConfig` |
| saveFile | `dialog:saveFile` |
| writeCrashLog | `diagnostics:writeCrashLog` |
| themeSet | `theme:setSource` |
| pickDirectory | `ds:pickDirectory` |
| openInExplorer | `ds:openInExplorer` |
