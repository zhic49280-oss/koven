import type { JSX } from 'react'
import { sessionAgentMode } from '@/api/sidebar'
import { ChatPane } from './ChatPane'
import { Composer } from './Composer'
import { ReferencesModal } from './ReferencesModal'
import { RightTabPane } from './RightTabPane'
import { WorkspaceSidebar } from './WorkspaceSidebar'
import type { UseWorkbenchControllerResult } from './useWorkbenchController'

export interface WorkbenchStageProps {
  controller: UseWorkbenchControllerResult
  onOpenMountProject?: () => void
  pendingFiles?: File[]
  onConsumedPendingFiles?: () => void
}

export function WorkbenchSidebarSlot({
  controller,
  onOpenMountProject,
}: WorkbenchStageProps): JSX.Element {
  return (
    <WorkspaceSidebar
      projects={controller.projects}
      activeProjectId={controller.activeProjectId}
      sessions={controller.sessions}
      defaultSessions={controller.defaultSessions}
      activeSessionId={controller.activeSessionId}
      gitStatusByProject={controller.gitStatusByProject}
      showArchived={controller.showArchived}
      onToggleShowArchived={controller.setShowArchived}
      onSelectProject={(pid) => void controller.selectProject(pid)}
      onSelectSession={(pid, sid) => void controller.selectSession(pid, sid)}
      onCreateSession={(pid) => void controller.createSessionInProject(pid)}
      onOpenMountProject={onOpenMountProject ?? (() => {})}
      onRefreshProjects={controller.refreshProjects}
      onRefreshSessions={controller.refreshSessions}
      onRefreshSnapshot={controller.refreshSnapshot}
    />
  )
}

export function WorkbenchStageSlot({
  controller,
  pendingFiles,
  onConsumedPendingFiles,
}: WorkbenchStageProps): JSX.Element {
  const activeRun =
    controller.runs.find(
      (r) => r.phase !== 'done' && r.phase !== 'failed' && r.phase !== 'interrupted'
    ) ?? null

  return (
    <>
      <ChatPane
        session={controller.activeSession}
        messages={controller.messages}
        runs={controller.runs}
        approvals={controller.approvals}
        streamingText={controller.streamingText}
        streamingReasoning={controller.streamingReasoning}
        activeToolName={controller.activeToolName}
        pendingResponse={controller.pendingResponse}
        optimisticUserMessage={controller.optimisticUserMessage}
        rightDockOpen={controller.rightDockOpen}
        onToggleRightDock={() => controller.openRightTab('swarm')}
        onOpenFile={(path) => controller.handleOpenFile(path)}
        onOpenPreview={(url) => controller.handleOpenPreview(url)}
        onOpenReferences={() => controller.setRefsOpen(true)}
        onSelectForkedSession={(pid, sid) => void controller.selectSession(pid, sid)}
        onStopRun={(rid) => controller.handleStopRun(rid)}
        onSteerRun={(text) => controller.handleSteerRun(text)}
        onRefreshSessions={controller.refreshSessions}
        onRefreshSnapshot={controller.refreshSnapshot}
        onRefreshApprovals={controller.refreshApprovals}
      />

      <Composer
        projectId={controller.activeProjectId}
        sessionId={controller.activeSessionId}
        agentMode={sessionAgentMode(controller.activeSession)}
        providers={controller.providers}
        selectedProviderId={controller.selectedProviderId}
        selectedModel={controller.selectedModel}
        usage={controller.usage}
        runActive={activeRun !== null}
        pendingResponse={controller.pendingResponse}
        activeWorkerCount={controller.activeWorkerCount ?? 0}
        onSessionModeChanged={controller.setAgentModeLocal}
        onModelChanged={controller.setModelOverride}
        onOpenSwarm={() => controller.openRightTab('swarm')}
        onAfterTurn={controller.handleAfterTurn}
        onSendTurn={controller.handleSubmitTurn}
        onCancelChat={controller.handleCancelChat}
        onRefreshProviders={controller.refreshProviders}
        onRefreshUsage={controller.refreshUsage}
        onNewChat={() => {
          const targetProjectId = controller.activeProjectId || 'default'
          void controller.createSessionInProject(targetProjectId)
          return true
        }}
        onSteer={(text) => controller.handleSteerRun(text)}
        onStopRun={() => controller.handleStopRun(activeRun?.id)}
        pendingFiles={pendingFiles}
        onConsumedPendingFiles={onConsumedPendingFiles}
      />

      <ReferencesModal
        open={controller.refsOpen}
        sessionId={controller.activeSessionId}
        sessions={controller.sessions}
        onClose={() => controller.setRefsOpen(false)}
      />
    </>
  )
}

export function WorkbenchRightPaneSlot({ controller }: WorkbenchStageProps): JSX.Element {
  const activeProject =
    controller.projects.find((p) => p.id === controller.activeProjectId) ?? null
  const workspacePath =
    controller.activeSession?.worktree_path ||
    controller.activeSession?.workspace_path ||
    activeProject?.root_path

  return (
    <RightTabPane
      open={controller.rightDockOpen}
      openTabs={controller.rightTabs}
      activeTab={controller.activeRightTab}
      maximized={controller.rightMaximized}
      widthPx={controller.rightWidthPx}
      onWidthChange={controller.setRightWidthPx}
      onSelectTab={controller.setActiveRightTab}
      onOpenTab={controller.openRightTab}
      onCloseTab={controller.closeRightTab}
      onToggleMaximize={controller.toggleRightMaximized}
      onCollapse={() => controller.setRightDockOpen(false)}
      projectId={controller.activeProjectId}
      projectRootPath={activeProject?.root_path}
      workspacePath={workspacePath}
      sessionId={controller.activeSessionId}
      runs={controller.runs}
      board={controller.board}
      members={controller.members}
      usage={controller.usage}
      requestedFileTarget={controller.requestedFile}
      requestedPreviewUrl={controller.requestedPreviewUrl}
      terminalEntries={controller.terminalEntries}
      onOpenFileFromDiff={controller.handleOpenFile}
      onSteerRole={controller.handleSteerRun}
      onRefreshSnapshot={controller.refreshSnapshot}
    />
  )
}

export interface StandaloneWorkbenchViewProps {
  controller: UseWorkbenchControllerResult
  onOpenMountProject?: () => void
}

export function WorkbenchView({
  controller,
  onOpenMountProject,
}: StandaloneWorkbenchViewProps): JSX.Element {
  return (
    <div className="kv-app__body">
      <aside className={`kv-sidebar${controller.sidebarCollapsed ? ' is-collapsed' : ''}`}>
        <WorkspaceSidebar
          projects={controller.projects}
          activeProjectId={controller.activeProjectId}
          sessions={controller.sessions}
          activeSessionId={controller.activeSessionId}
          gitStatusByProject={controller.gitStatusByProject}
          showArchived={controller.showArchived}
          onToggleShowArchived={controller.setShowArchived}
          onSelectProject={(pid) => void controller.selectProject(pid)}
          onSelectSession={(pid, sid) => void controller.selectSession(pid, sid)}
          onCreateSession={(pid) => void controller.createSessionInProject(pid)}
          onOpenMountProject={onOpenMountProject ?? (() => {})}
          onRefreshProjects={controller.refreshProjects}
          onRefreshSessions={controller.refreshSessions}
          onRefreshSnapshot={controller.refreshSnapshot}
        />
      </aside>
      <main className="kv-stage">
        <WorkbenchStageSlot controller={controller} />
      </main>
      <WorkbenchRightPaneSlot controller={controller} />
    </div>
  )
}
