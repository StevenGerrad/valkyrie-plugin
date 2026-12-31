"""实验状态机 `0.0.x` 系列（双轨分片并发盲测 + 独立持久化门禁）实现包。"""

from agent.training.service.state_machine.v0_0_x.impl.training_control_service_impl import (
    TrainingControlServiceImpl,
)
from agent.training.service.state_machine.v0_0_x.impl.training_worker_service_impl import (
    TrainingWorkerServiceImpl,
)

#: 当前状态机系列版本号标识。
STATE_MACHINE_VERSION = "0.0.x"
#: 当前状态机兼容的 `(major, minor)` 版本前缀。
STATE_MACHINE_COMPATIBLE_SERIES = (0, 0)

__all__ = [
    "STATE_MACHINE_COMPATIBLE_SERIES",
    "STATE_MACHINE_VERSION",
    "TrainingControlServiceImpl",
    "TrainingWorkerServiceImpl",
]
