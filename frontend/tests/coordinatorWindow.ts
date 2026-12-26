import { flushPromises } from '@vue/test-utils'

/**
 * 目标详情页的协调者浮动窗口默认隐藏：测试里点击入口按钮展开默认会话窗口。
 * 入口按钮不存在时静默返回，不改变原有用例断言。
 */
export async function openCoordinatorWindow(wrapper: any) {
  const btn = wrapper.find('[data-testid="goal-chat-open-window"]')
  if (btn.exists()) {
    await btn.trigger('click')
    await flushPromises()
  }
  return wrapper
}
