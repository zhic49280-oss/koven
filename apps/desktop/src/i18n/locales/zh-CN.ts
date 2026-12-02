/**
 * 文案单一事实源（中文）。**所有**用户可见文案的 key 都在这里定义。
 *
 * 约定：
 * - key 用点分命名空间：`区域.用途`（如 `titlebar.connected`、`roles.backend`）；
 * - 这里是**唯一**可写中文字面量的地方；组件里出现中文会被 `scripts/check_i18n.py --strict` 拦下；
 * - 新增 key 必须同时补 `en-US.ts`（它用 `Record<MessageKey, string>` 约束，漏了编译就报错）。
 */
export const zhCN = {
  // 通用
  'common.cancel': '取消',
  'common.close': '关闭',
  'common.retry': '重试',
  'common.save': '保存',
  'common.delete': '删除',
  'common.loading': '加载中…',

  // 标题栏
  'titlebar.connected': '已连接',
  'titlebar.connecting': '连接中',
  'titlebar.offline': '未连接',
  'titlebar.folder': '文件夹',
  'titlebar.folderHint': '这个文件夹没有用 Git 管理',
  'titlebar.branchHint': '当前分支：{branch}',
  'titlebar.usage': '本次对话已用的上下文',
  'titlebar.switchLanguage': '切换语言',

  // 导航
  'nav.projects': '项目',
  'nav.chats': '对话',
  'nav.team': '团队',
  'nav.workspace': '工作区',

  // 空态（一句状态 + 一个动作，不解释实现）
  'empty.noProjects': '还没有项目',
  'empty.addFolder': '添加文件夹',
  'empty.noChats': '还没有对话',
  'empty.newChat': '新建对话',
  'empty.noMessages': '从一个目标开始',
  'empty.noMessagesHint': '把你的目标告诉团队，他们会分工完成。',
  'empty.noActivity': '还没有动态',
  'empty.noTasks': '还没有任务',
  'empty.noMembers': '还没有成员',

  // 角色
  'roles.architect': '架构师',
  'roles.researcher': '研究员',
  'roles.frontend': '前端',
  'roles.backend': '后端',
  'roles.security': '安全',
  'roles.docs': '文档',
  'roles.verifier': '验收',
  'roles.all': '全部',
  'roles.you': '你',

  // 动作（精灵 tooltip / 读屏）
  'activity.reading': '正在读取',
  'activity.writing': '正在修改',
  'activity.running_cmd': '正在执行命令',
  'activity.searching': '正在搜索',
  'activity.thinking': '正在思考',
  'activity.blocked': '受阻',
  'activity.idle': '待命',
  'activity.done': '完成',
  'roles.unknown': '未知角色',

  // 运行状态
  'status.idle': '待命中',
  'status.working': '工作中',
  'status.blocked': '受阻',
  'status.done': '已完成',

  // 任务状态
  'task.todo': '待开始',
  'task.doing': '进行中',
  'task.review': '待验收',
  'task.done': '已完成',
  'task.blocked': '受阻',

  // 右侧面板
  'team.overview': '概览',
  'team.board': '任务板',
  'team.members': '成员',
  'team.liveActivity': '实时动态',
  'team.cost': '成本',
  'team.currentWave': '当前轮次',

  // 上下文健康
  'context.fresh': '文件未变动',
  'context.changed': '{count} 个文件有改动，需要重读',
  'context.missing': '{count} 个文件已删除',
  'context.reread': '重新读取',
  'context.memory': '记忆',

  // 输入区
  'composer.placeholder': '说说你的目标，或粘贴一张截图…',
  'composer.send': '发送',
  'composer.attach': '添加图片',

  // 左栏
  'sidebar.adding': '正在选择…',
  'sidebar.settings': '设置',
  'sidebar.settingsHint': '模型 · 角色 · 技能',
  'sidebar.currentBranch': '当前分支',
  'sidebar.dirty': '有未保存的改动',
  'sidebar.clean': '没有未保存的改动',
  'sidebar.noCommits': '还没有提交',
  'sidebar.readingChats': '正在读取对话…',
  'sidebar.archived': '已归档 ({count})',
  'sidebar.copyChat': '复制',
  'sidebar.copyChatHint': '用当前进度新建一个对话',
  'sidebar.copyChatAria': '复制对话「{title}」',
  'sidebar.sessionCount': '{count} 个对话',

  // 会话状态补充
  'status.planning': '规划中',
  'status.paused': '已暂停',
  'status.archived': '已归档',

  // 分支标签
  'branch.worktree': '分支 · {branch}',
  'branch.readonly': '只读 · {branch}',
  'branch.direct': '当前目录',
  'branch.none': '—',

  // 新建对话
  'form.title': '标题',
  'form.titlePlaceholder': '例如：修复登录态丢失',
  'form.workMode': '工作方式',
  'form.isolated': '独立分支（推荐：改动互不影响）',
  'form.readonly': '只读查看（不改任何文件）',
  'form.plainHint': '这个文件夹不是 Git 仓库，只能新建只读对话。',
  'form.creating': '正在新建…',

  // 对话头部 / 上下文
  'chat.untitled': '新对话',
  'chat.branchHint': '当前对话使用的分支',
  'chat.version': '版本 {sha}',
  'chat.versionHint': '当前代码版本',
  'chat.memoryHint': '查看团队记住的内容',
  'chat.messages': '{count} 条消息',
  'chat.syncing': '正在同步…',
  'context.none': '还没读过文件',
  'context.rereading': '正在重读…',
  'context.banner': '你读过的 {count} 个文件有改动，建议重新读取',
  'context.more': '等 {count} 个',
  'context.reviewChanges': '查看改动',
  'context.changedState': '已改动',
  'context.missingState': '找不到',
  'context.changedReason': '文件内容变了，旧结论可能不再成立',
  'context.missingReason': '文件已被移动或删除',

  // 记忆抽屉
  'memory.title': '团队记住的内容',
  'memory.subtitle': '{title} · {count} 条',
  'memory.empty': '暂无',
  'memory.pin': '置顶',
  'memory.disable': '不再采用',
  'memory.locked': '自动记录，不能修改',
  'memory.active': '有效',
  'memory.disabled': '已停用',
  'memory.notSelected': '未选择对话',
  'memory.pinnedFact': '确认的事实',
  'memory.pinnedFactHint': '已核实的信息',
  'memory.decision': '已定方案',
  'memory.decisionHint': '不再重复讨论的选择',
  'memory.question': '待确认问题',
  'memory.questionHint': '还需要你回答或验证',
  'memory.evidence': '运行记录',
  'memory.evidenceHint': '自动记录，不能修改',

  // 对话流
  'chat.newChatFromTurn': '从这里新建对话',
  'chat.newChatFromStage': '从这个阶段新建对话',
  'chat.stage': '阶段 {n}',
  'chat.tasksDone': '{done}/{total} 个任务完成',
  'chat.stageSummary': '阶段结算',
  'chat.image': '图片',
  'chat.file': '附件',
  'tools.read_file': '读取文件',
  'tools.list_dir': '查看目录',
  'tools.git_inspect': '查看版本信息',
  'tools.write_file': '写入文件',
  'tools.edit_file': '修改文件',
  'tools.delete_file': '删除文件',
  'tools.run_command': '执行命令',
  'tools.search_code': '搜索代码',
  'tools.web_search': '联网搜索',
  'tools.web_fetch': '打开网页',
  'tools.other': '执行工具',
  'tool.done': '完成',
  'tool.running': '运行中',
  'tool.blocked': '被拦住',
  'tool.error': '出错',
  'tool.sum.count': '{count} 次调用',
  'tool.sum.read': '读 {n}',
  'tool.sum.write': '写 {n}',
  'tool.sum.run': '跑 {n}',
  'tool.sum.search': '查 {n}',
  'tool.sum.other': '其他 {n}',
  'tool.sum.aria': '{count} 次工具调用，点击展开明细',
  'task.recorded': '已记录',

  // 输入区补充
  'composer.placeholderNoChat': '先选择或新建一个对话…',
  'composer.modeLabel': '方式',
  'composer.mode.collab': '协作',
  'composer.mode.audit': '只读',
  'composer.mode.goal': '自动',
  'composer.hint': 'Enter 发送 · Shift+Enter 换行 · Ctrl+V 粘贴图片',
  'composer.uploading': '正在上传 {count} 张图片…',
  'composer.imageOnly': '只支持图片文件（PNG / JPEG / WebP / GIF）',
  'composer.removeImage': '移除图片',
  'composer.draftAlt': '待发送图片',

  // 应用 / 团队
  'app.noProject': '还没有项目',
  'app.connectFailed': '连接不上本地服务，请重启应用后重试。',
  'app.settingsSoon': '设置即将开放，先添加一个代码文件夹就能开始。',
  'app.closeError': '关闭错误提示',
  'app.closeNotice': '关闭提示',
  'app.settingsUnavailable': '设置暂时打不开，请稍后再试。',
  'app.projectAdded': '已添加：{name}',
  'team.roles': '{count} 位角色',
  'team.headcount': '团队编制',
  'team.ready': '团队已就绪，等待你的第一个目标。',
  'team.idle': '还没有任务在运行。',

  // 首次引导
  'onboarding.eyebrow': '第一次使用 · 两步就能开始',
  'onboarding.brand': 'Dev Team Desktop',
  'onboarding.tagline': '本地 AI 开发团队 · 代码和数据只留在这台电脑',
  'onboarding.step1': '添加你正在写的代码文件夹',
  'onboarding.step1Desc': '团队会在副本上改代码，不会动你的原文件。',
  'onboarding.step2': '连接一个模型服务',
  'onboarding.step2Desc': '填入你自己的模型账号，密钥只保存在这台电脑。',
  'onboarding.pending': '下一步',
  'onboarding.added': '已添加 {count} 个',
  'onboarding.connected': '已连接 {count} 个',
  'onboarding.firstAdd': '先添加文件夹',
  'onboarding.connectModel': '连接模型',
  'onboarding.tip': '添加文件夹后，左侧会出现「新建对话」',
  'onboarding.privacy': '所有数据只保存在这台电脑。',
} as const
