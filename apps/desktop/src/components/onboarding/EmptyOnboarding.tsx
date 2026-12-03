/**
 * 首次启动空态引导（OD-06）：
 * `projects.length === 0 || providers.length === 0` 时替代三栏工作台显示。
 *
 * 2 步真实引导：
 * 1. 「添加本地项目文件夹」→ 调 `window.ds.pickDirectory()` + `POST /projects`；
 * 2. 「配置或导入首个模型 Provider」→ 进入配置中心（P4-06 完整页，当前为入口占位）。
 *
 * 不做假按钮：未配置前步骤 2 明确显示「先完成步骤 1」，按钮仍可点开配置中心。
 */

import type { JSX } from 'react'
import { useT } from '@/i18n'
import brandMark from '@/assets/brand/koven-mark.png'

export interface EmptyOnboardingProps {
  projectCount: number
  providerCount: number
  addingProject: boolean
  onAddProject: () => void
  onOpenSettings: () => void
}

export default function EmptyOnboarding({
  projectCount,
  providerCount,
  addingProject,
  onAddProject,
  onOpenSettings,
}: EmptyOnboardingProps): JSX.Element {
  const t = useT()
  const hasProject = projectCount > 0
  const hasProvider = providerCount > 0

  return (
    <main className="ds-onboarding" aria-label={t('onboarding.eyebrow')} data-testid="empty-onboarding">
      <div className="ds-onb-atmosphere" aria-hidden="true">
        <div className="ds-onb-grid" />
        <div className="ds-onb-glow-a" />
        <div className="ds-onb-glow-b" />
      </div>

      <section className="ds-onb">
        <p className="ds-onb-eyebrow">
          <i aria-hidden="true" />
          {t('onboarding.eyebrow')}
        </p>

        <div className="ds-onb-card">
          <div className="ds-onb-head">
            <span className="ds-onb-mark">
              <img className="ds-onb-logo" src={brandMark} alt="" aria-hidden="true" />
            </span>
            <div>
              <h1>{t('onboarding.brand')}</h1>
              <p className="ds-onb-tagline">{t('onboarding.tagline')}</p>
            </div>
          </div>

          <div className="ds-onb-rule" aria-hidden="true" />

          <ol className="ds-onb-steps">
            <li className={`ds-onb-step${hasProject ? ' is-done' : ' is-ready'}`}>
              <span className="ds-onb-num" aria-hidden="true">
                1
              </span>
              <div className="ds-onb-step-main">
                <div className="ds-onb-step-head">
                  <h2>{t('onboarding.step1')}</h2>
                  <span className={`ds-onb-state ${hasProject ? 'ready' : 'locked'}`}>
                    {hasProject ? t('onboarding.added', { count: projectCount }) : t('onboarding.pending')}
                  </span>
                </div>
                <p className="ds-onb-desc">{t('onboarding.step1Desc')}</p>
                <div className="ds-onb-actions">
                  <button
                    type="button"
                    className="ds-onb-pick"
                    onClick={onAddProject}
                    disabled={addingProject}
                    data-testid="onboarding-add-project"
                  >
                    {addingProject ? t('sidebar.adding') : t('empty.addFolder')}
                    <span aria-hidden="true">→</span>
                  </button>
                </div>
              </div>
            </li>

            <li
              className={`ds-onb-step${hasProvider ? ' is-done' : hasProject ? '' : ' is-locked'}`}
              aria-disabled={!hasProject}
            >
              <span className="ds-onb-num" aria-hidden="true">
                2
              </span>
              <div className="ds-onb-step-main">
                <div className="ds-onb-step-head">
                  <h2>{t('onboarding.step2')}</h2>
                  <span className={`ds-onb-state ${hasProvider ? 'ready' : 'locked'}`}>
                    {hasProvider
                      ? t('onboarding.connected', { count: providerCount })
                      : hasProject
                        ? t('onboarding.pending')
                        : t('onboarding.firstAdd')}
                  </span>
                </div>
                <p className="ds-onb-desc">{t('onboarding.step2Desc')}</p>
                <div className="ds-onb-actions">
                  <button
                    type="button"
                    className="ds-onb-quiet"
                    onClick={onOpenSettings}
                    data-testid="onboarding-open-settings"
                  >
                    {t('onboarding.connectModel')}
                  </button>
                </div>
              </div>
            </li>
          </ol>
        </div>

        <div className="ds-onb-tip">
          <i aria-hidden="true">i</i>
          <span>{t('onboarding.tip')}</span>
        </div>
      </section>

      <p className="ds-onb-privacy">
        <span aria-hidden="true" />
        {t('onboarding.privacy')}
      </p>
    </main>
  )
}
