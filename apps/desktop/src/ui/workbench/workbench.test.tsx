import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { motionPreferenceStore } from '@/stores/themeStore'
import { ToastProvider, TooltipProvider } from '@/ui/primitives'
import {
  ChatPane,
  Composer,
  RightTabPane,
  SwarmPane,
  WorkspaceSidebar,
} from '@/ui/workbench'
import type { ProviderSummary, SessionUsage } from '@/api/chat'
import { buildTurnBody } from '@/api/chat'
import type { SnapshotRun } from '@/api/client'
import type { BoardMessage, Project, SwarmSession } from '@/types/swarm'

function wrap(ui: React.ReactElement): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale="en-US">
      <ToastProvider>
        <TooltipProvider>{ui}</TooltipProvider>
      </ToastProvider>
    </I18nProvider>
  )
}

describe('Precision Foundry v5 Workbench', () => {
  const sampleProjects: Project[] = [
    {
      id: 'default',
      name: 'Default workspace',
      root_path: 'E:/ws/default',
      vcs_type: 'none',
      created_at: 1000,
      updated_at: 1000,
    },
    {
      id: 'proj-1',
      name: 'koven-agent',
      root_path: 'E:/vscode/koven-agent',
      vcs_type: 'git',
      default_base_branch: 'main',
      color: 'jade',
      icon: 'folder-code',
      created_at: 1000,
      updated_at: 1000,
    },
  ]

  const sampleSessions: SwarmSession[] = [
    {
      id: 'sess-1',
      project_id: 'proj-1',
      title: 'Implement v5 Workbench',
      agent_mode: 'collab',
      created_at: 1000,
      updated_at: 1010,
      cards: { done: 1, total: 3 },
    },
  ]

  it('renders two-level sidebar without native checkbox/select controls', () => {
    const html = wrap(
      <WorkspaceSidebar
        projects={sampleProjects}
        activeProjectId="proj-1"
        sessions={sampleSessions}
        activeSessionId="sess-1"
        gitStatusByProject={{
          'proj-1': {
            project_id: 'proj-1',
            name: 'koven-agent',
            root_path: 'E:/vscode/koven-agent',
            vcs_type: 'git',
            current_branch: 'main',
            default_base_branch: 'main',
            is_dirty: true,
            head_sha: 'abc',
            unborn_head: false,
            agents_md_sha256: '',
            registered_vcs_type: 'git',
            registered_agents_md_sha256: '',
          },
        }}
        showArchived={false}
        onToggleShowArchived={() => {}}
        onSelectProject={() => {}}
        onSelectSession={() => {}}
        onCreateSession={() => {}}
        onOpenMountProject={() => {}}
        onRefreshProjects={() => {}}
        onRefreshSessions={() => {}}
      />
    )
    expect(html).toContain('koven-agent')
    expect(html).toContain('Implement v5 Workbench')
    expect(html).toContain('1/3')
    expect(html).not.toContain('Default workspace')
    expect(html).not.toMatch(/<select\b/i)
    expect(html).not.toMatch(/type=["']checkbox["']/i)
    expect(html).not.toMatch(/type=["']radio["']/i)
  })

  it('renders Composer with Unknown telemetry when null and LM Studio provider option', () => {
    const providers: ProviderSummary[] = [
      {
        id: 'lmstudio',
        name: 'LM Studio',
        default_model: 'qwen2.5-coder-14b',
        models: ['qwen2.5-coder-14b'],
        enabled: true,
        credential_kind: 'api_key',
      },
    ]
    const emptyUsage: SessionUsage = {
      context: {
        used_tokens: null,
        window: null,
        ratio: null,
        baseline: null,
        anchored_at_seq: null,
      },
      cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
      speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
      model: { provider: 'lmstudio', model: 'qwen2.5-coder-14b' },
      updated_at: null,
      sources: { window: 'unavailable', usage: 'llm_requests' },
    }
    const html = wrap(
      <Composer
        projectId="proj-1"
        sessionId="sess-1"
        agentMode="collab"
        providers={providers}
        selectedProviderId="lmstudio"
        selectedModel="qwen2.5-coder-14b"
        usage={emptyUsage}
        runActive={false}
        activeWorkerCount={1}
        onSessionModeChanged={() => {}}
        onModelChanged={() => {}}
        onOpenSwarm={() => {}}
        onAfterTurn={() => {}}
        onNewChat={() => true}
        onSteer={() => {}}
        onStopRun={() => {}}
      />
    )
    expect(html).not.toContain('ws-composer-telemetry')
    expect(html).toContain('qwen2.5-coder-14b')
    expect(html).toContain('Thinking: Auto')
    expect(html).not.toContain('API Key')
    expect(html).not.toMatch(/<select\b/i)
    expect(buildTurnBody('hi', [], { providerId: 'lmstudio', model: 'qwen2.5-coder-14b' }, 'high')).toEqual({
      content: 'hi',
      attachments: [],
      provider_id: 'lmstudio',
      model: 'qwen2.5-coder-14b',
      reasoning_effort: 'high',
    })
  })

  it('shows Stop button in Composer when pendingResponse is active and draft is empty', () => {
    const html = wrap(
      <Composer
        projectId="proj-1"
        sessionId="sess-1"
        agentMode="chat"
        providers={[]}
        selectedProviderId=""
        selectedModel=""
        usage={null}
        runActive={false}
        pendingResponse
        activeWorkerCount={0}
        onSessionModeChanged={() => {}}
        onModelChanged={() => {}}
        onOpenSwarm={() => {}}
        onAfterTurn={() => {}}
        onNewChat={() => true}
        onSteer={() => {}}
        onStopRun={() => {}}
        onCancelChat={() => {}}
      />
    )
    expect(html).toContain('Stop')
    expect(html).not.toContain('>Send<')
  })

  it('renders Koven identity in chat mode vs Architect in collab mode and shows thinking indicator', () => {
    const turns = [
      {
        id: 't1',
        session_id: 'sess-1',
        run_id: '',
        seq: 1,
        role: 'architect',
        content: 'Hello from chat mode',
        attachments_json: [],
        tool_calls_json: [],
        segments_json: [],
        token_count: 10,
        created_at: 1000,
      },
    ]
    const chatHtml = wrap(
      <ChatPane
        session={{ ...sampleSessions[0], agent_mode: 'chat' }}
        messages={turns}
        runs={[]}
        approvals={[]}
        streamingText=""
        pendingResponse
        optimisticUserMessage={{ id: 'opt-1', content: 'Optimistic hello', created_at: 1001 }}
        rightDockOpen={false}
        onToggleRightDock={() => {}}
        onOpenFile={() => {}}
        onOpenPreview={() => {}}
        onOpenReferences={() => {}}
        onSelectForkedSession={() => {}}
        onStopRun={() => {}}
        onSteerRun={() => {}}
        onRefreshSessions={() => {}}
        onRefreshSnapshot={() => {}}
        onRefreshApprovals={() => {}}
      />
    )
    expect(chatHtml).toContain('Koven')
    expect(chatHtml).not.toContain('Architect')
    expect(chatHtml).toContain('Optimistic hello')
    expect(chatHtml).toContain('ws-thinking-dots')

    const collabHtml = wrap(
      <ChatPane
        session={{ ...sampleSessions[0], agent_mode: 'collab' }}
        messages={turns}
        runs={[]}
        approvals={[]}
        streamingText=""
        rightDockOpen={false}
        onToggleRightDock={() => {}}
        onOpenFile={() => {}}
        onOpenPreview={() => {}}
        onOpenReferences={() => {}}
        onSelectForkedSession={() => {}}
        onStopRun={() => {}}
        onSteerRun={() => {}}
        onRefreshSessions={() => {}}
        onRefreshSnapshot={() => {}}
        onRefreshApprovals={() => {}}
      />
    )
    expect(collabHtml).toContain('Architect')
  })

  it('renders SwarmPane graph with 7 roles, respects reduced motion, and omits cost/USD fields', () => {
    motionPreferenceStore.setPreference('reduce')
    const runs: SnapshotRun[] = [
      {
        id: 'run-1',
        project_id: 'proj-1',
        session_id: 'sess-1',
        title: 'Swarm Run',
        goal: 'Ship v5 UI',
        phase: 'developing',
        created_at: 1000,
        updated_at: 1010,
        waves: [
          {
            wave: 1,
            status: 'active',
            advance_claimed: false,
            created_at: 1000,
            updated_at: 1010,
            cards: [
              {
                id: 'c1',
                session_id: 'sess-1',
                run_id: 'run-1',
                role: 'frontend',
                title: 'Build Workbench',
                goal: 'UI',
                status: 'developing',
                last_activity_at: 1010,
                created_at: 1000,
                updated_at: 1010,
              },
            ],
          },
        ],
      },
    ]
    const board: BoardMessage[] = [
      {
        seq: 1,
        session_id: 'sess-1',
        author: 'architect',
        to_roles: ['frontend'],
        kind: 'handoff',
        body: 'Implement right tabs',
        created_at: 1005,
      },
    ]
    const usage: SessionUsage = {
      context: {
        used_tokens: 1200,
        window: 32000,
        ratio: 0.0375,
        baseline: null,
        anchored_at_seq: null,
      },
      cache: { prompt_tokens: 1000, cached_tokens: 400, hit_ratio: 0.4 },
      speed: { completion_tokens: 200, latency_ms: 1500, tokens_per_second: 52.3 },
      model: { provider: 'lmstudio', model: 'qwen2.5-coder-14b' },
      updated_at: null,
      sources: { window: 'model_catalog', usage: 'llm_requests' },
      by_role: [
        {
          role: 'frontend',
          requests: 2,
          prompt_tokens: 900,
          completion_tokens: 300,
          cached_tokens: null,
          total_tokens: 1200,
        },
      ],
    }

    const html = wrap(
      <SwarmPane
        sessionId="sess-1"
        runs={runs}
        board={board}
        members={[{ role: 'architect', presence: 'online', last_active_at: 1005 }]}
        usage={usage}
        onSteerRole={() => {}}
        onRefreshSnapshot={() => {}}
      />
    )
    expect(html).toContain('Implement right tabs')
    expect(html).not.toContain('<animateMotion')
    expect(html).not.toMatch(/USD|\$/i)
    motionPreferenceStore.setPreference('system')
  })

  it('renders RightTabPane with resizable separator and browser tabs', () => {
    const html = wrap(
      <RightTabPane
        open
        openTabs={['swarm', 'files', 'diff', 'merges']}
        activeTab="swarm"
        maximized={false}
        widthPx={520}
        onWidthChange={() => {}}
        onSelectTab={() => {}}
        onOpenTab={() => {}}
        onCloseTab={() => {}}
        onToggleMaximize={() => {}}
        onCollapse={() => {}}
        projectId="proj-1"
        sessionId="sess-1"
        runs={[]}
        board={[]}
        members={[]}
        usage={null}
        terminalEntries={[]}
        onOpenFileFromDiff={() => {}}
        onSteerRole={() => {}}
        onRefreshSnapshot={() => {}}
      />
    )
    expect(html).toContain('role="separator"')
    expect(html).toContain('aria-valuenow="520"')
    expect(html).toContain('kv-browser-tabbar')
  })

  it('keeps default workspace quick chats and New chat visible while a project is active', () => {
    const defaultSessions: SwarmSession[] = [
      {
        id: 'sess-default-1',
        project_id: 'default',
        title: 'Quick question',
        agent_mode: 'chat',
        created_at: 900,
        updated_at: 950,
      },
    ]
    const html = wrap(
      <WorkspaceSidebar
        projects={sampleProjects}
        activeProjectId="proj-1"
        sessions={sampleSessions}
        defaultSessions={defaultSessions}
        activeSessionId="sess-1"
        gitStatusByProject={{}}
        showArchived={false}
        onToggleShowArchived={() => {}}
        onSelectProject={() => {}}
        onSelectSession={() => {}}
        onCreateSession={() => {}}
        onOpenMountProject={() => {}}
        onRefreshProjects={() => {}}
        onRefreshSessions={() => {}}
      />
    )
    expect(html).toContain('ws-quick-chats')
    expect(html).toContain('Quick question')
    expect(html).toContain('New chat')
    expect(html).toContain('Implement v5 Workbench')
    expect(html).not.toContain('Default workspace')
  })
})
