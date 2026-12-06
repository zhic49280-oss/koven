/**
 * Menu content for the three targets the desktop shell owns (§20):
 * session rows, messages, and files. Content follows the design's four-target
 * table; "成员" stays in the settings/team surface for now, so it is not here.
 *
 * `wired: true` only for actions this shell can really complete today
 * (copying to the clipboard). Everything else says so instead of pretending.
 */

import type { MenuDefinition } from './menuModel'

export type ContextTarget = 'session' | 'message' | 'file'

const SESSION_HEAD = 'desktop.ctx.session.head'
const MESSAGE_HEAD = 'desktop.ctx.message.head'
const FILE_HEAD = 'desktop.ctx.file.head'

export function buildContextMenu(target: ContextTarget, name: string): MenuDefinition {
  if (target === 'message') {
    return {
      header: { key: MESSAGE_HEAD, vars: { name } },
      items: [
        { kind: 'item', id: 'message.copy', labelKey: 'desktop.ctx.message.copy', icon: 'copy', wired: true },
        { kind: 'item', id: 'message.quote', labelKey: 'desktop.ctx.message.quote', icon: 'edit', wired: false },
        { kind: 'item', id: 'message.rerun', labelKey: 'desktop.ctx.message.rerun', icon: 'branch', wired: false },
        { kind: 'item', id: 'message.diff', labelKey: 'desktop.ctx.message.diff', icon: 'diff', wired: false },
        { kind: 'separator' },
        {
          kind: 'item',
          id: 'message.delete',
          labelKey: 'desktop.ctx.message.delete',
          icon: 'trash',
          danger: true,
          wired: false
        }
      ]
    }
  }

  if (target === 'file') {
    return {
      header: { key: FILE_HEAD, vars: { name } },
      items: [
        { kind: 'item', id: 'file.open', labelKey: 'desktop.ctx.file.open', icon: 'open', wired: false },
        { kind: 'item', id: 'file.reveal', labelKey: 'desktop.ctx.file.reveal', icon: 'open', wired: false },
        { kind: 'item', id: 'file.copyPath', labelKey: 'desktop.ctx.file.copyPath', icon: 'copy', wired: true },
        { kind: 'item', id: 'file.diff', labelKey: 'desktop.ctx.file.diff', icon: 'diff', wired: false },
        { kind: 'separator' },
        {
          kind: 'item',
          id: 'file.discard',
          labelKey: 'desktop.ctx.file.discard',
          icon: 'trash',
          danger: true,
          wired: false
        }
      ]
    }
  }

  return {
    header: { key: SESSION_HEAD, vars: { name } },
    items: [
      { kind: 'item', id: 'session.open', labelKey: 'desktop.ctx.session.open', icon: 'open', shortcut: '⏎', wired: false },
      { kind: 'item', id: 'session.rename', labelKey: 'desktop.ctx.session.rename', icon: 'edit', shortcut: 'F2', wired: false },
      {
        kind: 'item',
        id: 'session.copyId',
        labelKey: 'desktop.ctx.session.copyId',
        icon: 'copy',
        shortcut: 'Ctrl+Shift+C',
        wired: true
      },
      { kind: 'item', id: 'session.fork', labelKey: 'desktop.ctx.session.fork', icon: 'branch', wired: false },
      { kind: 'separator' },
      { kind: 'item', id: 'session.archive', labelKey: 'desktop.ctx.session.archive', icon: 'archive', wired: false },
      {
        kind: 'item',
        id: 'session.delete',
        labelKey: 'desktop.ctx.session.delete',
        icon: 'trash',
        danger: true,
        wired: false
      }
    ]
  }
}
