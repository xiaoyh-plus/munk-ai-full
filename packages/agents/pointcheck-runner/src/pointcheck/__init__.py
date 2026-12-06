"""Android 点检执行链，挂在 Munk 的 runner 插槽上跑。

分工（定过的）：最终判定由 Munk 的 LLM judge 出，`check.py` 的本地判定只是旁路，
写进产物供下次迭代对比；`munk_runtime.py` 回答"这条 case 执行得怎么样"，
不回答"这个产品有没有问题"。
"""
