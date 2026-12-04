/**
 * P4-06 配置中心行为测试（SSR + 纯逻辑，不依赖 jsdom）。
 *
 * 覆盖卡片、权限矩阵、乐观锁提示、扩展安装状态机与导入计数；
 * 所有断言只看真实渲染/真实状态迁移，不 mock 成功态。
 */

import { describe, expect, it } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { RoleId } from '@/types/swarm'
import { ExtensionCard, curateExtensions } from './ExtensionsTab'
import { ImportPanel, ProviderCard } from './ModelsTab'
import RolesTab, { PermissionMatrix, RoleCard } from './RolesTab'
import type { ImportSource, McpCatalogEntry, ProviderRecord, RoleProfileRecord } from './settingsApi'
import {
  CAPABILITY_TOOL,
  ROLE_IDS,
  createMatrixState,
  initialInstallState,
  installReducer,
  matrixDirtyCount,
  matrixPatches,
  providerTestBadge,
  saveNotice,
  summarizeImportSources,
  toggleMatrixCell,
} from './settingsModel'

const PROVIDERS: ProviderRecord[] = [
  {
    id: 'deepseek',
    name: 'DeepSeek',
    type: 'openai',
    base_url: 'https://api.deepseek.com/v1',
    default_model: 'deepseek-chat',
    models: ['deepseek-chat'],
    enabled: true,
    has_key: true,
    timeout_s: 120,
  },
]

function roleProfile(role: RoleId, overrides: Partial<RoleProfileRecord> = {}): RoleProfileRecord {
  return {
    role,
    provider_id: 'deepseek',
    model: 'deepseek-chat',
    reasoning_effort: 'medium',
    max_concurrent: 1,
    timeout_seconds: 600,
    max_turns: 40,
    skill_budget_chars: 48_000,
    tool_overrides: {},
    mcp_server_ids: [],
    custom_instructions: '',
    accent: null,
    ...overrides,
  }
}

const ROLES: RoleProfileRecord[] = [
  roleProfile('architect', { tool_overrides: { write_file: false, run_command: false } }),
  roleProfile('researcher', { tool_overrides: { write_file: false } }),
  roleProfile('frontend'),
  roleProfile('backend'),
  roleProfile('security', { tool_overrides: { write_file: false } }),
  roleProfile('docs'),
  roleProfile('verifier', { tool_overrides: { write_file: false } }),
]

const CATALOG: McpCatalogEntry[] = [
  {
    id: 'playwright',
    name: 'Playwright',
    description: 'browser',
    command: 'npx',
    args: [],
    requires: 'npx',
    risk_level: 'medium',
    category: 'browser',
    installed: false,
    requires_confirm: false,
    runtime_available: true,
    runtime: { requires: 'npx', available: true, path: 'npx', hint: '' },
  },
]

function render(node: ReactNode): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale="zh-CN">{node}</I18nProvider>
  )
}

describe('配置中心 · Provider 卡', () => {
  it('只显示掩码与「已加密」徽章，渲染结果不含 Key 明文', () => {
    const leaked = { ...PROVIDERS[0], api_key: 'sk-live-SECRET-1234' }
    const html = render(
      <ProviderCard
        provider={leaked}
        testing={false}
        toggling={false}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    )
    expect(html).toContain('••••••••')
    expect(html).toContain('已加密')
    expect(html).not.toContain('sk-live')
    expect(html).not.toContain('SECRET')
  })

  it('清除密钥不再靠按钮文字变身：首屏无对话框，按钮保持「清除」', () => {
    const html = render(
      <ProviderCard
        provider={PROVIDERS[0]}
        testing={false}
        toggling={false}
        onTest={() => undefined}
        onToggle={() => undefined}
        onClearKey={() => undefined}
      />
    )
    expect(html).toContain('data-provider-key-clear="' + PROVIDERS[0].id + '"')
    expect(html).toContain('清除')
    expect(html).not.toContain('确认清除')
    expect(html).not.toContain('data-provider-key-clear-confirm')
    expect(html).not.toContain('role="dialog"')
  })

  it('真实失败结果渲染错误码，不显示「可用」', () => {
    const badge = providerTestBadge({
      ok: false,
      provider_id: 'deepseek',
      model: 'deepseek-chat',
      latency_ms: 0,
      status_code: 401,
      error_code: 'AUTH_FAILED',
      message: 'invalid key',
    })
    expect(badge.tone).toBe('fail')
    expect(badge.detail).toBe('AUTH_FAILED')
    expect(badge.statusKey).toBe('settings.provider.unavailable')
  })
})

