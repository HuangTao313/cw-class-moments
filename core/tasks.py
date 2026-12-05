"""三个定时任务的具体行为。弹窗文案、按钮和操作流程均沿用原程序。"""
from typing import Optional

from . import audio
from .countdown import CountdownAction
from .power import execute_shutdown, execute_sleep

RESTORE_VOLUME_PERCENT = 80  # 午休后恢复到的系统主音量


class TaskRunner:
    """按任务代号启动任务"""

    def __init__(self, countdown_seconds: int):
        self._countdown_seconds = countdown_seconds

    def start(self, key: str) -> Optional[CountdownAction]:
        """启动任务；返回进行中的倒计时动作（无需弹窗的任务返回 None）"""
        if key == "nap":
            return self._start_nap()
        if key == "restore_volume":
            self._restore_volume()
            return None
        if key == "shutdown":
            return self._start_shutdown()
        raise ValueError(f"未知的任务代号：{key}")

    def _start_nap(self) -> CountdownAction:
        """任务一：午休时间到，立即静音，倒计时结束后进入睡眠"""
        return self._start_countdown(
            title="午休时间到了",
            content_template="电脑将在 {seconds} 秒后进入睡眠模式",
            pre_action=lambda: audio.set_volume(0),  # 弹窗前立即静音
            execute_action=execute_sleep,
        )

    def _restore_volume(self) -> None:
        """任务二：午休后静默恢复系统音量"""
        audio.set_volume(RESTORE_VOLUME_PERCENT)

    def _start_shutdown(self) -> CountdownAction:
        """任务三：放学时间到，倒计时结束后关机"""
        return self._start_countdown(
            title="自动关机",
            content_template="电脑将在 {seconds} 秒后关机",
            execute_action=execute_shutdown,
        )

    def _start_countdown(self, title: str, content_template: str, execute_action, pre_action=None):
        action = CountdownAction(
            title=title,
            content_template=content_template,
            countdown_seconds=self._countdown_seconds,
            pre_action=pre_action,
            execute_action=execute_action,
        )
        action.start()
        return action
