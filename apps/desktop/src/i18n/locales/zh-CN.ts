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
} as const
