/**
 * i18n 的类型契约。
 *
 * `MessageKey` 从**中文**字典推导 —— 中文是唯一事实源，英文必须覆盖全部 key
 * （`en-US.ts` 用 `Record<MessageKey, string>` 强约束，漏翻即编译失败）。
 */
import type { zhCN } from './locales/zh-CN'

export type MessageKey = keyof typeof zhCN

/** 支持的语言。新增语言只需加一项 + 一个字典文件。 */
export type Locale = 'zh-CN' | 'en-US'

/** 插值参数：`{name}` 会被替换。 */
export type MessageVars = Record<string, string | number>
