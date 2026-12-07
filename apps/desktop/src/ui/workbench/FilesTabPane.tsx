import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { fetchProjectFile, fetchProjectTree } from '@/api/sidebar'
import { openInExplorer } from '@/lib/platform'
import { useT } from '@/i18n'
import type { ProjectFileContent, ProjectFileTreeNode } from '@/types/swarm'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, SearchInput, useToast } from '@/ui/primitives'
import type { OpenFileTarget } from './types'

export interface FilesTabPaneProps {
  projectId: string | null
  projectRootPath?: string
  requestedTarget?: OpenFileTarget | null
}

function filterNodes(nodes: readonly ProjectFileTreeNode[], needle: string): ProjectFileTreeNode[] {
  if (!needle) {
    return [...nodes]
  }
  const out: ProjectFileTreeNode[] = []
  for (const node of nodes) {
    if (node.kind === 'dir') {
      const children = filterNodes(node.children ?? [], needle)
      if (children.length > 0 || node.name.toLowerCase().includes(needle)) {
        out.push({ ...node, children })
      }
    } else if (
      node.name.toLowerCase().includes(needle) ||
      node.path.toLowerCase().includes(needle)
    ) {
      out.push(node)
    }
  }
  return out
}

export function FilesTabPane({
  projectId,
  projectRootPath,
  requestedTarget,
}: FilesTabPaneProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [nodes, setNodes] = useState<ProjectFileTreeNode[]>([])
  const [treeLoading, setTreeLoading] = useState(false)
  const [treeTruncated, setTreeTruncated] = useState(false)
  const [filterText, setFilterText] = useState('')
  const [collapsedDirs, setCollapsedDirs] = useState<Record<string, boolean>>({})
  const [selectedPath, setSelectedPath] = useState<string | null>(null)
  const [fileContent, setFileContent] = useState<ProjectFileContent | null>(null)
  const [fileLoading, setFileLoading] = useState(false)
  const [fileError, setFileError] = useState<string | null>(null)

  const loadTree = useCallback(async () => {
    if (!projectId) {
      setNodes([])
      setTreeTruncated(false)
      return
    }
    setTreeLoading(true)
    try {
      const resp = await fetchProjectTree(projectId)
      setNodes(resp.nodes)
      setTreeTruncated(resp.truncated)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.files.tabName'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setTreeLoading(false)
    }
  }, [projectId, toast, t])

  const loadFile = useCallback(
    async (relPath: string) => {
      if (!projectId) {
        return
      }
      setSelectedPath(relPath)
      setFileLoading(true)
      setFileError(null)
      try {
        const content = await fetchProjectFile(projectId, relPath)
        setFileContent(content)
      } catch (err) {
        setFileContent(null)
        setFileError(err instanceof Error ? err.message : String(err))
      } finally {
        setFileLoading(false)
      }
    },
    [projectId]
  )

  useEffect(() => {
    setSelectedPath(null)
    setFileContent(null)
    setFileError(null)
    void loadTree()
  }, [loadTree])

  useEffect(() => {
    if (requestedTarget?.path && projectId) {
      void loadFile(requestedTarget.path)
    }
  }, [requestedTarget, projectId, loadFile])

  const filteredTree = useMemo(
    () => filterNodes(nodes, filterText.trim().toLowerCase()),
    [nodes, filterText]
  )

  const toggleDir = (dirPath: string): void => {
    setCollapsedDirs((prev) => ({ ...prev, [dirPath]: !prev[dirPath] }))
  }

  const renderTree = (items: readonly ProjectFileTreeNode[], depth: number): ReactNode => {
    return items.map((node) => {
      if (node.kind === 'dir') {
        const collapsed = filterText.trim().length === 0 && Boolean(collapsedDirs[node.path])
        return (
          <div key={node.path}>
            <button
              type="button"
              className="ws-file-row ws-file-row--dir"
              style={{ paddingLeft: 6 + depth * 12 }}
              onClick={() => toggleDir(node.path)}
            >
              <KvIcon name={collapsed ? 'folder-open' : 'chevron-down'} size={12} />
              <span className="ws-file-row__name">{node.name}</span>
            </button>
            {!collapsed && node.children ? renderTree(node.children, depth + 1) : null}
          </div>
        )
      }
      const isSelected = selectedPath === node.path
      return (
        <button
          key={node.path}
          type="button"
          className={`ws-file-row${isSelected ? ' is-active' : ''}`}
          style={{ paddingLeft: 18 + depth * 12 }}
          onClick={() => void loadFile(node.path)}
        >
          <KvIcon name="file-code" size={12} />
          <span className="ws-file-row__name">{node.name}</span>
        </button>
      )
    })
  }

  const handleCopyPath = async (): Promise<void> => {
    if (!selectedPath) {
      return
    }
    try {
      await navigator.clipboard.writeText(selectedPath)
    } catch {
      // Clipboard write unavailable in restricted origins
    }
  }

  if (!projectId) {
    return (
      <div className="ws-empty-state">
        <KvIcon name="folder-code" size={20} />
        <span>{t('v5.files.noProject')}</span>
      </div>
    )
  }

  const lines = fileContent && !fileContent.binary ? fileContent.content.split(/\r?\n/) : []

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div className="ws-pane-toolbar">
        <div className="ws-pane-toolbar__left" style={{ flex: 1, maxWidth: 260 }}>
          <SearchInput
            value={filterText}
            onValueChange={setFilterText}
            clearLabel={t('v5.common.clear')}
            placeholder={t('v5.files.filterTree')}
          />
        </div>
        <div className="ws-pane-toolbar__right">
          {treeTruncated ? <Badge tone="warn">...</Badge> : null}
          {selectedPath ? (
            <>
              <Button size="xs" variant="ghost" onClick={() => void handleCopyPath()}>
                <KvIcon name="copy" size={12} />
                <span>{t('v5.files.copyPath')}</span>
              </Button>
              {projectRootPath ? (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => void openInExplorer(`${projectRootPath}/${selectedPath}`)}
                >
                  <KvIcon name="folder-open" size={12} />
                  <span>{t('v5.files.openExplorer')}</span>
                </Button>
              ) : null}
            </>
          ) : null}
          <Button size="xs" variant="ghost" onClick={() => void loadTree()}>
            <KvIcon name="refresh" size={12} />
            <span>{t('v5.files.refresh')}</span>
          </Button>
        </div>
      </div>

      <div className="ws-files-layout">
        <div className="ws-file-tree">
          {treeLoading ? (
            <div className="kv-muted" style={{ padding: 8 }}>
              {t('common.loading')}
            </div>
          ) : filteredTree.length === 0 ? (
            <div className="ws-tree-empty">{t('v5.files.emptyTree')}</div>
          ) : (
            renderTree(filteredTree, 0)
          )}
        </div>

        <div className="ws-code-viewer">
          {!selectedPath ? (
            <div className="ws-empty-state">
              <KvIcon name="file-doc" size={18} />
              <span>{t('v5.files.selectPrompt')}</span>
            </div>
          ) : fileLoading ? (
            <div className="ws-empty-state">{t('common.loading')}</div>
          ) : fileError ? (
            <div className="ws-empty-state" style={{ color: 'var(--status-danger)' }}>
              <KvIcon name="alert" size={18} />
              <span>{fileError}</span>
            </div>
          ) : fileContent?.binary ? (
            <div className="ws-empty-state">
              <KvIcon name="file-doc" size={18} />
              <span>{t('v5.files.binaryNotice')}</span>
            </div>
          ) : (
            <>
              {fileContent?.truncated ? (
                <div style={{ padding: '4px 12px 8px' }}>
                  <Badge tone="warn">{t('v5.files.truncatedNotice')}</Badge>
                </div>
              ) : null}
              {lines.map((lineText, idx) => {
                const ln = idx + 1
                const isTarget = requestedTarget?.path === selectedPath && requestedTarget?.line === ln
                return (
                  <div
                    key={ln}
                    className="ws-code-line"
                    style={isTarget ? { background: 'var(--accent-subtle)' } : undefined}
                  >
                    <span className="ws-code-line__ln">{ln}</span>
                    <span className="ws-code-line__txt">{lineText || ' '}</span>
                  </div>
                )
              })}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
