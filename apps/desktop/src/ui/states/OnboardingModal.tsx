import { useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import { applyTeamPreset, fetchTeamPresets, type TeamPresetRecord } from '@/api/settings'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Modal, Select, type SelectGroup, useToast } from '@/ui/primitives'

export const FIRST_RUN_DONE_KEY = 'koven.desktop.firstRun.done'

export type FirstRunStorage = Pick<Storage, 'getItem' | 'setItem'>

function browserStorage(): FirstRunStorage | null {
  if (typeof window === 'undefined') {
    return null
  }
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export function readFirstRunDone(target: FirstRunStorage | null = browserStorage()): boolean {
  if (!target) {
    return false
  }
  try {
    return target.getItem(FIRST_RUN_DONE_KEY) === 'done'
  } catch {
    return false
  }
}

export function writeFirstRunDone(target: FirstRunStorage | null = browserStorage()): void {
  if (!target) {
    return
  }
  try {
    target.setItem(FIRST_RUN_DONE_KEY, 'done')
  } catch {
    // Storage quota errors never block onboarding dismissal
  }
}

export interface OnboardingModalProps {
  open: boolean
  providerCount: number
  onOpenCompute: () => void
  onClose: () => void
}

export function OnboardingModal({
  open,
  providerCount,
  onOpenCompute,
  onClose,
}: OnboardingModalProps): JSX.Element | null {
  const t = useT()
  const { toast } = useToast()

  const [presets, setPresets] = useState<TeamPresetRecord[]>([])
  const [selectedPreset, setSelectedPreset] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!open) {
      return
    }
    void fetchTeamPresets()
      .then((list) => {
        setPresets(list)
        if (list.length > 0 && !selectedPreset) {
          setSelectedPreset(list[0].id)
        }
      })
      .catch(() => {})
  }, [open, selectedPreset])

  const presetGroups = useMemo<SelectGroup[]>(() => {
    if (presets.length === 0) {
      return []
    }
    return [
      {
        label: t('v5.cfg.teamPresets'),
        options: presets.map((p) => ({
          value: p.id,
          label: p.name,
          meta: p.description,
        })),
      },
    ]
  }, [presets, t])

  const handleFinish = async (): Promise<void> => {
    if (selectedPreset) {
      setBusy(true)
      try {
        await applyTeamPreset(selectedPreset)
      } catch (err) {
        toast({
          tone: 'warn',
          title: t('v5.cfg.teamPresets'),
          description: err instanceof Error ? err.message : String(err),
        })
      } finally {
        setBusy(false)
      }
    }
    writeFirstRunDone()
    onClose()
  }

  return (
    <Modal
      open={open}
      onClose={() => {
        writeFirstRunDone()
        onClose()
      }}
      title={t('v5.state.onboardingTitle')}
      icon="workbench"
      closeLabel={t('v5.common.close')}
      footer={
        <>
          <Button
            variant="ghost"
            onClick={() => {
              writeFirstRunDone()
              onClose()
            }}
          >
            {t('v5.state.onboardingSkip')}
          </Button>
          <Button variant="primary" disabled={busy} onClick={() => void handleFinish()}>
            {t('v5.state.onboardingDone')}
          </Button>
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div className="kv-section-block">
          <div className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label">{t('v5.state.onboardingStep1')}</div>
            </div>
            <div className="kv-config-row__ctrl">
              <Badge tone={providerCount > 0 ? 'ok' : 'warn'}>{providerCount}</Badge>
              <Button
                size="xs"
                variant="secondary"
                onClick={() => {
                  writeFirstRunDone()
                  onClose()
                  onOpenCompute()
                }}
              >
                <KvIcon name="cpu" size={12} />
                <span>{t('v5.cfg.tabCompute')}</span>
              </Button>
            </div>
          </div>

          <div className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label">{t('v5.state.onboardingStep2')}</div>
            </div>
            <div className="kv-config-row__ctrl" style={{ width: 220 }}>
              <Select
                size="sm"
                groups={presetGroups}
                value={selectedPreset}
                onChange={setSelectedPreset}
                disabled={presetGroups.length === 0}
              />
            </div>
          </div>
        </div>
      </div>
    </Modal>
  )
}
