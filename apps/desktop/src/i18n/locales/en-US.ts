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
  'nav.workspace': 'Workspace',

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
  'roles.you': 'You',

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

  // Sidebar
  'sidebar.adding': 'Choosing…',
  'sidebar.settings': 'Settings',
  'sidebar.settingsHint': 'Models · Roles · Skills',
  'sidebar.currentBranch': 'Current branch',
  'sidebar.dirty': 'You have unsaved changes',
  'sidebar.clean': 'No unsaved changes',
  'sidebar.noCommits': 'No commits yet',
  'sidebar.readingChats': 'Loading chats…',
  'sidebar.archived': 'Archived ({count})',
  'sidebar.copyChat': 'Copy',
  'sidebar.copyChatHint': 'Start a new chat from this point',
  'sidebar.copyChatAria': 'Copy chat “{title}”',
  'sidebar.sessionCount': '{count} chats',

  // Session status extras
  'status.planning': 'Planning',
  'status.paused': 'Paused',
  'status.archived': 'Archived',

  // Branch chips
  'branch.worktree': 'Branch · {branch}',
  'branch.readonly': 'Read-only · {branch}',
  'branch.direct': 'Current folder',
  'branch.none': '—',

  // New chat form
  'form.title': 'Title',
  'form.titlePlaceholder': 'e.g. Fix lost login state',
  'form.workMode': 'How it works',
  'form.isolated': 'Own branch (recommended: changes stay separate)',
  'form.readonly': 'Read-only (changes nothing)',
  'form.plainHint': 'This folder is not a Git repository, so only read-only chats are available.',
  'form.creating': 'Creating…',

  // Chat header / context
  'chat.untitled': 'New chat',
  'chat.branchHint': 'Branch used by this chat',
  'chat.version': 'Version {sha}',
  'chat.versionHint': 'Current code version',
  'chat.memoryHint': 'See what the team remembers',
  'chat.messages': '{count} messages',
  'chat.syncing': 'Syncing…',
  'context.none': 'No files read yet',
  'context.rereading': 'Rereading…',
  'context.banner': '{count} files you read have changed. Reread them?',
  'context.more': 'and {count} more',
  'context.reviewChanges': 'See changes',
  'context.changedState': 'Changed',
  'context.missingState': 'Not found',
  'context.changedReason': 'The file changed, so old conclusions may no longer hold',
  'context.missingReason': 'The file was moved or deleted',

  // Memory drawer
  'memory.title': 'What the team remembers',
  'memory.subtitle': '{title} · {count} items',
  'memory.empty': 'Nothing yet',
  'memory.pin': 'Pin',
  'memory.disable': 'Stop using',
  'memory.locked': 'Recorded automatically, cannot be edited',
  'memory.active': 'Active',
  'memory.disabled': 'Disabled',
  'memory.notSelected': 'No chat selected',
  'memory.pinnedFact': 'Confirmed facts',
  'memory.pinnedFactHint': 'Verified information',
  'memory.decision': 'Decisions',
  'memory.decisionHint': 'Choices we no longer revisit',
  'memory.question': 'Open questions',
  'memory.questionHint': 'Still needs your answer or check',
  'memory.evidence': 'Run log',
  'memory.evidenceHint': 'Recorded automatically, cannot be edited',

  // Transcript
  'chat.newChatFromTurn': 'Start a new chat here',
  'chat.newChatFromStage': 'Start a new chat from this stage',
  'chat.stage': 'Stage {n}',
  'chat.tasksDone': '{done}/{total} tasks done',
  'chat.stageSummary': 'Stage summary',
  'chat.image': 'Image',
  'chat.file': 'File',
  'tools.read_file': 'Read file',
  'tools.list_dir': 'List folder',
  'tools.git_inspect': 'Inspect version',
  'tools.write_file': 'Write file',
  'tools.edit_file': 'Edit file',
  'tools.delete_file': 'Delete file',
  'tools.run_command': 'Run command',
  'tools.search_code': 'Search code',
  'tools.web_search': 'Web search',
  'tools.web_fetch': 'Open page',
  'tools.other': 'Run tool',
  'tool.done': 'Done',
  'tool.running': 'Running',
  'tool.blocked': 'Blocked',
  'tool.error': 'Failed',
  'tool.sum.count': '{count} calls',
  'tool.sum.read': 'read {n}',
  'tool.sum.write': 'write {n}',
  'tool.sum.run': 'run {n}',
  'tool.sum.search': 'search {n}',
  'tool.sum.other': 'other {n}',
  'tool.sum.aria': '{count} tool calls, expand details',
  'task.recorded': 'Recorded',

  // Composer extras
  'composer.placeholderNoChat': 'Select or start a chat first…',
  'composer.modeLabel': 'Mode',
  'composer.mode.collab': 'Collaborate',
  'composer.mode.audit': 'Read-only',
  'composer.mode.goal': 'Auto',
  'composer.hint': 'Enter to send · Shift+Enter for a new line · Ctrl+V to paste an image',
  'composer.uploading': 'Uploading {count} images…',
  'composer.imageOnly': 'Images only (PNG / JPEG / WebP / GIF)',
  'composer.removeImage': 'Remove image',
  'composer.draftAlt': 'Image to send',

  // App / team
  'app.noProject': 'No projects yet',
  'app.connectFailed': 'Cannot reach the local service. Restart the app and try again.',
  'app.settingsSoon': 'Settings are coming soon. Add a code folder to get started.',
  'app.closeError': 'Dismiss error',
  'app.closeNotice': 'Dismiss notice',
  'app.settingsUnavailable': 'Settings are unavailable right now. Try again later.',
  'app.projectAdded': 'Added: {name}',
  'team.roles': '{count} roles',
  'team.headcount': 'Team',
  'team.ready': 'The team is ready. Tell them your first goal.',
  'team.idle': 'No tasks running.',

  // Onboarding
  'onboarding.eyebrow': 'First time here · two steps to start',
  'onboarding.brand': 'Dev Team Desktop',
  'onboarding.tagline': 'Your local AI dev team · code and data stay on this computer',
  'onboarding.step1': 'Add the code folder you are working on',
  'onboarding.step1Desc': 'The team edits a copy, never your original files.',
  'onboarding.step2': 'Connect a model service',
  'onboarding.step2Desc': 'Enter your own model account. The key stays on this computer.',
  'onboarding.pending': 'Next',
  'onboarding.added': '{count} added',
  'onboarding.connected': '{count} connected',
  'onboarding.firstAdd': 'Add a folder first',
  'onboarding.connectModel': 'Connect model',
  'onboarding.tip': 'After adding a folder, “New chat” appears on the left.',
  'onboarding.privacy': 'All data stays on this computer.',
}
