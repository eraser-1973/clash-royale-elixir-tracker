# 本地八卡识别版

支持巨人、亡灵、飞龙宝宝、骑士、火枪手、地狱之塔、炸弹兵、迷你皮卡。程序按 `configs/cards.eight-card.yaml` 选择检测类别。部署计时标记用于关联出牌，牌表和扣费记录只包含卡牌。

项目内的 `src/katacr/` 包含四个上游推理和权重加载所需的模块。公开源码仓库单独分发代码。请从[上游模型发布说明](https://github.com/wty-yy/KataCR/tree/36ceb9fcfbd117c2ce3d97eacee435c1898eb7b8#目标识别模型)下载 `detector1_v0.7.13.pt` 和 `detector2_v0.7.13.pt`，放入项目根目录的 `models/`。启动时会校验 SHA256。程序在双模型合并后筛选当前牌表需要的类别。

在 Windows 上用已配置的 Python 环境运行 `Launch-Eight-Card.cmd`。启动器默认使用同目录下的 `.venv`，也可以把已有环境的 `python.exe` 完整路径作为第一个参数传入。已验证的推理环境使用 Python 3.11、PyTorch 2.2.2、torchvision 0.17.2、Ultralytics 8.1.24、NumPy 1.26.4，以及 OpenCV、PySide6 和 PyYAML。

