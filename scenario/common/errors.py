"""定义 scenario 模块各层共用的领域异常类型。"""


class ScenarioError(Exception):
    """场景知识模块的领域异常基类。"""


class CompanyNotFoundError(ScenarioError, LookupError):
    """目标 `company_id` 未在场景公司总表中登记时抛出。"""


class SecurityNotFoundError(ScenarioError, LookupError):
    """目标证券坐标未在场景公司总表中登记或证券标识格式非法时抛出。"""


class MarketIndexNotFoundError(ScenarioError, LookupError):
    """目标宽基指数标识未在指数注册总表中登记或格式非法时抛出。"""


class InvalidTimeWindowError(ScenarioError, ValueError):
    """查询时间区间非法（如 `start_date > as_of`）或复权基准价格异常时抛出。"""


class ScenarioDataIntegrityError(ScenarioError, OSError):
    """本地持久化文件损坏、身份锚点错位、日期乱序/重复、因果时间锁违规或原件 PDF 非法时抛出。"""
