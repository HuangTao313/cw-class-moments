"""班务时刻插件入口：管理插件生命周期，并把配置、调度和三个任务组装起来"""
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from .ClassWidgets.base import PluginBase  # 导入CW的基类
from .core import LOG_TAG, tasks
from .core.config import TASK_SPECS, PluginConfig, RunState
from .core.countdown import CountdownAction
from .core.scheduler import DailyScheduler, ScheduledTask

# 调度心跳间隔：任务时间的精度为分钟，且错过触发时间后有 5 分钟的补执行窗口，
# 因此无需每秒检查；倒计时弹窗的 1 秒 UI 计时是独立的定时器，不受此间隔影响
TICK_INTERVAL_MS = 10000
class Plugin(PluginBase):  # 插件类
    def __init__(self, cw_contexts: Dict[str, Any], method: Any) -> None:
        super().__init__(cw_contexts, method)  # 调用父类初始化方法
        # 注意：CW 每秒调用 update() 时传入的 PLUGIN_PATH 是所有插件的根目录，
        # 只有初始化时传入的才是本插件目录，因此后续一律使用这里保存的 self.PATH
        self._config = PluginConfig(self.PATH)
        self._scheduler = DailyScheduler(RunState(self.PATH))
        self._countdown_actions: List[CountdownAction] = []  # 进行中的倒计时动作，需保持引用
        self._heartbeat: Optional[QTimer] = None

    def execute(self) -> None:
        """CW 启动完成时调用：读取配置并开始定时调度"""
        if self._heartbeat is not None:
            return  # CW 重新初始化（如更换课表）时会再次调用，不能重复启动
        self._apply_config()

        self._heartbeat = QTimer()
        self._heartbeat.timeout.connect(self._on_heartbeat)
        self._heartbeat.start(TICK_INTERVAL_MS)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)  # CW 退出时清理资源

        logger.info(f"{LOG_TAG} 插件已启动，配置文件：{self._config.file_path}")

    def stop(self) -> None:
        """停止定时调度并关闭弹窗（CW 退出或插件被卸载时调用）"""
        if self._heartbeat is not None:
            self._heartbeat.stop()
            self._heartbeat.deleteLater()
            self._heartbeat = None
        for action in self._countdown_actions:
            action.abort()
        self._countdown_actions = []
        logger.info(f"{LOG_TAG} 插件已停止")

    def _on_heartbeat(self) -> None:
        """每秒执行一次：检查插件是否还在、配置是否变化、是否有任务到点"""
        try:
            self._heartbeat_once()
        except Exception:
            # 未捕获的异常会触发 CW 的全局异常报告，这里记录日志并等待下一次心跳
            logger.exception(f"{LOG_TAG} 心跳处理出错")

    def _heartbeat_once(self) -> None:
        if not Path(self.PATH).is_dir():
            # CW 卸载插件时只删除插件目录，不会通知仍在运行的插件实例
            logger.warning(f"{LOG_TAG} 插件目录已被移除，停止定时任务")
            self.stop()
            return
        self._scheduler.check()
        # 延后释放已结束的倒计时动作：不能在弹窗自身的信号处理过程中销毁弹窗
        self._countdown_actions = [a for a in self._countdown_actions if not a.is_finished()]

    def _apply_config(self) -> None:
        """按当前配置排定启用的任务（配置在启动时读取，修改后需重启 CW 生效）"""
        countdown_seconds = self._config.values["countdown_seconds"]
        scheduled = []
        for spec in TASK_SPECS:
            if not self._config.is_enabled(spec):
                continue
            scheduled.append(
                ScheduledTask(
                    key=spec.key,
                    label=spec.label,
                    time=self._config.task_time(spec),
                    action=partial(self._run_task, spec.key, countdown_seconds),
                )
            )
        self._scheduler.set_tasks(scheduled)
        summary = "、".join(f"{t.label} {t.time.strftime('%H:%M')}" for t in scheduled) or "无"
        logger.info(f"{LOG_TAG} 已启用的定时任务：{summary}")

    def _run_task(self, key: str, countdown_seconds: int) -> None:
        action = tasks.TaskRunner(countdown_seconds).start(key)
        if action is not None:
            self._countdown_actions.append(action)