describe('配置中心 · 角色卡', () => {
  it('architect 的写与执行开关被禁用，并标注原因', () => {
    const html = render(
      <RoleCard
        profile={ROLES[0]}
        providers={PROVIDERS}
        revision="abc123456789"
        saving={false}
        notice={null}
        onModelChange={() => undefined}
        onReasoningChange={() => undefined}
        onToggleTool={() => undefined}
        onSaveInstructions={() => undefined}
      />
    )
    expect(html).toContain('架构安全红线：总控不写文件')
    expect(html).toContain('架构安全红线：总控不执行命令')
    expect(html).toContain('disabled')
    expect(html).toContain('版本 abc12345')
  })

  it('普通角色渲染自定义指令输入框', () => {
    const html = render(
      <RoleCard
        profile={ROLES[2]}
        providers={PROVIDERS}
        revision={undefined}
        saving={false}
        notice={null}
        onModelChange={() => undefined}
        onReasoningChange={() => undefined}
        onToggleTool={() => undefined}
        onSaveInstructions={() => undefined}
      />
    )
    expect(html).toContain('<textarea')
    expect(html).toContain('前端')
  })

  it('列出提供方全部模型，非默认模型可选，并带思考强度下拉', () => {
    const multi: ProviderRecord = {
      ...PROVIDERS[0],
      id: 'xiaomi',
      name: '小米',
      default_model: 'mimo-v2-flash',
      models: ['mimo-v2-flash', 'mimo-v2-pro', 'mimo-v2-max'],
    }
    const profile = roleProfile('frontend', {
      provider_id: 'xiaomi',
      model: 'mimo-v2-max',
      reasoning_effort: 'high',
    })
    const html = render(
      <RoleCard
        profile={profile}
        providers={[multi]}
        revision={undefined}
        saving={false}
        notice={null}
        onModelChange={() => undefined}
        onReasoningChange={() => undefined}
        onToggleTool={() => undefined}
        onSaveInstructions={() => undefined}
      />
    )
    expect(html).toContain('data-testid="role-model-frontend"')
    expect(html).toContain('<option value="mimo-v2-max" selected=""')
    expect(html).toContain('<option value="mimo-v2-pro"')
    expect(html).toContain('跟随主模型')
    expect(html).toContain('data-testid="role-reasoning-frontend"')
    expect(html).toMatch(/<option value="high" selected=""/)
  })
})

describe('配置中心 · 权限矩阵', () => {
  it('点击普通格子会标脏，锁死格子不可切换', () => {
    let state = createMatrixState(ROLES)
    state = toggleMatrixCell(state, 'architect', 'write')
    expect(matrixDirtyCount(state)).toBe(0)
    state = toggleMatrixCell(state, 'frontend', 'write')
    expect(matrixDirtyCount(state)).toBe(1)
  })

  it('保存补丁带全量工具名，避免覆盖其他 override', () => {
    let state = createMatrixState(ROLES)
    state = toggleMatrixCell(state, 'frontend', 'search')
    const patches = matrixPatches(state)
    expect(patches).toHaveLength(1)
    expect(Object.keys(patches[0].tool_overrides).sort()).toEqual(
      Object.values(CAPABILITY_TOOL).sort()
    )
  })

  it('保存失败时原样展示错误码', () => {
    const html = render(
      <PermissionMatrix
        state={createMatrixState(ROLES)}
        saving={false}
        error={{ code: 'WRITE_FORBIDDEN', message: '架构锁定', status: 403, hint: '' }}
        notice={null}
        onToggle={() => undefined}
        onSave={() => undefined}
        onReset={() => undefined}
      />
    )
    expect(html).toContain('WRITE_FORBIDDEN')
    expect(html).toContain('架构锁定')
  })

  it('409 被识别为冲突并提示刷新', () => {
    const notice = saveNotice(409, 'PROFILE_CONFLICT', 'changed')
    expect(notice.kind).toBe('conflict')
  })
})

