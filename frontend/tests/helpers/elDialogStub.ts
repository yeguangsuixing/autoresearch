/**
 * Element Plus el-dialog 的测试替身：默认 close-on-press-escape 为 true，
 * 因此模拟「在对话框打开时收到 Escape → 向 ElDialog 发出 update:modelValue(false)」。
 *
 * 这样各 spec 可以断言组件对 el-dialog「Esc 关闭」的接线（@update:model-value 是否正确回传关闭），
 * 而不必在 jsdom 里启动真实 Element Plus focus-trap（该链路在 jsdom 下不触发）。
 */
import { defineComponent, h } from 'vue'

export interface DialogStubOptions {
  /** 是否渲染标题（默认 true） */
  withTitle?: boolean
  /**
   * 是否在根元素上监听 Escape 并模拟 Element Plus close-on-press-escape 发出关闭。
   * 默认 true；若为 false，stub 不响应 Escape，用于对照验证。
   */
  closeOnEsc?: boolean
}

export function makeElDialogStub(options: DialogStubOptions = {}) {
  const { withTitle = true, closeOnEsc = true } = options
  return defineComponent({
    name: 'ElDialog',
    props: { modelValue: Boolean, title: String },
    emits: ['update:modelValue'],
    setup(props, { slots, emit }) {
      const onKeydown = (ev: KeyboardEvent) => {
        if (ev.key !== 'Escape' || !props.modelValue) return
        emit('update:modelValue', false)
      }
      return () =>
        props.modelValue
          ? h(
              'div',
              { class: 'el-dialog', tabindex: '-1', onKeydown: closeOnEsc ? onKeydown : undefined },
              [
                withTitle ? h('h3', { 'data-testid': 'dialog-title' }, props.title || '') : null,
                slots.default ? slots.default() : null,
                slots.footer ? slots.footer() : null,
              ],
            )
          : null
    },
  })
}

/** 默认替身：与现有各 spec 内联的 ElDialogStub 渲染一致（标题 + 默认插槽） */
export const ElDialogStub = makeElDialogStub()

export default ElDialogStub
