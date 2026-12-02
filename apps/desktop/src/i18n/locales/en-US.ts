/**
 * 文案单一事实源（英文）。
 *
 * `Record<MessageKey, string>` 是**编译期契约**：`zh-CN.ts` 新增 key 而这里没补，
 * `tsc` 会直接报缺属性，不会等到界面上出现中文。
 */
import type { MessageKey } from '../types'

export const enUS: Record<MessageKey, string> = {
  // Common
  'common.cancel': 'Cancel',
  'common.close': 'Close',
  'common.retry': 'Retry',
  'common.save': 'Save',
  'common.delete': 'Delete',
  'common.loading': 'Loading…',

  // Title bar
  'titlebar.connected': 'Connected',
  'titlebar.connecting': 'Connecting',
  'titlebar.offline': 'Offline',
  'titlebar.folder': 'Folder',
  'titlebar.folderHint': 'This folder is not tracked by Git',
  'titlebar.branchHint': 'Current branch: {branch}',
  'titlebar.usage': 'Context used in this chat',
  'titlebar.switchLanguage': 'Switch language',

  // Navigation
  'nav.projects': 'Projects',
  'nav.chats': 'Chats',
  'nav.team': 'Team',

  // Empty states
  'empty.noProjects': 'No projects yet',
  'empty.addFolder': 'Add folder',
  'empty.noChats': 'No chats yet',
  'empty.newChat': 'New chat',
  'empty.noMessages': 'Start with a goal',
  'empty.noMessagesHint': 'Tell the team your goal and they will split the work.',
  'empty.noActivity': 'No activity yet',
  'empty.noTasks': 'No tasks yet',
  'empty.noMembers': 'No members yet',

  // Roles
  'roles.architect': 'Architect',
  'roles.researcher': 'Researcher',
  'roles.frontend': 'Frontend',
  'roles.backend': 'Backend',
  'roles.security': 'Security',
  'roles.docs': 'Docs',
  'roles.verifier': 'Reviewer',
  'roles.all': 'All',

  // Activity (sprite tooltip / screen reader)
  'activity.reading': 'Reading',
  'activity.writing': 'Editing',
  'activity.running_cmd': 'Running command',
  'activity.searching': 'Searching',
  'activity.thinking': 'Thinking',
  'activity.blocked': 'Blocked',
  'activity.idle': 'Idle',
  'activity.done': 'Done',
  'roles.unknown': 'Unknown role',

  // Run status
  'status.idle': 'Idle',
  'status.working': 'Working',
  'status.blocked': 'Blocked',
  'status.done': 'Done',

  // Task status
  'task.todo': 'To do',
  'task.doing': 'In progress',
  'task.review': 'In review',
  'task.done': 'Done',
  'task.blocked': 'Blocked',

  // Team panel
  'team.overview': 'Overview',
  'team.board': 'Tasks',
  'team.members': 'Members',
  'team.liveActivity': 'Live activity',
  'team.cost': 'Cost',
  'team.currentWave': 'Current round',

  // Context health
  'context.fresh': 'Files unchanged',
  'context.changed': '{count} files changed, reread needed',
  'context.missing': '{count} files removed',
  'context.reread': 'Reread',
  'context.memory': 'Memory',

  // Composer
  'composer.placeholder': 'Describe your goal, or paste a screenshot…',
  'composer.send': 'Send',
  'composer.attach': 'Attach image',
}
