import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { KvIcon, ProviderLogo, RoleAvatar } from '@/ui/assets'
import {
  Badge,
  Button,
  Checkbox,
  ContextMenu,
  Modal,
  RadioGroup,
  ResizableSplit,
  SearchInput,
  SecretInput,
  SegmentedControl,
  Select,
  Switch,
} from '@/ui/primitives'

describe('v5 zero-native primitives & assets', () => {
  it('renders Select, Checkbox, RadioGroup, Switch, and SegmentedControl with zero native form controls', () => {
    const html = renderToStaticMarkup(
      <div>
        <Select
          value="gpt-4o"
          onChange={() => undefined}
          searchable
          groups={[
            {
              label: 'OpenAI',
              options: [{ value: 'gpt-4o', label: 'gpt-4o', vendor: 'openai', status: 'ok' }],
            },
          ]}
        />
        <Checkbox checked indeterminate={false} label="Check option" onChange={() => undefined} />
        <RadioGroup
          value="a"
          onChange={() => undefined}
          options={[
            { value: 'a', label: 'Alpha' },
            { value: 'b', label: 'Beta' },
          ]}
        />
        <Switch checked label="Reduced motion" onChange={() => undefined} />
        <SegmentedControl
          value="chat"
          onChange={() => undefined}
          options={[
            { value: 'chat', label: 'Chat' },
            { value: 'collab', label: 'Swarm', icon: 'swarm' },
          ]}
        />
        <SearchInput value="query" onValueChange={() => undefined} />
        <SecretInput value="sk-test" onChange={() => undefined} />
        <Button variant="primary">Run</Button>
        <Badge tone="accent">v5</Badge>
        <Modal open onClose={() => undefined} title="Dialog">
          <p>Body</p>
        </Modal>
        <ContextMenu
          open
          x={10}
          y={20}
          onClose={() => undefined}
          items={[{ id: '1', label: 'Action', onSelect: () => undefined }]}
        />
        <ResizableSplit widthPx={480} onWidthChange={() => undefined} />
      </div>
    )

    expect(html).not.toMatch(/<select[\s>]/i)
    expect(html).not.toMatch(/type=["']checkbox["']/i)
    expect(html).not.toMatch(/type=["']radio["']/i)
    expect(html).toContain('role="combobox"')
    expect(html).toContain('role="checkbox"')
    expect(html).toContain('role="radiogroup"')
    expect(html).toContain('role="radio"')
    expect(html).toContain('role="switch"')
    expect(html).toContain('role="tablist"')
    expect(html).toContain('role="dialog"')
    expect(html).toContain('role="menu"')
    expect(html).toContain('role="separator"')
  })

  it('renders all 7 role portraits, icons, and LM Studio provider logo', () => {
    const roles = ['architect', 'researcher', 'frontend', 'backend', 'security', 'docs', 'verifier']
    for (const role of roles) {
      const avatarHtml = renderToStaticMarkup(<RoleAvatar role={role} status="working" />)
      expect(avatarHtml).toContain('class="kv-avatar"')
      expect(avatarHtml).toContain('data-status="working"')
    }
    const lmHtml = renderToStaticMarkup(<ProviderLogo id="lmstudio" name="LM Studio" />)
    expect(lmHtml).toContain('kv-vendor-plate')
    expect(lmHtml).toContain('<img')
    const iconHtml = renderToStaticMarkup(<KvIcon name="swarm" />)
    expect(iconHtml).toContain('<svg')
  })
})
