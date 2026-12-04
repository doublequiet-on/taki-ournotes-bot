# 架构检查

运行 `python -B scripts/check_architecture.py` 可定位新增的跨层依赖和已经消失的例外。具体约束、存量依赖的负责人及退出条件分别见[检查器](../scripts/check_architecture.py)、[例外清单](../architecture_exceptions.json)和[反例测试](../tests/test_architecture.py)。

直接导入检查覆盖静态可解析的依赖。对依赖注入、运行时调用和共享缓存，需要从真实入口验证副作用。[平台边界测试](../tests/test_platform_boundary.py)
