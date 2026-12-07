import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import {
  clearMemory,
  createUserSkill,
  deleteUserSkill,
  fetchCapabilities,
  fetchCatalog,
  fetchMemory,
  installCatalogEntry,
  installPlugin,
  openSkillsFolder,
  setMcpServerEnabled,
  setPluginEnabled,
  setSkillEnabled,
  uninstallMcpServer,
  uninstallPlugin,
  type CapabilitiesRecord,
  type McpCatalogPayload,
  type MemoryState,
} from '@/api/settings'
import {
  evolutionStore,
  selectBusy,
  selectHistory,
  selectPending,
  useEvolution,
} from '@/stores/evolutionStore'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Input, Switch, Textarea, useToast } from '@/ui/primitives'

export function ExtensionsMemoryPage(): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [capabilities, setCapabilities] = useState<CapabilitiesRecord | null>(null)
  const [catalog, setCatalog] = useState<McpCatalogPayload | null>(null)
  const [memory, setMemory] = useState<MemoryState | null>(null)
  const [skillName, setSkillName] = useState('')
  const [skillContent, setSkillContent] = useState('')
  const [pluginPath, setPluginPath] = useState('')

  const pendingProposals = useEvolution(selectPending)
  const historyProposals = useEvolution(selectHistory)
  const evoBusy = useEvolution(selectBusy)

  const loadAll = useCallback(async () => {
    try {
      const [caps, cat, mem] = await Promise.all([
        fetchCapabilities(),
        fetchCatalog(),
        fetchMemory(),
      ])
      setCapabilities(caps)
      setCatalog(cat)
      setMemory(mem)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.tabExtensions'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }, [toast, t])

  useEffect(() => {
    void loadAll()
    evolutionStore.start()
    return () => evolutionStore.stop()
  }, [loadAll])

  return (
    <div className="cfg-container">
      <div className="cfg-intro">
        <div>
          <h1 className="cfg-intro__h1">{t('v5.cfg.tabExtensions')}</h1>
          <p className="cfg-intro__desc">{t('v5.cfg.extDesc')}</p>
        </div>
      </div>

      {/* MCP Servers */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="mcp" size={14} />
            <span>{t('v5.cfg.mcpServers')}</span>
          </div>
        </div>
        {(capabilities?.mcp ?? []).map((srv) => (
          <div key={srv.id} className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <span>{srv.name}</span>
                <Badge tone={srv.risk_level === 'high' ? 'warn' : 'neutral'}>{srv.risk_level}</Badge>
              </div>
              <div className="kv-config-row__desc">{srv.description}</div>
            </div>
            <div className="kv-config-row__ctrl">
              <Switch
                checked={srv.enabled}
                onChange={async (next) => {
                  await setMcpServerEnabled(srv, next)
                  await loadAll()
                }}
              />
              {srv.custom || srv.installed ? (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={async () => {
                    await uninstallMcpServer(srv.id)
                    await loadAll()
                  }}
                >
                  {t('v5.cfg.uninstall')}
                </Button>
              ) : null}
            </div>
          </div>
        ))}
        {(catalog?.catalog ?? [])
          .filter((entry) => !entry.installed)
          .map((entry) => (
            <div key={entry.id} className="kv-config-row">
              <div className="kv-config-row__info">
                <div className="kv-config-row__label">{entry.name}</div>
                <div className="kv-config-row__desc">{entry.description}</div>
              </div>
              <Button
                size="xs"
                variant="secondary"
                disabled={!entry.runtime_available}
                onClick={async () => {
                  await installCatalogEntry(entry.id, true)
                  await loadAll()
                }}
              >
                {t('v5.cfg.install')}
              </Button>
            </div>
          ))}
      </div>

      {/* Skills */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="skill" size={14} />
            <span>{t('v5.cfg.skillsTitle')}</span>
          </div>
          <Button size="xs" variant="ghost" onClick={() => void openSkillsFolder()}>
            <KvIcon name="folder-open" size={12} />
          </Button>
        </div>
        {(capabilities?.skills ?? []).map((sk) => (
          <div key={sk.id} className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label">{sk.name}</div>
              <div className="kv-config-row__desc">{sk.error?.message || sk.description}</div>
            </div>
            <div className="kv-config-row__ctrl">
              <Switch
                checked={sk.enabled}
                onChange={async (next) => {
                  await setSkillEnabled(sk.id, next)
                  await loadAll()
                }}
              />
              {sk.source === 'user' ? (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={async () => {
                    await deleteUserSkill(sk.id)
                    await loadAll()
                  }}
                >
                  {t('common.delete')}
                </Button>
              ) : null}
            </div>
          </div>
        ))}
        <div style={{ padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: 8 }}>
          <Input
            size="sm"
            value={skillName}
            onChange={(e) => setSkillName(e.target.value)}
            placeholder={t('v5.cfg.skillName')}
          />
          <Textarea
            value={skillContent}
            onChange={(e) => setSkillContent(e.target.value)}
            placeholder={t('v5.cfg.skillContent')}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button
              size="sm"
              variant="primary"
              disabled={!skillName.trim() || !skillContent.trim()}
              onClick={async () => {
                await createUserSkill(skillName.trim(), skillContent)
                setSkillName('')
                setSkillContent('')
                await loadAll()
              }}
            >
              {t('v5.cfg.createSkill')}
            </Button>
          </div>
        </div>
      </div>

      {/* Plugins */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="extensions" size={14} />
            <span>{t('v5.cfg.pluginsTitle')}</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Input
              size="sm"
              value={pluginPath}
              onChange={(e) => setPluginPath(e.target.value)}
              placeholder={t('v5.cfg.pluginPath')}
              style={{ width: 220 }}
            />
            <Button
              size="xs"
              variant="secondary"
              disabled={!pluginPath.trim()}
              onClick={async () => {
                await installPlugin(pluginPath.trim())
                setPluginPath('')
                await loadAll()
              }}
            >
              {t('v5.cfg.install')}
            </Button>
          </div>
        </div>
        {(capabilities?.plugins ?? []).map((pl) => (
          <div key={pl.id} className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label">
                {pl.name} <span className="kv-mono">{pl.version}</span>
              </div>
              <div className="kv-config-row__desc">{pl.error?.message || pl.description}</div>
            </div>
            <div className="kv-config-row__ctrl">
              <Switch
                checked={pl.enabled}
                onChange={async (next) => {
                  await setPluginEnabled(pl.id, next)
                  await loadAll()
                }}
              />
              <Button
                size="xs"
                variant="ghost"
                onClick={async () => {
                  await uninstallPlugin(pl.id)
                  await loadAll()
                }}
              >
                {t('v5.cfg.uninstall')}
              </Button>
            </div>
          </div>
        ))}
      </div>

      {/* Evolution Proposals */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="evolution" size={14} />
            <span>{t('v5.cfg.evolutionTitle')}</span>
            <Badge tone={pendingProposals.length > 0 ? 'accent' : 'neutral'}>
              {pendingProposals.length}
            </Badge>
          </div>
        </div>
        {pendingProposals.length === 0 ? (
          <div className="kv-config-row">
            <span className="kv-muted">{t('v5.cfg.evolutionEmpty')}</span>
          </div>
        ) : (
          pendingProposals.map((prop) => (
            <div key={prop.id} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
              <div className="kv-config-row">
                <div className="kv-config-row__info">
                  <div className="kv-config-row__label">{prop.title}</div>
                  <div className="kv-config-row__desc kv-mono">{prop.target_path}</div>
                </div>
                <div className="kv-config-row__ctrl">
                  <Button
                    size="xs"
                    variant="primary"
                    disabled={evoBusy !== null}
                    onClick={() => void evolutionStore.apply(prop.id)}
                  >
                    {t('v5.cfg.evolutionApply')}
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    disabled={evoBusy !== null}
                    onClick={() => void evolutionStore.dismiss(prop.id)}
                  >
                    {t('v5.cfg.evolutionDismiss')}
                  </Button>
                </div>
              </div>
              {prop.unified_diff ? (
                <div className="cfg-diff-box">
                  {prop.unified_diff.split(/\r?\n/).slice(0, 24).map((ln, idx) => (
                    <div
                      key={idx}
                      className={`cfg-diff-ln${ln.startsWith('+') ? ' cfg-diff-ln--add' : ln.startsWith('-') ? ' cfg-diff-ln--del' : ''}`}
                    >
                      {ln}
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ))
        )}
        {historyProposals
          .filter((h) => h.status === 'applied')
          .slice(0, 3)
          .map((h) => (
            <div key={h.id} className="kv-config-row">
              <div className="kv-config-row__info">
                <div className="kv-config-row__label">{h.title}</div>
                <div className="kv-config-row__desc kv-mono">{h.target_path}</div>
              </div>
              <Button
                size="xs"
                variant="secondary"
                disabled={evoBusy !== null}
                onClick={() => void evolutionStore.rollback(h.id)}
              >
                {t('v5.cfg.evolutionRollback')}
              </Button>
            </div>
          ))}
      </div>

      {/* Long-Term Memory */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="memory" size={14} />
            <span>{t('v5.cfg.memoryTitle')}</span>
          </div>
        </div>
        {(memory?.files ?? []).map((mf) => (
          <div key={mf.target} className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label kv-mono">{mf.path}</div>
              <div className="kv-config-row__desc kv-mono">
                {mf.chars} / {mf.limit}
              </div>
            </div>
            <Button
              size="xs"
              variant="danger"
              onClick={async () => {
                await clearMemory(mf.target)
                await loadAll()
              }}
            >
              {t('v5.cfg.clearMemory')}
            </Button>
          </div>
        ))}
      </div>
    </div>
  )
}
