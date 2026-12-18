// 点检交付用的入口收敛：`VITE_MUNK_UI_ENTRIES=pointcheck npm run build` 之后，
// 列在这里的功能不再出现在侧边栏和快捷入口里。不带这个变量就是上游的全量入口，单元测试跑的是全量。
// 只收入口，路由与页面都保留——直达 URL、已落库的 schedule、录屏 sidecar 照旧可用。
const POINTCHECK_HIDDEN_ENTRIES = ['schedules', 'recording', 'apps', 'cloud', 'ai-plan-creation']

const hiddenEntryPoints = new Set(
  import.meta.env.VITE_MUNK_UI_ENTRIES === 'pointcheck' ? POINTCHECK_HIDDEN_ENTRIES : [],
)

export function isEntryPointShown(entry: string): boolean {
  return !hiddenEntryPoints.has(entry)
}
