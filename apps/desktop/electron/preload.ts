import { contextBridge } from 'electron'

// 占位桥：P1-02 由主进程在 Sidecar READY 后注入真实 baseUrl / 随机 token。
// 渲染层只读 window.ds，不得直接 fetch 裸地址（见 docs/ARCHITECTURE.md §3）。
export interface DsBridge {
  baseUrl: string
  token: string
}

const bridge: DsBridge = {
  baseUrl: '',
  token: ''
}

contextBridge.exposeInMainWorld('ds', bridge)
