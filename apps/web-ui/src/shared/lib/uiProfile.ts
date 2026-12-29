// 点检交付的入口收敛：这五项在侧边栏、快捷入口和设置页里不出现。App 不藏——点检要先把应用登记进库里。
// 要恢复全量菜单就改这个集合本身——只藏入口，路由与页面都在，直达 URL、已落库的 schedule、录屏 sidecar 照旧可用。
const POINTCHECK_HIDDEN_ENTRIES = ['schedules', 'recording', 'cloud', 'ai-plan-creation', 'ios-bridge']

const hiddenEntryPoints = new Set(POINTCHECK_HIDDEN_ENTRIES)

export function isEntryPointShown(entry: string): boolean {
  return !hiddenEntryPoints.has(entry)
}
