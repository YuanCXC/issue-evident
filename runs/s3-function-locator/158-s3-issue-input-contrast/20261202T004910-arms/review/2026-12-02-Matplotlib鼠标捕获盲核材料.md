# Matplotlib-25433 源码链盲核

## 1. 报告中的两组观察

同一份代码在两个回调中依次执行 `pyplot.clf()`、`addElements()`、`pyplot.draw()`。Issue 报告滑块 `on_changed` 回调执行这组操作后，新控件无法接收鼠标输入。按钮 `on_clicked` 回调执行相同操作后，新控件仍可交互。两组共享 `addElements`，内部将新滑块和新按钮分别赋给全局名字 `slider` 和 `button`。可核对原文中 “When doing the same in the button callback on_clicked, everything works fine.” 和复现代码。 [Issue 原文](matplotlib__matplotlib-25433-issue.json) · [引句校验](../extraction/rows.jsonl)

## 2. 待核实的源码链

| 核对点 | 修复前源码 |
| --- | --- |
| 滑块仍持有捕获时运行变更回调 | `lib/matplotlib/widgets.py:867–906`、`942–969` |
| 按钮在点击回调前释放 | `lib/matplotlib/widgets.py:223–228`、`lib/matplotlib/backend_bases.py:2052–2060` |
| 两组清图路径均移除旧 Axes | `lib/matplotlib/pyplot.py:994–996`、`lib/matplotlib/figure.py:3099–3106`、`944–963` |
| 提名位置 | `FigureBase.delaxes` 在 `lib/matplotlib/figure.py:930–942` 移除 Axes，仍保有原 canvas 捕获值 |
| 新控件替换全局引用，事件注册通过绑定方法弱引用 | `lib/matplotlib/widgets.py:110–120`、`lib/matplotlib/cbook.py:103–109`、`205–211` |
| 后续鼠标事件按现有捕获对象设置所属 Axes | `lib/matplotlib/backend_bases.py:1355–1362` |

核对实际回调顺序、旧控件引用的生命周期、捕获指向和归属位置。记录 `accept`、`reject` 或 `unknown`，并写出决定用到的源码行。 [原 15 文件与静态调用图](../source/matplotlib__matplotlib-25433.zip) · [B 的冻结证据](../B/rows.jsonl)
