"""每日定时调度。

本类只负责判断“某个任务现在是否到点”，由插件入口的 QTimer 心跳每秒调用一次 check()。
自身不持有定时器，每次判断都读取当前系统时间，因此系统时间变化、休眠唤醒后依然有效。
"""
from datetime import datetime, time, timedelta
from typing import Callable, List, NamedTuple

from loguru import logger

from . import LOG_TAG
from .config import RunState

# 错过触发时间后仍允许执行的时长，用于兼容 CW 重启、电脑短暂休眠后唤醒等情况。
# 超过该时长（例如 CW 很晚才启动）则视为当天已错过，不再执行。
MISSED_TASK_GRACE = timedelta(minutes=5)


class ScheduledTask(NamedTuple):
    """一个已排定的任务"""

    key: str
    label: str
    time: time  # 每天的触发时间
    action: Callable[[], None]


class DailyScheduler:
    """按“每天固定时间”触发任务，并保证同一任务同一天只执行一次"""

    def __init__(
        self,
        run_state: RunState,
        now: Callable[[], datetime] = datetime.now,
        grace: timedelta = MISSED_TASK_GRACE,
    ):
        self._run_state = run_state
        self._now = now
        self._grace = grace
        self._tasks: List[ScheduledTask] = []

    def set_tasks(self, tasks: List[ScheduledTask]) -> None:
        """替换当前排定的任务列表（配置变化后重新调用）"""
        self._tasks = list(tasks)

    def check(self) -> None:
        """检查一次当前时间，触发所有到点的任务"""
        now = self._now()
        today = now.date().isoformat()
        for task in self._tasks:
            try:
                self._check_task(task, now, today)
            except Exception as e:  # 单个任务出错不影响其他任务
                logger.exception(f"{LOG_TAG} 任务“{task.label}”触发失败：{e}")

    def _check_task(self, task: ScheduledTask, now: datetime, today: str) -> None:
        if self._run_state.has_run_today(task.key, today):
            return
        due = datetime.combine(now.date(), task.time)
        if not due <= now <= due + self._grace:
            return
        # 先记录再执行：即使任务执行出错或弹窗被延迟，当天也不会重复触发
        self._run_state.mark_run(task.key, today)
        logger.info(f"{LOG_TAG} 触发任务：{task.label}（计划 {task.time.strftime('%H:%M')}）")
        task.action()