describe('配置中心 · 扩展安装', () => {
  it('安装失败不写入 installed，错误码保留', () => {
    const initial = initialInstallState(CATALOG)
    const failed = installReducer(initial, {
      type: 'failed',
      id: 'playwright',
      code: 'MCP_RUNTIME_MISSING',
    })
    expect(failed.installed).not.toContain('playwright')
    expect(failed.errors.playwright).toBe('MCP_RUNTIME_MISSING')
  })

  it('安装成功才标记已安装', () => {
    const installed = installReducer(initialInstallState(CATALOG), {
      type: 'installed',
      id: 'playwright',
    })
    expect(installed.installed).toContain('playwright')
  })

  it('失败卡片不渲染「已安装」动作', () => {
    const html = render(
      <ExtensionCard
        entry={CATALOG[0]}
        installed={false}
        installing={false}
        confirming={false}
        error={{ code: 'MCP_INSTALL_PROBE_FAILED', message: '连接失败', status: 502, hint: '' }}
        onInstall={() => undefined}
      />
    )
    expect(html).toContain('MCP_INSTALL_PROBE_FAILED')
    expect(html).toContain('一键安装')
  })

  it('精选目录固定包含 Playwright / 电脑操控 / 内置 Python / Web 搜索', () => {
    const full: McpCatalogEntry[] = ['playwright', 'windows-computer-use', 'python-mcp', 'web-search'].map(
      (id) => ({ ...CATALOG[0], id, name: id, installed: false })
    )
    expect(curateExtensions(full).map((entry) => entry.id)).toEqual([
      'playwright',
      'windows-computer-use',
      'python-mcp',
      'web-search',
    ])
  })
})

describe('配置中心 · 只读导入', () => {
  it('导入预览按来源统计条目数', () => {
    const sources: ImportSource[] = [
      {
        id: 'hermes',
        label: 'Hermes',
        detected: true,
        paths: ['C:/Users/x/.hermes/config.json'],
        count: 3,
        items: [],
      },
      {
        id: 'claude',
        label: 'Claude',
        detected: false,
        paths: [],
        count: 0,
        items: [],
      },
    ]
    const summary = summarizeImportSources(sources)
    expect(summary.detected).toBe(1)
    expect(summary.total).toBe(3)
  })

  it('导入面板显示「3 项可导入」与未检测来源', () => {
    const sources: ImportSource[] = [
      {
        id: 'hermes',
        label: 'Hermes',
        detected: true,
        paths: ['C:/Users/x/.hermes/config.json'],
        count: 3,
        items: [],
      },
      {
        id: 'cursor',
        label: 'Cursor',
        detected: false,
        paths: [],
        count: 0,
        items: [],
      },
    ]
    const html = render(
      <ImportPanel
        sources={sources}
        busy={null}
        notice={null}
        error={null}
        onRefresh={() => undefined}
        onApply={() => undefined}
      />
    )
    expect(html).toContain('3 项可导入')
    expect(html).toContain('未检测到')
    expect(html).toContain('绝不修改源文件')
  })
})

describe('配置中心 · 团队预设', () => {
  it('说明只影响新对话', () => {
    const html = render(<RolesTab />)
    expect(html).toContain('只影响新对话')
    expect(html).toContain('团队预设')
    expect(ROLE_IDS).toHaveLength(7)
  })
})
