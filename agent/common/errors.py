"""定义 agent 模块各层共用的领域异常类型。"""


class AgentError(Exception):
    """数字人训练与数据集模块的领域异常基类。"""


class RevisionConflictError(AgentError):
    """持久化状态的前置 revision 与磁盘当前版本不一致时抛出。"""


class TokenPermissionError(AgentError):
    """一次性派工令牌不存在、已核销作废或与所请求的操作角色不匹配时抛出。"""


class InvalidStateTransitionError(AgentError):
    """实验状态或单步轨道状态不允许执行当前请求动作时抛出。"""


class SubmissionValidationError(AgentError):
    """子代理提交的答卷、判分点或候选数字人目录不符合完整性要求时抛出。"""


class ConfigurationError(AgentError):
    """业务配置文件缺失、格式非法、缺少必需配置项或引用未登记模型档案时抛出（禁止代码硬编码兜底）。"""
