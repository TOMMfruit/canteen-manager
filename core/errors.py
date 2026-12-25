"""业务异常：界面层捕获后直接展示 message，不显示堆栈。"""


class ServiceError(Exception):
    """业务校验失败。message 面向用户，必须是人话。"""
